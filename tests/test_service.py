"""The service on a real PostgreSQL: conversation, checkpoint and ledger all live there."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from langgraph.types import Command
from psycopg_pool import ConnectionPool

from layover.config import Mode, Settings
from layover.domain.refunds import RefundStatus
from layover.domain.scenarios import build_booking, list_scenarios
from layover.service import (
    ApprovalNotFound,
    ConversationAwaitingApproval,
    ConversationBusy,
    ConversationNotFound,
    ConversationService,
    ScenarioNotFound,
)
from layover.storage.conversations import ConversationStore
from layover.storage.refunds import PostgresRefundLedger

pytestmark = pytest.mark.integration

SCENARIO = next(s for s in list_scenarios() if s.id == "delay-5h")


@pytest.fixture
def ledger(pool: ConnectionPool) -> PostgresRefundLedger:
    return PostgresRefundLedger(pool)


def _pause(service: ConversationService) -> str:
    """A `delay-5h` conversation taken to the pause; returns its id."""
    conversation_id = service.start("delay-5h", None).id
    view = None
    for line in SCENARIO.suggested_messages:
        view = service.send(conversation_id, line)
        if view.status == "awaiting_approval":
            break
    assert view is not None and view.status == "awaiting_approval"
    return conversation_id


def _request_id(service: ConversationService, conversation_id: str) -> str:
    pending = service.get(conversation_id).pending_refund
    assert pending is not None
    return pending.request_id


def _cut_before_paying(
    service: ConversationService, ledger: PostgresRefundLedger, conversation_id: str
) -> None:
    """The process "dies" right before the payment: approved in the ledger, resumed, and the graph
    stopped ahead of `execute_refund` with nothing paid yet."""
    request_id = _request_id(service, conversation_id)
    ledger.decide(request_id, True, "ok", datetime.now(UTC))
    graph = service._graphs[Mode.SCRIPTED]
    config = {"configurable": {"thread_id": conversation_id}}
    graph.invoke(
        Command(resume={"approved": True, "note": "ok"}),
        config,
        interrupt_before=["execute_refund"],
        durability="sync",
    )
    cut = graph.get_state(config)
    assert cut.next == ("execute_refund",)
    assert not cut.interrupts
    assert ledger.list(RefundStatus.EXECUTED) == []


def _request_id_from_ledger(ledger: PostgresRefundLedger) -> str:
    (request,) = ledger.list()
    return request.id


def _agent_texts(service: ConversationService, conversation_id: str) -> list[str]:
    return [m.text for m in service.get(conversation_id).messages if m.role == "agent"]


def test_a_conversation_goes_from_the_first_line_to_a_paid_refund(
    service: ConversationService, ledger: PostgresRefundLedger
):
    conversation_id = service.start("delay-5h", None).id

    # The first line already asks for the money back, so the refund pauses the conversation there.
    paused = service.send(conversation_id, SCENARIO.suggested_messages[0])

    assert paused.status == "awaiting_approval"
    assert paused.pending_refund is not None
    assert paused.pending_refund.amount_cents == 124_000
    assert [r.id for r in ledger.list(RefundStatus.PENDING)] == [paused.pending_refund.request_id]

    approval = service.decide(paused.pending_refund.request_id, True, "Atraso comprovado.")

    assert approval.status == RefundStatus.EXECUTED
    assert approval.conversation_id == conversation_id
    done = service.get(conversation_id)
    assert done.status == "active"
    assert done.pending_refund is None
    assert done.booking.status == "REFUNDED"
    assert "reembolso" in done.messages[-1].text
    assert done.messages[-1].role == "agent"
    assert "21" in done.messages[-1].articles

    # The second line only shows once the refund is done; it asks for the money again, and the
    # answer says a booking is refunded once and gives the deadline of Art. 29.
    assert done.suggested_messages == [SCENARIO.suggested_messages[1]]
    asked = service.send(conversation_id, SCENARIO.suggested_messages[1])

    assert asked.status == "active"
    assert asked.messages[-1].articles == ["29"]
    assert "não posso pagar de novo" in asked.messages[-1].text
    assert asked.suggested_messages == []
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]  # still one refund


def test_a_new_process_continues_a_conversation_the_old_one_left_paused(
    make_service: Callable[[], ConversationService], ledger: PostgresRefundLedger
):
    first_process = make_service()
    conversation_id = _pause(first_process)
    request_id = _request_id(first_process, conversation_id)
    before = first_process.get(conversation_id)
    first_process.close()
    del first_process

    second_process = make_service()
    assert second_process.get(conversation_id) == before
    second_process.decide(request_id, True, "ok")

    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]
    after = second_process.get(conversation_id)
    assert after.status == "active"
    assert after.messages[: len(before.messages)] == before.messages
    assert len(after.messages) == len(before.messages) + 1


def test_send_while_paused_is_refused(service: ConversationService):
    conversation_id = _pause(service)
    before = service.get(conversation_id)

    with pytest.raises(ConversationAwaitingApproval):
        service.send(conversation_id, "Alguma novidade?")

    assert service.get(conversation_id) == before


def test_deciding_twice_pays_once_and_adds_nothing(
    service: ConversationService, ledger: PostgresRefundLedger
):
    conversation_id = _pause(service)
    request_id = _request_id(service, conversation_id)
    first = service.decide(request_id, True, "ok")
    messages = service.get(conversation_id).messages

    second = service.decide(request_id, True, "ok")
    contradicting = service.decide(request_id, False, "mudei de ideia")

    assert first.status == second.status == contradicting.status == RefundStatus.EXECUTED
    assert service.get(conversation_id).messages == messages
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]


def test_a_rejection_resumes_the_conversation_without_paying(
    service: ConversationService, ledger: PostgresRefundLedger
):
    conversation_id = _pause(service)
    request_id = _request_id(service, conversation_id)

    approval = service.decide(request_id, False, "Dados não conferem.")

    assert approval.status == RefundStatus.REJECTED
    view = service.get(conversation_id)
    assert view.status == "active"
    assert view.booking.status == "CONFIRMED"
    assert "Dados não conferem." in view.messages[-1].text
    assert ledger.list(RefundStatus.EXECUTED) == []


def test_the_ledger_wins_over_the_arguments_of_a_late_decide(
    service: ConversationService, ledger: PostgresRefundLedger
):
    """The process died between the ledger write and the resume; the retry says the opposite."""
    conversation_id = _pause(service)
    request_id = _request_id(service, conversation_id)
    ledger.decide(request_id, True, "ok", datetime.now(UTC))

    approval = service.decide(request_id, False, None)

    assert approval.status == RefundStatus.EXECUTED
    assert service.get(conversation_id).status == "active"
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]


def test_get_resumes_a_conversation_left_paused_on_an_approved_request(
    make_service: Callable[[], ConversationService], ledger: PostgresRefundLedger
):
    """The process died after the ledger write and before the resume: nobody can press a button."""
    dead_process = make_service()
    conversation_id = _pause(dead_process)
    request_id = _request_id(dead_process, conversation_id)
    ledger.decide(request_id, True, "ok", datetime.now(UTC))
    dead_process.close()
    del dead_process

    view = make_service().get(conversation_id)

    assert view.status == "active"
    assert view.pending_refund is None
    assert view.booking.status == "REFUNDED"
    assert view.messages[-1].role == "agent"
    assert "reembolso" in view.messages[-1].text
    assert ledger.get(request_id).status == RefundStatus.EXECUTED
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]

    again = make_service().get(conversation_id)

    assert len(again.messages) == len(view.messages)
    assert again == view
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]


def test_get_resumes_a_conversation_left_paused_on_a_rejected_request(
    make_service: Callable[[], ConversationService], ledger: PostgresRefundLedger
):
    dead_process = make_service()
    conversation_id = _pause(dead_process)
    request_id = _request_id(dead_process, conversation_id)
    ledger.decide(request_id, False, "Dados não conferem.", datetime.now(UTC))
    dead_process.close()
    del dead_process

    view = make_service().get(conversation_id)

    assert view.status == "active"
    assert view.booking.status == "CONFIRMED"
    assert "Dados não conferem." in view.messages[-1].text
    assert ledger.get(request_id).status == RefundStatus.REJECTED
    assert ledger.list(RefundStatus.EXECUTED) == []


def test_get_leaves_a_conversation_paused_on_a_pending_request_alone(
    service: ConversationService, ledger: PostgresRefundLedger
):
    conversation_id = _pause(service)
    before = service.get(conversation_id)

    after = service.get(conversation_id)

    assert before.status == after.status == "awaiting_approval"
    assert len(after.messages) == len(before.messages)
    assert after == before
    assert [r.status for r in ledger.list()] == [RefundStatus.PENDING]


def test_send_resumes_a_conversation_left_paused_on_a_decided_request(
    service: ConversationService, ledger: PostgresRefundLedger
):
    conversation_id = _pause(service)
    request_id = _request_id(service, conversation_id)
    ledger.decide(request_id, True, "ok", datetime.now(UTC))

    view = service.send(conversation_id, "Obrigada!")

    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]
    assert view.status == "active"
    assert [m.text for m in view.messages if m.role == "passenger"][-1] == "Obrigada!"


def test_send_finishes_a_run_that_a_crash_cut_before_paying(
    service: ConversationService, ledger: PostgresRefundLedger
):
    conversation_id = _pause(service)
    request_id = _request_id(service, conversation_id)
    ledger.decide(request_id, True, "ok", datetime.now(UTC))
    graph = service._graphs[Mode.SCRIPTED]
    config = {"configurable": {"thread_id": conversation_id}}
    # The process "dies" right before the payment: resumed, the graph stops ahead of the node.
    graph.invoke(
        Command(resume={"approved": True, "note": "ok"}),
        config,
        interrupt_before=["execute_refund"],
        durability="sync",
    )
    cut = graph.get_state(config)
    assert cut.next == ("execute_refund",)
    assert not cut.interrupts
    assert ledger.list(RefundStatus.EXECUTED) == []

    view = service.send(conversation_id, "Obrigada!")

    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]
    assert view.status == "active"
    assert view.booking.status == "REFUNDED"
    passenger = [m.text for m in view.messages if m.role == "passenger"]
    assert passenger[-1] == "Obrigada!"
    assert any("reembolso" in text for text in _agent_texts(service, conversation_id))


# --- one graph run per conversation: the lease --------------------------------------------------

HOLDER = "another-request"
LONG = timedelta(minutes=5)


def test_send_while_another_request_holds_the_lease_is_busy_and_leaves_it_alone(
    service: ConversationService, pool: ConnectionPool
):
    store = ConversationStore(pool)
    conversation_id = service.start("delay-5h", None).id
    assert store.acquire_run(conversation_id, HOLDER, LONG)

    with pytest.raises(ConversationBusy):
        service.send(conversation_id, SCENARIO.suggested_messages[0])

    assert service.get(conversation_id).messages == []
    assert store.acquire_run(conversation_id, "intruder", LONG) is False  # still the holder's
    store.release_run(conversation_id, HOLDER)

    view = service.send(conversation_id, SCENARIO.suggested_messages[0])

    assert view.messages[0].text == SCENARIO.suggested_messages[0]


def test_every_call_gives_the_lease_back(service: ConversationService, pool: ConnectionPool):
    store = ConversationStore(pool)

    def free(conversation_id: str) -> bool:
        taken = store.acquire_run(conversation_id, "probe", LONG)
        store.release_run(conversation_id, "probe")
        return taken

    conversation_id = _pause(service)
    assert free(conversation_id)
    with pytest.raises(ConversationAwaitingApproval):
        service.send(conversation_id, "Alguma novidade?")
    assert free(conversation_id)  # also when the send was refused
    service.get(conversation_id)
    assert free(conversation_id)
    service.decide(_request_id(service, conversation_id), True, None)
    assert free(conversation_id)


def test_get_while_another_request_runs_the_graph_does_not_touch_it(
    service: ConversationService, ledger: PostgresRefundLedger, pool: ConnectionPool
):
    store = ConversationStore(pool)
    conversation_id = _pause(service)
    _cut_before_paying(service, ledger, conversation_id)
    assert store.acquire_run(conversation_id, HOLDER, LONG)

    view = service.get(conversation_id)

    assert view.status == "running"
    assert view.pending_refund is None
    assert ledger.list(RefundStatus.EXECUTED) == []  # nothing resumed behind the holder's back
    assert service._graphs[Mode.SCRIPTED].get_state(
        {"configurable": {"thread_id": conversation_id}}
    ).next == ("execute_refund",)


def test_get_finishes_a_run_a_crash_cut_when_nobody_holds_the_lease(
    service: ConversationService, ledger: PostgresRefundLedger
):
    conversation_id = _pause(service)
    _cut_before_paying(service, ledger, conversation_id)

    view = service.get(conversation_id)

    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]
    assert view.status == "active"
    assert view.booking.status == "REFUNDED"
    assert "reembolso" in view.messages[-1].text
    assert service.get(conversation_id) == view
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]


def test_decide_while_another_request_holds_the_lease_records_it_and_resumes_later(
    service: ConversationService, ledger: PostgresRefundLedger, pool: ConnectionPool
):
    store = ConversationStore(pool)
    conversation_id = _pause(service)
    request_id = _request_id(service, conversation_id)
    assert store.acquire_run(conversation_id, HOLDER, LONG)

    approval = service.decide(request_id, True, "ok")

    assert approval.status == RefundStatus.APPROVED
    assert ledger.list(RefundStatus.EXECUTED) == []
    config = {"configurable": {"thread_id": conversation_id}}
    assert service._graphs[Mode.SCRIPTED].get_state(config).interrupts  # still paused
    store.release_run(conversation_id, HOLDER)

    view = service.get(conversation_id)

    assert view.status == "active"
    assert view.booking.status == "REFUNDED"
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]
    assert service.decide(request_id, True, "ok").status == RefundStatus.EXECUTED
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]


def test_decide_again_after_a_crash_that_followed_the_payment_finishes_the_run(
    service: ConversationService, ledger: PostgresRefundLedger
):
    """The node paid and the process died before the checkpoint: the retry must not pay twice."""
    conversation_id = _pause(service)
    _cut_before_paying(service, ledger, conversation_id)
    request_id = _request_id_from_ledger(ledger)
    assert ledger.execute(request_id, datetime.now(UTC)) is True  # the node ran, the save did not

    approval = service.decide(request_id, True, "ok")

    assert approval.status == RefundStatus.EXECUTED
    assert [r.status for r in ledger.list()] == [RefundStatus.EXECUTED]
    view = service.get(conversation_id)
    assert view.status == "active"
    assert view.booking.status == "REFUNDED"
    assert "reembolso" in view.messages[-1].text


def test_unknown_things_have_their_own_errors(service: ConversationService):
    with pytest.raises(ConversationNotFound):
        service.get("nope")
    with pytest.raises(ConversationNotFound):
        service.send("nope", "oi")
    with pytest.raises(ApprovalNotFound):
        service.decide("nope", True, None)
    with pytest.raises(ScenarioNotFound):
        service.start("no-such-scenario", None)


def test_the_view_before_and_after_the_first_message(
    service: ConversationService, ledger: PostgresRefundLedger
):
    started = service.start("delay-5h", "203.0.113.7")

    assert started.messages == []
    assert started.status == "active"
    assert started.scenario_id == "delay-5h"
    assert started.mode is Mode.SCRIPTED
    assert started.pending_refund is None
    assert started.suggested_messages == [SCENARIO.suggested_messages[0]]
    assert started.booking.code == SCENARIO.booking_code
    assert (started.usage.input_tokens, started.usage.output_tokens) == (0, 0)
    assert started.usage.cost_usd == 0.0
    assert service.get(started.id) == started

    after = service.send(started.id, SCENARIO.suggested_messages[0])

    assert [m.role for m in after.messages][0] == "passenger"
    assert after.messages[0].text == SCENARIO.suggested_messages[0]
    assert after.messages[0].articles == []
    assert after.messages[-1].role == "agent"
    assert after.messages[-1].articles == ["21"]
    assert after.suggested_messages == []  # the refund waits for a human: no line until it is paid
    assert after.usage.model_ms >= 0


def test_the_booking_dates_are_fixed_when_the_conversation_starts(
    service: ConversationService, pool: ConnectionPool
):
    started = service.start("delay-5h", None)
    created_at = ConversationStore(pool).get(started.id).created_at

    sent = service.send(started.id, SCENARIO.suggested_messages[0])

    assert sent.booking == build_booking("delay-5h", created_at)
    assert sent.booking == started.booking


def test_list_approvals_shows_the_pending_request_with_its_conversation(
    service: ConversationService,
):
    conversation_id = _pause(service)
    request_id = _request_id(service, conversation_id)

    pending = service.list_approvals(RefundStatus.PENDING)

    assert [a.id for a in pending] == [request_id]
    assert pending[0].conversation_id == conversation_id
    assert pending[0].amount_cents == 124_000
    assert service.list_approvals(RefundStatus.EXECUTED) == []
    assert [a.id for a in service.list_approvals(None)] == [request_id]


def test_close_calls_on_close_once(pool: ConnectionPool, ledger: PostgresRefundLedger):
    calls: list[int] = []
    probe = ConversationService(
        graphs={},
        conversations=ConversationStore(pool),
        ledger=ledger,
        clock=lambda: datetime.now(UTC),
        settings=Settings(_env_file=None),
        on_close=lambda: calls.append(1),
    )

    probe.close()
    probe.close()

    assert calls == [1]
