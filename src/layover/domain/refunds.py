"""The refund ledger: one request per refund the agent asks for, and where it stands.

A request moves along `PENDING -> APPROVED -> EXECUTED`, `PENDING -> REJECTED` or
`AUTO_APPROVED -> EXECUTED`; nothing else. `execute` is the one-shot gate that keeps a
refund from being paid twice, even if the node that calls it runs again after a crash.

Define `list` as the last method of each class: after it, `list[...]` inside the class body
means the method, not the builtin.
"""

from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict

from layover.domain.models import Booking
from layover.domain.policy import RefundAssessment, RefundBasis


class RefundStatus(StrEnum):
    """Where a refund request stands."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    AUTO_APPROVED = "AUTO_APPROVED"
    REJECTED = "REJECTED"
    EXECUTED = "EXECUTED"


class RefundRequest(BaseModel):
    """A refund the agent asked for; unique by `(thread_id, tool_call_id)`."""

    model_config = ConfigDict(frozen=True)

    id: str
    thread_id: str
    tool_call_id: str
    booking_code: str
    passenger_name: str
    amount_cents: int
    basis: RefundBasis
    delay_minutes: int
    article: str
    recommendation: str
    status: RefundStatus
    created_at: AwareDatetime
    decided_at: AwareDatetime | None = None
    decision_note: str | None = None
    executed_at: AwareDatetime | None = None


class RefundLedger(Protocol):
    """What the graph needs from a ledger; the PostgreSQL one (stage 5) implements it too."""

    def open(
        self,
        thread_id: str,
        tool_call_id: str,
        booking: Booking,
        assessment: RefundAssessment,
        recommendation: str,
        now: datetime,
    ) -> RefundRequest:
        """Create the request, or return the existing one for the same `(thread_id, tool_call_id)`.

        `PENDING` when the assessment requires approval, else `AUTO_APPROVED`.
        Raises `ValueError` for a non-eligible assessment.
        """
        ...

    def get(self, request_id: str) -> RefundRequest | None:
        """The request, or None when the id is unknown."""
        ...

    def decide(self, request_id: str, approved: bool, note: str, now: datetime) -> RefundRequest:
        """Approve or reject a `PENDING` request; any other status is returned unchanged.

        Raises `KeyError` for an unknown id.
        """
        ...

    def execute(self, request_id: str, now: datetime) -> bool:
        """Mark an `APPROVED` or `AUTO_APPROVED` request `EXECUTED`.

        True only on the call that makes the move; False when it is already executed, was never
        approved, or another request of the same `(thread_id, booking_code)` is already
        `EXECUTED` (a conversation refunds a booking at most once). Raises `KeyError` for an
        unknown id.
        """
        ...

    def executed_for(self, thread_id: str, booking_code: str) -> RefundRequest | None:
        """The `EXECUTED` request of this conversation for this booking, or None."""
        ...

    def list(
        self, status: RefundStatus | None = None, limit: int | None = None
    ) -> list[RefundRequest]:
        """Requests, optionally only those with `status`.

        The order is: `PENDING` first (a human is waiting for them), the newest first; then the
        rest, the latest decided (or paid, or created) first. `limit` holds for each group apart,
        so a pile of abandoned requests does not push the decided ones out, nor the other way
        round. `None` is all of them.
        """
        ...


class InMemoryRefundLedger:
    """A ledger kept in a dict: for tests, the evals and the demo without a database."""

    def __init__(self) -> None:
        self._by_id: dict[str, RefundRequest] = {}
        self._by_key: dict[tuple[str, str], str] = {}

    def open(
        self,
        thread_id: str,
        tool_call_id: str,
        booking: Booking,
        assessment: RefundAssessment,
        recommendation: str,
        now: datetime,
    ) -> RefundRequest:
        if not assessment.eligible:
            raise ValueError("cannot open a refund request for a non-eligible assessment")
        existing_id = self._by_key.get((thread_id, tool_call_id))
        if existing_id is not None:
            return self._by_id[existing_id]
        request = RefundRequest(
            id=uuid4().hex,
            thread_id=thread_id,
            tool_call_id=tool_call_id,
            booking_code=booking.code,
            passenger_name=booking.passenger_name,
            amount_cents=assessment.amount_cents,
            basis=assessment.basis,
            delay_minutes=booking.flight.delay_minutes,
            article=assessment.article,
            recommendation=recommendation,
            status=(
                RefundStatus.PENDING if assessment.requires_approval else RefundStatus.AUTO_APPROVED
            ),
            created_at=now,
        )
        self._by_id[request.id] = request
        self._by_key[(thread_id, tool_call_id)] = request.id
        return request

    def get(self, request_id: str) -> RefundRequest | None:
        return self._by_id.get(request_id)

    def decide(self, request_id: str, approved: bool, note: str, now: datetime) -> RefundRequest:
        request = self._by_id[request_id]
        if request.status != RefundStatus.PENDING:
            return request
        decided = request.model_copy(
            update={
                "status": RefundStatus.APPROVED if approved else RefundStatus.REJECTED,
                "decided_at": now,
                "decision_note": note,
            }
        )
        self._by_id[request_id] = decided
        return decided

    def execute(self, request_id: str, now: datetime) -> bool:
        request = self._by_id[request_id]
        if request.status not in (RefundStatus.APPROVED, RefundStatus.AUTO_APPROVED):
            return False
        if self.executed_for(request.thread_id, request.booking_code) is not None:
            return False
        self._by_id[request_id] = request.model_copy(
            update={"status": RefundStatus.EXECUTED, "executed_at": now}
        )
        return True

    def executed_for(self, thread_id: str, booking_code: str) -> RefundRequest | None:
        return next(
            (
                request
                for request in self._by_id.values()
                if request.thread_id == thread_id
                and request.booking_code == booking_code
                and request.status == RefundStatus.EXECUTED
            ),
            None,
        )

    def list(
        self, status: RefundStatus | None = None, limit: int | None = None
    ) -> list[RefundRequest]:
        # Reversed first, so requests created at the same instant also come newest first. The sort
        # is stable.
        newest_first = sorted(
            reversed(self._by_id.values()),
            key=lambda r: r.decided_at or r.executed_at or r.created_at,
            reverse=True,
        )
        listed = [r for r in newest_first if status is None or r.status == status]
        waiting = [r for r in listed if r.status == RefundStatus.PENDING]
        others = [r for r in listed if r.status != RefundStatus.PENDING]
        return waiting[:limit] + others[:limit]
