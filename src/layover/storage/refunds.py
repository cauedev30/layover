"""The refund ledger in PostgreSQL.

Same behaviour as `layover.domain.refunds.InMemoryRefundLedger`, but nothing is kept in Python:
every rule that keeps a refund from being paid twice is decided by the database, so it holds
across threads, processes and crashes.
"""

from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg.errors import UniqueViolation
from psycopg_pool import ConnectionPool

from layover.domain.models import Booking
from layover.domain.policy import RefundAssessment
from layover.domain.refunds import RefundRequest, RefundStatus


def _to_request(row: dict[str, Any]) -> RefundRequest:
    """`seq` is only for ordering; it is not part of the request."""
    return RefundRequest.model_validate({k: v for k, v in row.items() if k != "seq"})


class PostgresRefundLedger:
    """A refund ledger on the `refund_requests` table; implements `RefundLedger`."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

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
        status = (
            RefundStatus.PENDING if assessment.requires_approval else RefundStatus.AUTO_APPROVED
        )
        with self._pool.connection() as conn:
            row = conn.execute(
                "INSERT INTO refund_requests (id, thread_id, tool_call_id, booking_code,"
                " passenger_name, amount_cents, basis, delay_minutes, article, recommendation,"
                " status, created_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (thread_id, tool_call_id) DO NOTHING RETURNING *",
                (
                    uuid4().hex,
                    thread_id,
                    tool_call_id,
                    booking.code,
                    booking.passenger_name,
                    assessment.amount_cents,
                    assessment.basis.value,
                    booking.flight.delay_minutes,
                    assessment.article,
                    recommendation,
                    status.value,
                    now,
                ),
            ).fetchone()
            if row is None:  # the pair already had a request: hand that one back
                row = conn.execute(
                    "SELECT * FROM refund_requests WHERE thread_id = %s AND tool_call_id = %s",
                    (thread_id, tool_call_id),
                ).fetchone()
        assert row is not None
        return _to_request(row)

    def get(self, request_id: str) -> RefundRequest | None:
        with self._pool.connection() as conn:
            row = self._select(conn, request_id)
        return None if row is None else _to_request(row)

    def decide(self, request_id: str, approved: bool, note: str, now: datetime) -> RefundRequest:
        status = RefundStatus.APPROVED if approved else RefundStatus.REJECTED
        with self._pool.connection() as conn:
            row = conn.execute(
                "UPDATE refund_requests SET status = %s, decided_at = %s, decision_note = %s"
                " WHERE id = %s AND status = 'PENDING' RETURNING *",
                (status.value, now, note, request_id),
            ).fetchone()
            if row is None:  # not pending (or unknown): leave it as it is
                row = self._select(conn, request_id)
        if row is None:
            raise KeyError(request_id)
        return _to_request(row)

    def execute(self, request_id: str, now: datetime) -> bool:
        with self._pool.connection() as conn:
            try:
                moved = conn.execute(
                    "UPDATE refund_requests AS r SET status = 'EXECUTED', executed_at = %s"
                    " WHERE r.id = %s AND r.status IN ('APPROVED', 'AUTO_APPROVED')"
                    " AND NOT EXISTS (SELECT 1 FROM refund_requests AS other"
                    " WHERE other.thread_id = r.thread_id AND other.booking_code = r.booking_code"
                    " AND other.status = 'EXECUTED')",
                    (now, request_id),
                ).rowcount
            except UniqueViolation:
                # Another request of the same `(thread_id, booking_code)` was executed between
                # the check above and the write; the unique index let only that one through.
                moved = 0
            if moved == 0 and self._select(conn, request_id) is None:
                raise KeyError(request_id)
        return moved == 1

    def executed_for(self, thread_id: str, booking_code: str) -> RefundRequest | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT * FROM refund_requests"
                " WHERE thread_id = %s AND booking_code = %s AND status = 'EXECUTED'",
                (thread_id, booking_code),
            ).fetchone()
        return None if row is None else _to_request(row)

    @staticmethod
    def _select(conn: Any, request_id: str) -> dict[str, Any] | None:
        return conn.execute("SELECT * FROM refund_requests WHERE id = %s", (request_id,)).fetchone()

    # `list` stays last: after it, `list[...]` in this class body would mean the method.
    def list(
        self, status: RefundStatus | None = None, limit: int | None = None
    ) -> list[RefundRequest]:
        """`PENDING` first, then the rest, latest first in each group (as the in-memory ledger).

        `limit` is a SQL `LIMIT` on each group (NULL, that is `None`, means no limit).
        """
        with self._pool.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ((SELECT * FROM refund_requests WHERE status = 'PENDING'"
                " AND (%(status)s::text IS NULL OR status = %(status)s)"
                " ORDER BY created_at DESC, seq DESC LIMIT %(limit)s)"
                " UNION ALL"
                " (SELECT * FROM refund_requests WHERE status <> 'PENDING'"
                " AND (%(status)s::text IS NULL OR status = %(status)s)"
                " ORDER BY COALESCE(decided_at, executed_at, created_at) DESC, seq DESC"
                " LIMIT %(limit)s)) AS listed"
                " ORDER BY (status = 'PENDING') DESC,"
                " COALESCE(decided_at, executed_at, created_at) DESC, seq DESC",
                {"status": None if status is None else status.value, "limit": limit},
            ).fetchall()
        return [_to_request(row) for row in rows]
