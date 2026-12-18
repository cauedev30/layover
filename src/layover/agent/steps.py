"""What each node did in a turn: the records the "Bastidores" panel shows (task 7.4).

Every node appends its steps to `AgentState.steps` in the same checkpoint as its other writes, as
plain dicts (`dump`), and the service parses them back (`STEPS`). Nobody edits a step after it is
written. The checkpoint's history is not read instead because it has no structured passages or
policy verdict, would be read on every poll of the screen, and changes between LangGraph versions.

A pause is not a step: while the graph waits, the view's status already says so. The `approval`
step is written by the run that resumes.
"""

import time
from typing import Annotated, Literal

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field, TypeAdapter, field_validator

from layover.agent.state import AgentState
from layover.domain.policy import Denial, RefundBasis

MAX_RESULT_CHARS = 600
MAX_PASSAGE_CHARS = 400


def cut(text: str, limit: int) -> str:
    """`text` as it is when it fits in `limit` characters; otherwise cut, ending with `…`."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def current_turn(state: AgentState) -> int:
    """The turn the graph is in: how many messages the passenger has sent."""
    return sum(isinstance(message, HumanMessage) for message in state["messages"])


def elapsed_ms(started: float) -> int:
    """Milliseconds since `started`, a `time.perf_counter()` reading."""
    return round((time.perf_counter() - started) * 1000)


class Passage(BaseModel):
    """A passage of the Resolution: one the rule search brought back, or one the code fetched.

    The code fetches by article number the passage of each article it writes into a sentence of
    its own (a notice, the text of a paid refund), because the model did not search for it.
    """

    article: str | None
    heading: str
    text: str

    @field_validator("text")
    @classmethod
    def _cut_text(cls, text: str) -> str:
        return cut(text, MAX_PASSAGE_CHARS)


class ModelStep(BaseModel):
    """One call to the model. `limited`: the turn's call limit or the deadline stopped it.

    `passages` are those of the articles in a sentence the code added to the reply (the choice or
    rebooking notice), fetched by article number: the model did not search for them.
    """

    kind: Literal["model"] = "model"
    turn: int
    node: Literal["agent"] = "agent"
    duration_ms: int
    input_tokens: int
    output_tokens: int
    tool_calls: list[str]
    limited: bool
    passages: list[Passage] | None = None


class ToolStep(BaseModel):
    """One tool call. `ok` is false when the call was refused: bad arguments, an unknown tool.

    `node` is `agent` for a call the provider sent with broken JSON, which that node answered.
    """

    kind: Literal["tool"] = "tool"
    turn: int
    node: Literal["tools", "agent"] = "tools"
    duration_ms: int
    tool: str
    args: dict
    ok: bool
    result: str
    passages: list[Passage] | None = None

    @field_validator("result")
    @classmethod
    def _cut_result(cls, result: str) -> str:
        return cut(result, MAX_RESULT_CHARS)


PolicyOutcome = Literal["denied", "auto", "needs_approval", "already_paid", "invalid"]


class PolicyStep(BaseModel):
    """The code's verdict on a refund request. A field the code did not know is None."""

    kind: Literal["policy"] = "policy"
    turn: int
    node: Literal["check_refund"] = "check_refund"
    duration_ms: int
    booking_code: str | None
    basis: RefundBasis | None
    eligible: bool | None
    denial: Denial | None
    amount_cents: int | None
    article: str | None
    approval_limit_cents: int
    outcome: PolicyOutcome
    # The passages of the articles in the approval notice the code wrote, fetched by number.
    passages: list[Passage] | None = None


class ApprovalStep(BaseModel):
    """The human's decision, written on resume; `waited_seconds` is how long the human took."""

    kind: Literal["approval"] = "approval"
    turn: int
    node: Literal["human_approval"] = "human_approval"
    duration_ms: int
    approved: bool
    note: str | None
    waited_seconds: float | None


RefundOutcome = Literal["executed", "replayed", "failed"]


class RefundStep(BaseModel):
    """The payment: `executed`, `replayed` (it had already been paid) or `failed` (nothing paid).

    `passages` are those of the articles in the text the code gave the model for a paid refund
    (Art. 29, the deadline), fetched by number: the turn may never have searched for it.
    """

    kind: Literal["refund"] = "refund"
    turn: int
    node: Literal["execute_refund"] = "execute_refund"
    duration_ms: int
    amount_cents: int
    outcome: RefundOutcome
    passages: list[Passage] | None = None


Step = Annotated[
    ModelStep | ToolStep | PolicyStep | ApprovalStep | RefundStep, Field(discriminator="kind")
]
STEPS: TypeAdapter[list[Step]] = TypeAdapter(list[Step])


def dump(*steps: BaseModel) -> list[dict]:
    """The steps as plain dicts, the form `AgentState.steps` keeps."""
    return [step.model_dump(mode="json") for step in steps]
