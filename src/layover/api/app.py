"""The FastAPI app: wiring only (service lifetime, CORS, error shape)."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from layover.api.routes import router
from layover.api.schemas import ErrorBody, ErrorCode, ErrorDetail
from layover.config import Settings, get_settings
from layover.service import (
    ApprovalNotFound,
    ConversationAwaitingApproval,
    ConversationBusy,
    ConversationNotFound,
    ConversationService,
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
}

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
    if service is not None:
        app.state.service = service
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )
    for error_type in _SERVICE_ERRORS:
        app.add_exception_handler(error_type, _service_error_handler)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.include_router(router)
    return app


def app_from_env() -> FastAPI:
    """For `uvicorn --factory layover.api.app:app_from_env`."""
    return create_app(get_settings())
