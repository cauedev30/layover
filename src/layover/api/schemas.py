"""What the API reads from a request, and the shape of an error."""

from typing import Literal

from pydantic import BaseModel, Field


class CreateConversationRequest(BaseModel):
    scenario_id: str


class SendMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class DecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    # A rejection's note enters the conversation, and the paid model reads it again on every later
    # turn. The page stops at 500 characters too, but anyone can call the API without the page.
    note: str | None = Field(default=None, max_length=500)


# Every code the API can send, so the web app gets a union type from `/openapi.json`. A new code
# goes here and in `app.py`; a test checks that the two lists agree.
ErrorCode = Literal[
    "scenario_not_found",
    "conversation_not_found",
    "approval_not_found",
    "awaiting_approval",
    "conversation_busy",
    "turn_limit_reached",
    "mode_unavailable",
    "invalid_request",
    "not_found",
    "method_not_allowed",
    "http_error",
    "service_unavailable",
    "internal_error",
]


class ErrorDetail(BaseModel):
    code: ErrorCode
    message: str


class ErrorBody(BaseModel):
    """Every error answer has this shape."""

    error: ErrorDetail
