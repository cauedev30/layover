"""What the API reads from a request, and the shape of an error."""

from typing import Literal

from pydantic import BaseModel, Field


class CreateConversationRequest(BaseModel):
    scenario_id: str


class SendMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class DecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = None


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorBody(BaseModel):
    """Every error answer has this shape."""

    error: ErrorDetail
