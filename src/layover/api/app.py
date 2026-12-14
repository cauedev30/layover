"""The FastAPI app: wiring only (service lifetime, CORS, error shape)."""

import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from layover.api.routes import router
from layover.api.schemas import ErrorBody, ErrorCode, ErrorDetail
from layover.config import Settings, get_settings
from layover.limits import TurnLimitReached
from layover.service import (
    ApprovalNotFound,
    ConversationAwaitingApproval,
    ConversationBusy,
    ConversationNotFound,
    ConversationService,
    ModeUnavailable,
    ScenarioNotFound,
    build_service,
)

# Service error -> (HTTP status, code, message). The messages never repeat what the client sent.
_SERVICE_ERRORS: dict[type[Exception], tuple[int, ErrorCode, str]] = {
    ScenarioNotFound: (404, "scenario_not_found", "There is no scenario with this id."),
    ConversationNotFound: (404, "conversation_not_found", "There is no conversation with this id."),
    ApprovalNotFound: (404, "approval_not_found", "There is no refund request with this id."),
    ConversationAwaitingApproval: (
        409,
        "awaiting_approval",
        "The conversation waits for a human to decide a refund; it takes no new message.",
    ),
    ConversationBusy: (
        409,
        "conversation_busy",
        "Another request is running this conversation; try again in a moment.",
    ),
    TurnLimitReached: (
        409,
        "turn_limit_reached",
        "This conversation has reached the limit of messages the demo takes; start a new one.",
    ),
    ModeUnavailable: (
        503,
        "mode_unavailable",
        "This conversation was made in a mode that this server is not running.",
    ),
}

logger = logging.getLogger(__name__)

_HTTP_CODES: dict[int, ErrorCode] = {404: "not_found", 405: "method_not_allowed"}


def _error(
    status: int, code: ErrorCode, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = ErrorBody(error=ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status, content=body.model_dump(), headers=headers)


def _service_error_handler(request: Request, exc: Exception) -> JSONResponse:
    status, code, message = _SERVICE_ERRORS[type(exc)]
    return _error(status, code, message)


def _invalid_request(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    fields: list[str] = []
    for problem in exc.errors():
        path = [str(part) for part in problem["loc"]]
        name = ".".join(path[1:]) if len(path) > 1 else path[0]
        if name not in fields:
            fields.append(name)
    return _error(422, "invalid_request", f"Invalid request: check {', '.join(fields)}.")


def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    return _error(exc.status_code, code, str(exc.detail), exc.headers)


def _database_unavailable(request: Request, exc: Exception) -> JSONResponse:
    # Neon waking up or an exhausted pool. The driver's text can name the host, so it goes to the
    # log and never to the client.
    logger.warning("The database did not answer", exc_info=exc)
    message = "The database is not answering; try again in a moment."
    return _error(503, "service_unavailable", message)


class _InternalErrorMiddleware:
    """Turns an exception nobody handled into the 500 error shape.

    Starlette runs a handler for `Exception` in `ServerErrorMiddleware`, which sits outside
    `CORSMiddleware`, so that answer would have no CORS headers and the browser would hide the
    cause behind a "CORS failure". This middleware is added before `CORSMiddleware`, which puts it
    inside, and the answer it sends passes through CORS on its way out.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception:
            logger.exception("Unhandled error in %s %s", scope["method"], scope["path"])
            if started:
                raise  # the answer is already on its way; nothing sensible can be added
            response = _error(500, "internal_error", "Something went wrong on our side.")
            await response(scope, receive, send)


def create_app(settings: Settings, service: ConversationService | None = None) -> FastAPI:
    """The app. Without a `service` it builds one from `settings` and closes it on shutdown; a
    service passed in is used as it is and left open for whoever made it."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if service is not None:
            yield
            return
        app.state.service = build_service(settings)
        try:
            yield
        finally:
            app.state.service.close()

    app = FastAPI(title="layover", lifespan=lifespan)
    app.state.settings = settings
    if service is not None:
        app.state.service = service
    # The last middleware added is the outermost: CORS must wrap the internal-error one.
    app.add_middleware(_InternalErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )
    for error_type in _SERVICE_ERRORS:
        app.add_exception_handler(error_type, _service_error_handler)
    # Only outage-shaped errors are a 503. `psycopg_pool.PoolTimeout` is an `OperationalError`,
    # so it is covered. A `ProgrammingError`, `DataError` or `IntegrityError` is a bug: it falls to
    # the 500.
    app.add_exception_handler(psycopg.OperationalError, _database_unavailable)
    app.add_exception_handler(psycopg.InterfaceError, _database_unavailable)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.include_router(router)
    return app


def app_from_env() -> FastAPI:
    """For `uvicorn --factory layover.api.app:app_from_env`."""
    return create_app(get_settings())
