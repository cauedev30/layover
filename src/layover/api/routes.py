"""The routes. Each one parses the request, calls one service method and returns what it gives."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from layover.api.schemas import (
    CreateConversationRequest,
    DecisionRequest,
    ErrorBody,
    SendMessageRequest,
)
from layover.domain.refunds import RefundStatus
from layover.domain.scenarios import Scenario, list_scenarios
from layover.service import (
    APPROVALS_DEFAULT_LIMIT,
    APPROVALS_MAX_LIMIT,
    ApprovalView,
    ConversationService,
    ConversationView,
)

router = APIRouter()

# The query uses lowercase names (`?status=pending`); `RefundStatus` stores them in uppercase.
StatusName = Literal["pending", "approved", "auto_approved", "rejected", "executed"]


def _errors(*statuses: int) -> dict[int | str, dict[str, object]]:
    """Document these statuses with the project's error body.

    FastAPI adds its own `HTTPValidationError` for 422 unless the route declares a 422, so every
    route with a parameter or a body lists it: `/openapi.json` then shows only the shape the
    handlers in `app.py` really return, which is what the web app generates its types from.
    """
    return {status: {"model": ErrorBody} for status in statuses}


def get_service(request: Request) -> ConversationService:
    return request.app.state.service


Service = Annotated[ConversationService, Depends(get_service)]


def client_ip(request: Request) -> str | None:
    """Who is asking, for the per-visitor limit.

    The first value of the header named by `LAYOVER_CLIENT_IP_HEADER` when it is set and the request
    has it (behind a proxy that writes it, such as Vercel's `x-vercel-forwarded-for`); otherwise the
    address of the connection. No other header is ever read: `X-Forwarded-For` and the like are
    written by the client, so believing them would let anyone pass for a new visitor on every call.
    """
    header = request.app.state.settings.client_ip_header.strip()
    if header:
        first = request.headers.get(header, "").split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else None


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/scenarios")
def scenarios() -> list[Scenario]:
    return list_scenarios()


@router.post(
    "/api/conversations",
    status_code=201,
    response_model=ConversationView,
    responses=_errors(404, 422),
)
def create_conversation(
    body: CreateConversationRequest, request: Request, service: Service
) -> ConversationView:
    return service.start(body.scenario_id, client_ip(request))


@router.get(
    "/api/conversations/{conversation_id}",
    response_model=ConversationView,
    responses=_errors(404, 422, 503),
)
def get_conversation(conversation_id: str, service: Service) -> ConversationView:
    return service.get(conversation_id)


@router.post(
    "/api/conversations/{conversation_id}/messages",
    response_model=ConversationView,
    responses=_errors(404, 409, 422, 503),
)
def send_message(
    conversation_id: str, body: SendMessageRequest, service: Service
) -> ConversationView:
    return service.send(conversation_id, body.text)


@router.get(
    "/api/approvals",
    response_model=list[ApprovalView],
    responses=_errors(422),
)
def list_approvals(
    service: Service,
    status: StatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=APPROVALS_MAX_LIMIT)] = APPROVALS_DEFAULT_LIMIT,
) -> list[ApprovalView]:
    """Refund requests: the waiting ones first, then the rest, latest first inside each group. Each
    group has at most `limit` (50 by default, 1 to 200), so neither can push the other out."""
    return service.list_approvals(RefundStatus(status.upper()) if status else None, limit)


@router.post(
    "/api/approvals/{request_id}/decision",
    response_model=ApprovalView,
    responses=_errors(404, 422, 503),
)
def decide(request_id: str, body: DecisionRequest, service: Service) -> ApprovalView:
    return service.decide(request_id, body.decision == "approve", body.note)
