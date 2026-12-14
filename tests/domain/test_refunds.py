"""Contract tests for the refund ledger.

They use only the `RefundLedger` Protocol's methods, so the same tests can run against any
implementation the `ledger` fixture provides.
"""

from datetime import UTC, datetime, timedelta

import pytest

from layover.domain.models import Booking
from layover.domain.policy import RefundAssessment, RefundBasis, assess_refund
from layover.domain.refunds import RefundLedger, RefundRequest, RefundStatus
from layover.domain.scenarios import build_booking

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=5)
BIG_LIMIT = 10_000_000  # the 5h-delay fare (R$ 1.240,00) is far below this
SMALL_LIMIT = 100_000  # ... and above this
RECOMMENDATION = "Reembolsar: atraso acima de 4 horas."


def _delay_booking() -> Booking:
    return build_booking("delay-5h", NOW)


def _eligible(limit: int) -> RefundAssessment:
    assessment = assess_refund(_delay_booking(), RefundBasis.DELAY, NOW, limit)
    assert assessment.eligible
    return assessment


def _open(
    ledger: RefundLedger, *, thread_id: str = "t1", tool_call_id: str = "call-1", limit: int
) -> RefundRequest:
    return ledger.open(
        thread_id, tool_call_id, _delay_booking(), _eligible(limit), RECOMMENDATION, NOW
    )


def test_open_copies_the_facts_into_the_request(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)

    booking = _delay_booking()
    assert request.id
    assert request.thread_id == "t1"
    assert request.tool_call_id == "call-1"
    assert request.booking_code == booking.code
    assert request.passenger_name == booking.passenger_name
    assert request.amount_cents == booking.fare_cents
    assert request.basis == RefundBasis.DELAY
    assert request.delay_minutes == booking.flight.delay_minutes
    assert request.article == "Art. 21, I"
    assert request.recommendation == RECOMMENDATION
    assert request.created_at == NOW
    assert request.decided_at is None
    assert request.decision_note is None
    assert request.executed_at is None
    assert ledger.get(request.id) == request


def test_open_above_the_limit_is_pending(ledger: RefundLedger):
    assert _open(ledger, limit=SMALL_LIMIT).status == RefundStatus.PENDING


def test_open_up_to_the_limit_is_auto_approved(ledger: RefundLedger):
    assert _open(ledger, limit=BIG_LIMIT).status == RefundStatus.AUTO_APPROVED


def test_open_the_same_pair_twice_returns_the_same_request(ledger: RefundLedger):
    first = _open(ledger, limit=SMALL_LIMIT)
    ledger.decide(first.id, True, "ok", LATER)

    second = ledger.open(
        "t1", "call-1", _delay_booking(), _eligible(SMALL_LIMIT), RECOMMENDATION, LATER
    )

    # Unchanged: still the one request, in the state the decision left it.
    assert second.id == first.id
    assert second.status == RefundStatus.APPROVED
    assert len(ledger.list()) == 1


def test_same_tool_call_id_in_two_threads_makes_two_requests(ledger: RefundLedger):
    first = _open(ledger, thread_id="t1", limit=SMALL_LIMIT)
    second = _open(ledger, thread_id="t2", limit=SMALL_LIMIT)

    assert first.id != second.id
    assert len(ledger.list()) == 2


def test_open_with_a_non_eligible_assessment_raises(ledger: RefundLedger):
    booking = build_booking("delay-5h", NOW)
    denied = assess_refund(booking, RefundBasis.CANCELLATION, NOW, SMALL_LIMIT)
    assert not denied.eligible

    with pytest.raises(ValueError):
        ledger.open("t1", "call-1", booking, denied, RECOMMENDATION, NOW)
    assert ledger.list() == []


def test_approve_moves_pending_to_approved(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)

    decided = ledger.decide(request.id, True, "tudo certo", LATER)

    assert decided.status == RefundStatus.APPROVED
    assert decided.decided_at == LATER
    assert decided.decision_note == "tudo certo"
    assert ledger.get(request.id) == decided


def test_reject_moves_pending_to_rejected(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)

    decided = ledger.decide(request.id, False, "sem comprovante", LATER)

    assert decided.status == RefundStatus.REJECTED
    assert decided.decided_at == LATER
    assert decided.decision_note == "sem comprovante"


def test_deciding_twice_changes_nothing(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)
    first = ledger.decide(request.id, True, "ok", LATER)

    second = ledger.decide(request.id, False, "mudei de ideia", LATER + timedelta(hours=1))

    assert second == first
    assert ledger.get(request.id) == first


def test_deciding_an_auto_approved_request_changes_nothing(ledger: RefundLedger):
    request = _open(ledger, limit=BIG_LIMIT)

    assert ledger.decide(request.id, False, "não", LATER) == request


def test_execute_gives_true_once_then_false(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)
    ledger.decide(request.id, True, "ok", LATER)
    executed_at = LATER + timedelta(minutes=1)

    assert ledger.execute(request.id, executed_at) is True
    assert ledger.execute(request.id, executed_at + timedelta(hours=1)) is False

    stored = ledger.get(request.id)
    assert stored is not None
    assert stored.status == RefundStatus.EXECUTED
    assert stored.executed_at == executed_at


def test_execute_works_for_an_auto_approved_request(ledger: RefundLedger):
    request = _open(ledger, limit=BIG_LIMIT)

    assert ledger.execute(request.id, LATER) is True
    assert ledger.execute(request.id, LATER) is False


def test_execute_on_a_pending_request_gives_false_and_changes_nothing(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)

    assert ledger.execute(request.id, LATER) is False
    assert ledger.get(request.id) == request


def test_execute_on_a_rejected_request_gives_false_and_changes_nothing(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)
    rejected = ledger.decide(request.id, False, "não", LATER)

    assert ledger.execute(request.id, LATER) is False
    assert ledger.get(request.id) == rejected


def test_deciding_an_executed_request_changes_nothing(ledger: RefundLedger):
    request = _open(ledger, limit=BIG_LIMIT)
    ledger.execute(request.id, LATER)
    executed = ledger.get(request.id)

    assert ledger.decide(request.id, False, "tarde demais", LATER) == executed


def test_executed_for_is_none_until_a_request_of_the_pair_is_executed(ledger: RefundLedger):
    request = _open(ledger, limit=BIG_LIMIT)

    assert ledger.executed_for("t1", request.booking_code) is None
    ledger.execute(request.id, LATER)

    executed = ledger.executed_for("t1", request.booking_code)
    assert executed is not None
    assert executed.id == request.id
    assert executed.status == RefundStatus.EXECUTED


def test_executed_for_does_not_cross_threads_or_booking_codes(ledger: RefundLedger):
    request = _open(ledger, limit=BIG_LIMIT)
    ledger.execute(request.id, LATER)

    assert ledger.executed_for("t2", request.booking_code) is None
    assert ledger.executed_for("t1", "LAY999") is None


def test_a_second_request_of_the_same_pair_cannot_be_executed(ledger: RefundLedger):
    first = _open(ledger, limit=BIG_LIMIT)
    second = _open(ledger, tool_call_id="call-2", limit=BIG_LIMIT)
    assert ledger.execute(first.id, LATER) is True

    assert ledger.execute(second.id, LATER) is False

    assert ledger.get(second.id) == second
    assert [r.id for r in ledger.list(RefundStatus.EXECUTED)] == [first.id]


def test_the_same_booking_code_in_another_thread_can_still_be_executed(ledger: RefundLedger):
    first = _open(ledger, limit=BIG_LIMIT)
    other_thread = _open(ledger, thread_id="t2", limit=BIG_LIMIT)

    assert ledger.execute(first.id, LATER) is True
    assert ledger.execute(other_thread.id, LATER) is True


def test_get_unknown_id_gives_none(ledger: RefundLedger):
    assert ledger.get("nope") is None


def test_decide_and_execute_with_an_unknown_id_raise_key_error(ledger: RefundLedger):
    with pytest.raises(KeyError):
        ledger.decide("nope", True, "x", NOW)
    with pytest.raises(KeyError):
        ledger.execute("nope", NOW)


def test_list_filters_by_status_and_puts_pending_first_then_the_latest_decided(
    ledger: RefundLedger,
):
    oldest = ledger.open(
        "t1", "call-1", _delay_booking(), _eligible(SMALL_LIMIT), RECOMMENDATION, NOW
    )
    middle = ledger.open(
        "t2",
        "call-1",
        _delay_booking(),
        _eligible(SMALL_LIMIT),
        RECOMMENDATION,
        NOW + timedelta(minutes=1),
    )
    newest = ledger.open(
        "t3",
        "call-1",
        _delay_booking(),
        _eligible(BIG_LIMIT),
        RECOMMENDATION,
        NOW + timedelta(minutes=2),
    )
    middle = ledger.decide(middle.id, True, "ok", LATER)

    # Waiting requests first, then the rest: `middle` is older, but it was decided last.
    assert [r.id for r in ledger.list()] == [oldest.id, middle.id, newest.id]
    assert [r.id for r in ledger.list(RefundStatus.PENDING)] == [oldest.id]
    assert [r.id for r in ledger.list(RefundStatus.APPROVED)] == [middle.id]
    assert [r.id for r in ledger.list(RefundStatus.AUTO_APPROVED)] == [newest.id]
    assert ledger.list(RefundStatus.EXECUTED) == []


def test_list_with_a_limit_keeps_the_newest_ones(ledger: RefundLedger):
    opened = [
        ledger.open(
            f"t{n}",
            "call-1",
            _delay_booking(),
            _eligible(SMALL_LIMIT),
            RECOMMENDATION,
            NOW + timedelta(minutes=n),
        )
        for n in range(4)
    ]
    newest_first = [r.id for r in reversed(opened)]

    assert [r.id for r in ledger.list(limit=2)] == newest_first[:2]
    assert [r.id for r in ledger.list(RefundStatus.PENDING, limit=3)] == newest_first[:3]
    assert [r.id for r in ledger.list(limit=4)] == newest_first
    assert [r.id for r in ledger.list(limit=99)] == newest_first
    assert [r.id for r in ledger.list(limit=None)] == newest_first
    assert ledger.list(RefundStatus.EXECUTED, limit=2) == []


def test_the_limit_holds_for_the_waiting_and_for_the_decided_apart(
    ledger: RefundLedger,
):
    old_pending = ledger.open(
        "t-old", "call-1", _delay_booking(), _eligible(SMALL_LIMIT), RECOMMENDATION, NOW
    )
    decided = [
        ledger.open(
            f"t{n}",
            "call-1",
            _delay_booking(),
            _eligible(BIG_LIMIT),
            RECOMMENDATION,
            NOW + timedelta(minutes=n + 1),
        )
        for n in range(60)
    ]
    newest_first = [r.id for r in reversed(decided)]

    listed = [r.id for r in ledger.list(limit=50)]

    assert listed == [old_pending.id, *newest_first[:50]]
    assert [r.id for r in ledger.list(RefundStatus.PENDING, limit=50)] == [old_pending.id]
    assert [r.id for r in ledger.list(RefundStatus.AUTO_APPROVED, limit=3)] == newest_first[:3]
    assert [r.id for r in ledger.list()] == [old_pending.id, *newest_first]


def test_many_abandoned_requests_do_not_push_the_decided_ones_out(ledger: RefundLedger):
    """In the public demo most visitors leave without deciding; their requests stay waiting."""
    decided = _open(ledger, thread_id="t-decided", limit=SMALL_LIMIT)
    ledger.decide(decided.id, True, "", NOW)
    for n in range(60):
        ledger.open(
            f"t{n}",
            "call-1",
            _delay_booking(),
            _eligible(SMALL_LIMIT),
            RECOMMENDATION,
            NOW + timedelta(minutes=n + 1),
        )

    listed = ledger.list(limit=50)

    assert [r.status for r in listed] == [RefundStatus.PENDING] * 50 + [RefundStatus.APPROVED]
    assert listed[-1].id == decided.id


def test_an_old_request_decided_now_comes_before_newer_automatic_ones(ledger: RefundLedger):
    old = _open(ledger, thread_id="t-old", limit=SMALL_LIMIT)
    for n in range(60):
        ledger.open(
            f"t{n}",
            "call-1",
            _delay_booking(),
            _eligible(BIG_LIMIT),
            RECOMMENDATION,
            NOW + timedelta(minutes=n + 1),
        )
    ledger.decide(old.id, False, "", NOW + timedelta(hours=3))

    assert ledger.list(limit=50)[0].id == old.id


def test_requests_are_frozen(ledger: RefundLedger):
    request = _open(ledger, limit=SMALL_LIMIT)

    with pytest.raises(ValueError):
        request.amount_cents = 1  # type: ignore[misc]
