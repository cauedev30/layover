"""What only a real database can show about the refund ledger: races and persistence.

The behaviour every ledger shares is in `tests/domain/test_refunds.py`, which also runs against
PostgreSQL.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from psycopg_pool import ConnectionPool

from layover.domain.policy import RefundBasis, assess_refund
from layover.domain.refunds import RefundRequest, RefundStatus
from layover.domain.scenarios import build_booking
from layover.storage.refunds import PostgresRefundLedger

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=5)
BIG_LIMIT = 10_000_000  # above the 5h-delay fare, so the request is auto-approved


def _open_auto_approved(
    ledger: PostgresRefundLedger, *, thread_id: str = "t1", tool_call_id: str = "call-1"
) -> RefundRequest:
    booking = build_booking("delay-5h", NOW)
    assessment = assess_refund(booking, RefundBasis.DELAY, NOW, BIG_LIMIT)
    request = ledger.open(thread_id, tool_call_id, booking, assessment, "Reembolsar.", NOW)
    assert request.status == RefundStatus.AUTO_APPROVED
    return request


def _run_together(*calls: Callable[[], bool]) -> list[bool]:
    """Run each call in its own thread, all released at the same moment; return their results."""
    barrier = threading.Barrier(len(calls))
    results: list[bool | None] = [None] * len(calls)
    errors: list[BaseException] = []

    def worker(position: int, call: Callable[[], bool]) -> None:
        try:
            barrier.wait(timeout=10)
            results[position] = call()
        except BaseException as error:  # re-raised in the main thread below
            errors.append(error)

    threads = [threading.Thread(target=worker, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    if errors:
        raise errors[0]
    assert None not in results
    return [bool(result) for result in results]


def test_two_threads_executing_the_same_request_pay_once(pool: ConnectionPool):
    ledger = PostgresRefundLedger(pool)
    request = _open_auto_approved(ledger)

    results = _run_together(
        lambda: ledger.execute(request.id, LATER),
        lambda: ledger.execute(request.id, LATER + timedelta(seconds=1)),
    )

    assert sorted(results) == [False, True]
    executed = ledger.list(RefundStatus.EXECUTED)
    assert [r.id for r in executed] == [request.id]


def test_two_requests_of_the_same_pair_executed_together_pay_once(pool: ConnectionPool):
    ledger = PostgresRefundLedger(pool)
    first = _open_auto_approved(ledger, tool_call_id="call-1")
    second = _open_auto_approved(ledger, tool_call_id="call-2")
    assert first.id != second.id

    results = _run_together(
        lambda: ledger.execute(first.id, LATER),
        lambda: ledger.execute(second.id, LATER),
    )

    assert sorted(results) == [False, True]
    winner = ledger.executed_for("t1", first.booking_code)
    assert winner is not None
    assert winner.id == (first.id if results[0] else second.id)
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1


def test_the_state_survives_a_new_ledger_on_the_same_pool(pool: ConnectionPool):
    request = _open_auto_approved(PostgresRefundLedger(pool))
    assert PostgresRefundLedger(pool).execute(request.id, LATER) is True

    fresh = PostgresRefundLedger(pool)

    stored = fresh.get(request.id)
    assert stored is not None
    assert stored.status == RefundStatus.EXECUTED
    assert stored.executed_at == LATER
    executed = fresh.executed_for("t1", request.booking_code)
    assert executed is not None
    assert executed.id == request.id
    assert fresh.execute(request.id, LATER) is False
