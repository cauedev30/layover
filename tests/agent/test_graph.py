import re
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.nodes import (
    _RIGHT_BY_BASIS,
    MAX_MODEL_CALLS_PER_TURN,
    TURN_LIMIT_TEXT,
    _choice_or_rebooking_notice,
    _with_notice,
    approval_notice,
    choice_notice,
    rebooking_notice,
    right_notice,
)
from layover.agent.prompts import build_system_prompt
from layover.agent.scripted import ScriptedChatModel, call, say
from layover.agent.steps import STEPS, ModelStep, PolicyStep, RefundStep, ToolStep, dump
from layover.agent.tools import (
    FLIGHTS_OFFERED,
    REFUND_DENIED,
    REFUND_EXECUTED,
    REFUND_FAILED,
    REFUND_REJECTED,
)
from layover.citations import extract_articles
from layover.domain.models import BookingStatus
from layover.domain.policy import (
    ART_CANCELLATION,
    ART_DELAY,
    ART_REBOOKING,
    DELAY_RIGHT_THRESHOLD_MINUTES,
    REFUND_DEADLINE_DAYS,
    WITHDRAWAL_MIN_ADVANCE_DAYS,
    WITHDRAWAL_WINDOW,
    RefundBasis,
)
from layover.domain.refunds import InMemoryRefundLedger, RefundStatus
from layover.domain.scenarios import alternative_flights, build_booking, make_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.types import RuleChunk

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
LIMIT_CENTS = 50_000
APPROVE = {"approved": True, "note": "Atraso comprovado."}
REJECT = {"approved": False, "note": "Reembolso fora da política."}


class SpyLedger(InMemoryRefundLedger):
    """An in-memory ledger that remembers what each `execute` call answered."""

    def __init__(self) -> None:
        super().__init__()
        self.execute_results: list[bool] = []

    def execute(self, request_id: str, now: datetime) -> bool:
        result = super().execute(request_id, now)
        self.execute_results.append(result)
        return result


class PayThenCrashLedger(SpyLedger):
    """Pays, then dies before anything is saved: a process killed right after `execute`."""

    def __init__(self) -> None:
        super().__init__()
        self.crash_next = True

    def execute(self, request_id: str, now: datetime) -> bool:
        result = super().execute(request_id, now)
        if result and self.crash_next:
            self.crash_next = False
            raise RuntimeError("process died after paying")
        return result


class SlowSaver(InMemorySaver):
    """A checkpointer whose saves take a while, so a graph that does not wait for them shows it."""

    def put(self, *args, **kwargs):
        time.sleep(0.1)
        return super().put(*args, **kwargs)


class WatchingLedger(InMemoryRefundLedger):
    """Records whether the checkpoint holding `pending_refund` was saved when money moved."""

    def __init__(self, saver: InMemorySaver, config: dict) -> None:
        super().__init__()
        self._saver = saver
        self._config = config
        self.saved_before_paying: list[bool] = []

    def execute(self, request_id: str, now: datetime) -> bool:
        latest = self._saver.get_tuple(self._config)
        values = latest.checkpoint["channel_values"] if latest else {}
        self.saved_before_paying.append(values.get("pending_refund") is not None)
        return super().execute(request_id, now)


def _refund_script(booking_code: str, basis: str) -> list:
    """get_booking, request_refund, then an answer that reacts to what the refund returned."""

    def conclude(tool_text: str) -> AIMessage:
        if tool_text.startswith(REFUND_EXECUTED):
            return say("Reembolso feito, conforme o Art. 21 da Resolução 400.")
        if tool_text.startswith(REFUND_DENIED):
            return say(
                "Não posso reembolsar: o Art. 21 da Resolução 400 exige atraso acima de 4 horas."
            )
        return say(f"Não consegui concluir: {tool_text}")

    return [
        call("get_booking", booking_code=booking_code),
        call(
            "request_refund",
            booking_code=booking_code,
            basis=basis,
            justification="O passageiro pede o reembolso.",
        ),
        conclude,
    ]


def _model(**scripts: list) -> ScriptedChatModel:
    return ScriptedChatModel(scripts=scripts)


def _deps(model: ScriptedChatModel, ledger: InMemoryRefundLedger | None = None) -> Deps:
    return Deps(
        model=model,
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=ledger if ledger is not None else InMemoryRefundLedger(),
        clock=lambda: NOW,
        approval_limit_cents=LIMIT_CENTS,
        flights=alternative_flights,
    )


def _start(scenario_id: str) -> dict:
    booking = build_booking(scenario_id, NOW)
    return {
        "messages": [HumanMessage(content="Preciso de ajuda com a minha reserva.")],
        "booking": booking.model_dump(mode="json"),
    }


def _config(thread_id: str = "thread-1") -> dict:
    return {"configurable": {"thread_id": thread_id}}


def _tool_texts(state: dict) -> list[str]:
    return [m.content for m in state["messages"] if isinstance(m, ToolMessage)]


def _only_request(ledger: InMemoryRefundLedger, status: RefundStatus):
    requests = ledger.list(status)
    assert len(requests) == 1
    return requests[0]


def _pause_on_delay_5h(graph, ledger: InMemoryRefundLedger, thread_id: str = "thread-1"):
    run_graph(graph, _start("delay-5h"), _config(thread_id))
    return _only_request(ledger, RefundStatus.PENDING)


def _decide_and_resume(graph, ledger, request, answer: dict, thread_id: str = "thread-1"):
    ledger.decide(request.id, answer["approved"], answer["note"] or "", NOW)
    return run_graph(graph, Command(resume=answer), _config(thread_id))


def test_the_tool_loop_ends_with_an_answer_that_cites_the_article():
    model = _model(
        LAY001=[
            call("get_booking", booking_code="LAY001"),
            call("search_rules", query="atraso de voo superior a quatro horas"),
            say("Você tem direito ao reembolso, conforme o Art. 21 da Resolução 400."),
        ]
    )
    graph = build_graph(_deps(model), InMemorySaver())

    result = run_graph(graph, _start("delay-5h"), _config())

    texts = _tool_texts(result)
    assert texts[0].startswith("Booking LAY001")
    assert "Art. 21" in texts[1]
    assert "Art. 21 da Resolução 400" in result["messages"][-1].content
    assert set(result["usage"]) == {"input_tokens", "output_tokens", "model_ms"}
    assert "pending_refund" not in result or result["pending_refund"] is None


def test_a_refund_above_the_limit_pauses_with_one_pending_request():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )

    result = run_graph(graph, _start("delay-5h"), _config())

    request = _only_request(ledger, RefundStatus.PENDING)
    assert request.amount_cents == 124_000
    assert request.recommendation == "O passageiro pede o reembolso."
    assert graph.get_state(_config()).next == ("human_approval",)
    assert result["__interrupt__"][0].value == {"request_id": request.id}
    assert result["pending_refund"]["request_id"] == request.id
    assert result["pending_refund"]["amount_cents"] == 124_000


def test_the_pause_tells_the_passenger_in_the_message_that_asks_for_the_refund():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)

    messages = graph.get_state(_config()).values["messages"]
    asking = messages[-1]
    assert [c["name"] for c in asking.tool_calls] == ["request_refund"]
    assert asking.text == (
        "Pelo Art. 21, I da Resolução 400, com atraso de mais de 4 horas você pode escolher "
        "entre reacomodação, reembolso e outra modalidade de transporte. Enviei seu pedido de "
        "reembolso de R$ 1.240,00. Como o valor passa do limite "
        "de aprovação automática, um atendente da nossa equipe precisa aprová-lo. Você recebe a "
        "resposta aqui assim que ele decidir."
    )
    assert extract_articles(asking.text) == ["21"]
    # get_booking and request_refund: the notice replaced the call's message, it added none.
    assert sum(1 for m in messages if isinstance(m, AIMessage) and m.tool_calls) == 2

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    # The tool result still comes right after the call: the provider requires that order.
    after = result["messages"]
    position = next(i for i, m in enumerate(after) if m.id == asking.id)
    assert isinstance(after[position + 1], ToolMessage)
    assert after[position + 1].tool_call_id == asking.tool_calls[0]["id"]


_WAIT = (
    "Enviei seu pedido de reembolso de R$ 1.240,00. Como o valor passa do limite de aprovação "
    "automática, um atendente da nossa equipe precisa aprová-lo. Você recebe a resposta aqui "
    "assim que ele decidir."
)


@pytest.mark.parametrize(
    ("basis", "article", "right", "articles"),
    [
        (
            RefundBasis.DELAY,
            "Art. 21, I",
            "Pelo Art. 21, I da Resolução 400, com atraso de mais de 4 horas você pode escolher "
            "entre reacomodação, reembolso e outra modalidade de transporte.",
            ["21"],
        ),
        (
            RefundBasis.CANCELLATION,
            "Art. 21, II",
            "Pelo Art. 21, II da Resolução 400, com o voo cancelado você pode escolher entre "
            "reacomodação, reembolso e outra modalidade de transporte.",
            ["21"],
        ),
        (
            RefundBasis.WITHDRAWAL,
            "Art. 11",
            "Pelo Art. 11 da Resolução 400, você pode desistir sem custo em até 24 horas do "
            "recebimento do comprovante da compra, quando ela foi feita com 7 dias ou mais de "
            "antecedência do voo.",
            ["11"],
        ),
    ],
)
def test_the_approval_notice_states_the_right_and_the_article_of_each_basis(
    basis, article, right, articles
):
    notice = approval_notice(basis, article, 124_000)

    assert notice == f"{right} {_WAIT}"
    assert extract_articles(notice) == articles


def test_every_refund_basis_has_a_sentence_for_the_notice():
    assert set(_RIGHT_BY_BASIS) == set(RefundBasis)


def test_the_hours_and_days_in_the_notice_are_the_policys_own():
    """The sentences repeat the policy's numbers in prose; if a constant moves, this fails."""
    delay = approval_notice(RefundBasis.DELAY, "Art. 21, I", 124_000)
    withdrawal = approval_notice(RefundBasis.WITHDRAWAL, "Art. 11", 124_000)

    assert f"mais de {DELAY_RIGHT_THRESHOLD_MINUTES // 60} horas" in delay
    assert DELAY_RIGHT_THRESHOLD_MINUTES % 60 == 0
    window_hours = WITHDRAWAL_WINDOW.total_seconds() / 3600
    assert f"em até {window_hours:.0f} horas do recebimento" in withdrawal
    assert f"{WITHDRAWAL_MIN_ADVANCE_DAYS} dias ou mais de antecedência" in withdrawal


def test_a_cancellation_above_the_limit_pauses_with_its_article_in_the_notice():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY002=_refund_script("LAY002", "CANCELLATION")), ledger), InMemorySaver()
    )

    run_graph(graph, _start("cancelled"), _config())

    asking = graph.get_state(_config()).values["messages"][-1]
    assert asking.text.startswith("Pelo Art. 21, II da Resolução 400, com o voo cancelado")
    assert "R$ 890,00" in asking.text
    assert extract_articles(asking.text) == ["21"]


def test_a_withdrawal_above_the_limit_pauses_with_its_article_in_the_notice():
    booking = make_booking(NOW, fare_cents=90_000, purchased_hours_ago=2, departs_in_days=15)
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(**{booking.code: _refund_script(booking.code, "WITHDRAWAL")}), ledger),
        InMemorySaver(),
    )
    start = {**_start("delay-5h"), "booking": booking.model_dump(mode="json")}

    run_graph(graph, start, _config())

    asking = graph.get_state(_config()).values["messages"][-1]
    assert asking.text.startswith("Pelo Art. 11 da Resolução 400, você pode desistir sem custo")
    assert "R$ 900,00" in asking.text
    assert extract_articles(asking.text) == ["11"]


def test_a_refund_paid_without_a_pause_gets_no_notice():
    graph = build_graph(
        _deps(_model(LAY003=_refund_script("LAY003", "WITHDRAWAL"))), InMemorySaver()
    )

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    assert not any("atendente" in m.text for m in result["messages"] if isinstance(m, AIMessage))


def test_the_notice_goes_after_the_model_text_and_before_the_call_in_provider_blocks():
    call_block = {"type": "function_call", "name": "request_refund", "call_id": "c1"}
    reply = AIMessage(
        id="r1",
        content=[{"type": "text", "text": "Certo."}, call_block],
        tool_calls=[{"name": "request_refund", "args": {}, "id": "c1"}],
    )

    noticed = _with_notice(reply, "Aviso.")

    assert noticed.id == "r1"
    assert noticed.content == [
        {"type": "text", "text": "Certo."},
        {"type": "text", "text": "\n\nAviso."},
        call_block,
    ]
    assert noticed.tool_calls == reply.tool_calls
    # What the passenger reads: the same blank line as with string content, never glued text.
    assert noticed.text == "Certo.\n\nAviso."
    bare = AIMessage(id="r4", content=[call_block], tool_calls=reply.tool_calls)
    assert _with_notice(bare, "Aviso.").content == [{"type": "text", "text": "Aviso."}, call_block]
    assert _with_notice(AIMessage(content="", id="r2"), "Aviso.").content == "Aviso."
    assert (
        _with_notice(AIMessage(content="Certo.", id="r3"), "Aviso.").content == "Certo.\n\nAviso."
    )


def test_approving_pays_once_and_the_booking_ends_refunded():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    assert ledger.get(request.id).status == RefundStatus.EXECUTED
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert result["pending_refund"] is None
    assert _tool_texts(result)[-1].startswith(f"{REFUND_EXECUTED}: R$ 1.240,00")
    assert "Art. 21 da Resolução 400" in result["messages"][-1].content
    assert graph.get_state(_config()).next == ()


REFUSED = "Um atendente analisou o seu pedido e não aprovou o reembolso."
REBOOKING_LEFT = "O Art. 21 da Resolução 400 também prevê a reacomodação em outro voo."


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("Documentos incompletos", f"{REFUSED} Motivo informado: Documentos incompletos"),
        # The real model took this one for no reason at all and said that none was given.
        (
            'Teste <b>negrito</b> & "aspas" ção',
            f'{REFUSED} Motivo informado: Teste <b>negrito</b> & "aspas" ção',
        ),
        ("", REFUSED),
        (None, REFUSED),
        ("  \n ", REFUSED),
    ],
)
def test_the_code_writes_the_refusal_with_the_note_as_it_is_and_calls_no_model(note, expected):
    """The model said "Não consegui solicitar o reembolso" of a request a human had refused."""
    ledger = InMemoryRefundLedger()
    # The script has nothing after the request: a model call would answer `SCRIPT_ENDED`.
    script = _refund_script("LAY001", "DELAY")[:2]
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    model_steps = sum(s["kind"] == "model" for s in graph.get_state(_config()).values["steps"])

    result = _decide_and_resume(graph, ledger, request, {"approved": False, "note": note})

    assert result["messages"][-1].text == f"{expected}\n{REBOOKING_LEFT}"
    assert sum(s["kind"] == "model" for s in result["steps"]) == model_steps
    assert result["steps"][-1]["kind"] == "approval"


def test_a_refused_withdrawal_does_not_speak_of_rebooking():
    # The flight is on time: art. 21 gives no rebooking, so the sentence would be false.
    booking = make_booking(
        NOW, fare_cents=90_000, purchased_hours_ago=20, departs_in_days=15
    ).model_copy(update={"code": "LAY003"})
    ledger = InMemoryRefundLedger()
    script = _refund_script("LAY003", "WITHDRAWAL")[:2]
    graph = build_graph(_deps(_model(LAY003=script), ledger), InMemorySaver())
    start = {**_start("withdrawal-24h"), "booking": booking.model_dump(mode="json")}
    run_graph(graph, start, _config())
    request = _only_request(ledger, RefundStatus.PENDING)

    result = _decide_and_resume(graph, ledger, request, {"approved": False, "note": None})

    assert result["messages"][-1].text == REFUSED


def test_rejecting_executes_nothing_and_the_agent_explains():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)

    result = _decide_and_resume(graph, ledger, request, REJECT)

    assert ledger.get(request.id).status == RefundStatus.REJECTED
    assert ledger.list(RefundStatus.EXECUTED) == []
    assert result["booking"]["status"] == BookingStatus.CONFIRMED
    assert result["pending_refund"] is None
    assert _tool_texts(result)[-1] == f"{REFUND_REJECTED}: {REJECT['note']}"
    assert "não aprovou" in result["messages"][-1].content
    # The message that asked (now with the notice) is still followed by its own result.
    messages = result["messages"]
    asking = next(i for i, m in enumerate(messages) if "Enviei seu pedido" in m.text)
    assert messages[asking + 1].tool_call_id == messages[asking].tool_calls[0]["id"]


def test_a_refund_up_to_the_limit_does_not_pause_and_is_executed():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY003=_refund_script("LAY003", "WITHDRAWAL")), ledger), InMemorySaver()
    )

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    assert "__interrupt__" not in result
    request = _only_request(ledger, RefundStatus.EXECUTED)
    assert request.amount_cents == 38_000
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert _tool_texts(result)[-1].startswith(f"{REFUND_EXECUTED}: R$ 380,00")


def test_a_denied_refund_opens_no_request_and_the_agent_refuses_citing_the_article():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY004=_refund_script("LAY004", "DELAY")), ledger), InMemorySaver()
    )

    result = run_graph(graph, _start("delay-40min"), _config())

    assert ledger.list() == []
    assert "__interrupt__" not in result
    assert _tool_texts(result)[-1].startswith(f"{REFUND_DENIED}: the delay is not over 4 hours")
    assert "Art. 21, I" in _tool_texts(result)[-1]
    assert "Art. 21 da Resolução 400" in result["messages"][-1].content
    assert result["booking"]["status"] == BookingStatus.CONFIRMED


def test_a_basis_mismatch_tells_the_model_to_check_the_booking_and_retry():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY002=_refund_script("LAY002", "DELAY")), ledger), InMemorySaver()
    )

    result = run_graph(graph, _start("cancelled"), _config())

    assert ledger.list() == []
    assert _tool_texts(result)[-1].startswith(REFUND_DENIED)
    assert "get_booking" in _tool_texts(result)[-1]
    assert "retry" in _tool_texts(result)[-1]


def test_a_second_run_of_execute_refund_pays_once_and_the_booking_still_ends_refunded():
    ledger = SpyLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)
    _decide_and_resume(graph, ledger, request, APPROVE)
    assert ledger.execute_results == [True]
    executed_at = ledger.get(request.id).executed_at

    # A crash between the payment and the checkpoint: go back to just before execute_refund.
    before_execute = next(
        snapshot
        for snapshot in graph.get_state_history(_config())
        if snapshot.next == ("execute_refund",)
    )
    assert before_execute.values["booking"]["status"] == BookingStatus.CONFIRMED
    replayed = run_graph(graph, None, before_execute.config)

    assert ledger.execute_results == [True, False]
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1
    assert ledger.get(request.id).executed_at == executed_at
    assert replayed["booking"]["status"] == BookingStatus.REFUNDED
    assert replayed["pending_refund"] is None
    executed_messages = [t for t in _tool_texts(replayed) if t.startswith(REFUND_EXECUTED)]
    assert len(executed_messages) == 1


def test_the_graph_can_be_rebuilt_with_the_same_checkpointer_between_pause_and_resume():
    saver = InMemorySaver()
    ledger = InMemoryRefundLedger()
    first = build_graph(_deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), saver)
    request = _pause_on_delay_5h(first, ledger)

    second = build_graph(_deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), saver)
    result = _decide_and_resume(second, ledger, request, APPROVE)

    assert ledger.get(request.id).status == RefundStatus.EXECUTED
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert len(ledger.list()) == 1


def test_request_refund_next_to_another_tool_gets_an_error_and_the_other_runs():
    ledger = InMemoryRefundLedger()
    both = AIMessage(
        content="",
        tool_calls=[
            {"name": "get_booking", "args": {"booking_code": "LAY001"}, "id": "x"},
            {
                "name": "request_refund",
                "args": {"booking_code": "LAY001", "basis": "DELAY", "justification": "Atraso."},
                "id": "y",
            },
        ],
    )
    model = _model(LAY001=[both, say("Vou pedir o reembolso separadamente.")])
    graph = build_graph(_deps(model, ledger), InMemorySaver())

    result = run_graph(graph, _start("delay-5h"), _config())

    first, second = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert first.tool_call_id == "call_0_0"
    assert first.content.startswith("Booking LAY001")
    assert second.tool_call_id == "call_0_1"
    assert "alone" in second.content
    assert ledger.list() == []
    assert "__interrupt__" not in result


def test_approving_while_the_ledger_is_still_pending_executes_nothing():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)

    # The resume value alone never releases money: nobody wrote the decision in the ledger.
    result = run_graph(graph, Command(resume=APPROVE), _config())

    assert ledger.get(request.id).status == RefundStatus.PENDING
    assert ledger.list(RefundStatus.EXECUTED) == []
    assert result["booking"]["status"] == BookingStatus.CONFIRMED
    assert result["pending_refund"] is None
    assert _tool_texts(result)[-1].startswith(REFUND_FAILED)


def test_a_booking_that_changed_while_the_request_waited_fails_without_touching_the_ledger():
    ledger = SpyLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)
    graph.update_state(
        _config(),
        {"booking": {**graph.get_state(_config()).values["booking"], "status": "REBOOKED"}},
    )

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    assert ledger.execute_results == []
    assert ledger.get(request.id).status == RefundStatus.APPROVED
    assert result["booking"]["status"] == BookingStatus.REBOOKED
    assert _tool_texts(result)[-1].startswith(REFUND_FAILED)


def test_two_conversations_of_the_same_scenario_open_two_separate_requests():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )

    run_graph(graph, _start("delay-5h"), _config("thread-a"))
    run_graph(graph, _start("delay-5h"), _config("thread-b"))

    pending = ledger.list(RefundStatus.PENDING)
    assert len(pending) == 2
    assert {request.thread_id for request in pending} == {"thread-a", "thread-b"}
    assert pending[0].id != pending[1].id
    assert pending[0].tool_call_id == pending[1].tool_call_id


@pytest.mark.parametrize(
    ("bad_call", "expected"),
    [
        (call("fly_to_the_moon", booking_code="LAY001"), "Unknown tool"),
        (call("get_booking"), "booking_code"),
        (call("rebook", booking_code="LAY001"), "flight_number"),
    ],
)
def test_an_unknown_tool_or_invalid_arguments_become_an_error_result(bad_call, expected):
    model = _model(LAY001=[bad_call, say("Desculpe, vou tentar de novo.")])
    graph = build_graph(_deps(model), InMemorySaver())

    result = run_graph(graph, _start("delay-5h"), _config())

    assert expected in _tool_texts(result)[0]
    assert result["messages"][-1].content == "Desculpe, vou tentar de novo."


def test_an_invalid_basis_becomes_an_error_result_and_opens_no_request():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "BOGUS")), ledger), InMemorySaver()
    )

    result = run_graph(graph, _start("delay-5h"), _config())

    assert ledger.list() == []
    assert "basis" in _tool_texts(result)[-1]
    assert "__interrupt__" not in result


def test_the_system_prompt_names_the_booking_and_the_ground_rules():
    prompt = build_system_prompt("LAY001")

    assert "LAY001" in prompt
    assert "português" in prompt
    assert "Art." in prompt
    assert "Resolução 400" in prompt
    assert "search_rules" in prompt
    assert "confirme" in prompt.lower()
    assert "já vale como confirmação" in prompt


def test_the_system_prompt_keeps_the_conversation_on_the_trip():
    prompt = build_system_prompt("LAY001")

    assert "Seu assunto é a viagem do passageiro" in prompt
    assert "não entre no assunto" in prompt
    # Small talk is not "another subject": the assistant must not turn cold.
    assert "Cumprimento, agradecimento e reclamação são normais" in prompt


def test_the_system_prompt_speaks_in_first_person_and_limits_our_team_to_the_approver():
    prompt = build_system_prompt("LAY001")

    assert "na primeira pessoa" in prompt
    assert '"eu troco seu voo"' in prompt
    assert '"Nossa equipe" é só o atendente que aprova' in prompt
    assert 'diga "a Layover oferece"' in prompt
    assert 'Nunca mande o passageiro "consultar a Layover"' in prompt
    assert "nossas regras" not in prompt


def test_the_system_prompt_cites_the_article_once_and_only_from_the_search_or_the_system():
    prompt = build_system_prompt("LAY001")

    assert "não veio da busca nem de uma resposta do sistema" in prompt
    assert "não repita a citação" in prompt
    assert "Não cite artigo que você não encontrou na busca" not in prompt


def test_the_system_prompt_lists_the_three_options_on_a_long_delay_or_a_cancellation():
    prompt = build_system_prompt("LAY001")

    assert "mais de 4 horas ou em cancelamento" in prompt
    assert "outra modalidade de transporte" in prompt
    assert "pergunte qual ele prefere" in prompt
    assert "balcão da Layover no aeroporto" in prompt


def test_the_system_prompt_names_the_next_right_on_a_short_delay():
    prompt = build_system_prompt("LAY001")

    assert "atraso de até 4 horas" in prompt
    assert "busque o Art. 27 e diga o que vale agora" in prompt
    assert "Art. 27" in prompt
    assert "inciso II" in prompt
    assert "inciso III" in prompt
    assert "revogada" in prompt


def test_the_system_prompt_corrects_a_claim_the_booking_contradicts_calmly():
    prompt = build_system_prompt("LAY001")

    assert "diga com calma o que consta" in prompt


def test_the_system_prompt_only_promises_what_the_tools_do():
    prompt = build_system_prompt("LAY001")

    assert "Só prometa o que suas ferramentas fazem" in prompt
    assert "encaminhar, abrir chamado, ligar ou avisar alguém" in prompt
    assert "Não repita a mesma busca na mesma resposta" in prompt


def test_the_system_prompt_says_the_refund_is_approved_and_sent_for_payment_not_paid():
    prompt = build_system_prompt("LAY001")

    assert "aprovado e enviado para pagamento" in prompt
    assert "já caiu" in prompt
    assert "Quando o reembolso for pago" not in prompt


def test_the_system_prompt_cites_an_article_on_a_denial_only_when_the_denial_has_one():
    prompt = build_system_prompt("LAY001")

    assert "Cite o artigo só se a negativa trouxer um" in prompt
    assert "regra da companhia, não cite artigo" in prompt
    assert "explique o motivo e o artigo ao passageiro" not in prompt


_DATE = re.compile(r"\d{2}/\d{2}/\d{4}")


def _dates_in(text: str) -> list[datetime]:
    return [datetime.strptime(found, "%d/%m/%Y") for found in _DATE.findall(text)]


def _assert_request_and_deadline_dates(text: str, requested: str) -> None:
    """The text names the request date, then the date `REFUND_DEADLINE_DAYS` days on."""
    assert REFUND_DEADLINE_DAYS == 7
    assert "7 days from the request" in text
    assert "Art. 29" in text
    assert "refunded" not in text
    assert "Do not say it was already received" in text
    first, second = _dates_in(text)
    assert first.strftime("%d/%m/%Y") == requested
    assert (second - first).days == REFUND_DEADLINE_DAYS


def test_an_executed_refund_says_approved_and_sent_for_payment_with_the_dates():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    text = _tool_texts(result)[-1]
    assert text == (
        f"{REFUND_EXECUTED}: R$ 1.240,00 approved and sent for payment for booking LAY001. "
        "The passenger asked for it on 03/12/2026; per Art. 29 the money reaches the passenger "
        "by 10/12/2026, 7 days from the request, by the means of payment of the purchase. "
        "Do not say it was already received."
    )
    _assert_request_and_deadline_dates(text, "03/12/2026")


def _approve_days_later(days: int, ledger=None):
    """Pause on delay-5h at NOW, then approve with the clock `days` days later: the paid text."""
    ledger = ledger if ledger is not None else InMemoryRefundLedger()
    clock = [NOW]
    deps = replace(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), clock=lambda: clock[0]
    )
    graph = build_graph(deps, InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    clock[0] = NOW + timedelta(days=days)
    return _tool_texts(_decide_and_resume(graph, ledger, request, APPROVE))[-1]


def test_the_paid_text_names_the_request_date_not_the_approval_date():
    text = _approve_days_later(2)

    assert "asked for it on 03/12/2026" in text
    assert "05/12/2026" not in text
    assert "have passed" not in text


def test_a_refund_approved_on_the_due_day_is_not_late():
    assert "have passed" not in _approve_days_later(7)


def test_a_refund_approved_after_the_due_date_tells_the_model_to_apologise():
    text = _approve_days_later(8)

    assert text.endswith(
        " The 7 days have passed: apologise for the delay and do not promise a new date."
    )
    _assert_request_and_deadline_dates(text, "03/12/2026")
    assert "by 10/12/2026" in text


class _LostRequestLedger(InMemoryRefundLedger):
    """A ledger that pays but cannot read a request back (`get` finds nothing)."""

    def get(self, request_id: str):
        return None


def _without_requested_at(graph, config: dict) -> None:
    """Rewrite the paused checkpoint as the one an older deploy saved: no `requested_at`."""
    pending = graph.get_state(config).values["pending_refund"]
    assert "requested_at" in pending
    older = {key: value for key, value in pending.items() if key != "requested_at"}
    graph.update_state(config, {"pending_refund": older})
    assert "requested_at" not in graph.get_state(config).values["pending_refund"]


def test_a_checkpoint_saved_before_requested_existed_uses_the_ledgers_request_date():
    ledger = InMemoryRefundLedger()
    clock = [NOW]
    deps = replace(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), clock=lambda: clock[0]
    )
    graph = build_graph(deps, InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    _without_requested_at(graph, _config())
    clock[0] = NOW + timedelta(days=3)  # the approver clicks "Aprovar" days after the request

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    text = _tool_texts(result)[-1]
    assert text.startswith(f"{REFUND_EXECUTED}: R$ 1.240,00 approved and sent")
    assert "asked for it on 03/12/2026" in text  # the ledger's date, not the clock's (06/12)
    assert "by 10/12/2026" in text
    assert "06/12/2026" not in text


def test_a_checkpoint_without_requested_at_and_no_request_in_the_ledger_uses_the_clock():
    ledger = _LostRequestLedger()
    clock = [NOW]
    deps = replace(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), clock=lambda: clock[0]
    )
    graph = build_graph(deps, InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    _without_requested_at(graph, _config())
    clock[0] = NOW + timedelta(days=3)

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    text = _tool_texts(result)[-1]
    assert "asked for it on 06/12/2026" in text
    assert "by 13/12/2026" in text


def test_the_request_date_is_the_one_in_brasilia_not_in_utc():
    # 01:30 UTC on the 4th is still the 3rd, 22:30, in Brasília.
    late = datetime(2026, 12, 4, 1, 30, tzinfo=UTC)
    ledger = InMemoryRefundLedger()
    deps = replace(
        _deps(_model(LAY003=_refund_script("LAY003", "WITHDRAWAL")), ledger), clock=lambda: late
    )
    graph = build_graph(deps, InMemorySaver())

    start = {
        "messages": [HumanMessage(content="Quero cancelar.")],
        "booking": build_booking("withdrawal-24h", late).model_dump(mode="json"),
    }

    result = run_graph(graph, start, _config())

    _assert_request_and_deadline_dates(_tool_texts(result)[-1], "03/12/2026")


def test_an_auto_refund_below_the_limit_carries_the_same_facts():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY003=_refund_script("LAY003", "WITHDRAWAL")), ledger), InMemorySaver()
    )

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    text = _tool_texts(result)[-1]
    assert text.startswith(
        f"{REFUND_EXECUTED}: R$ 380,00 approved and sent for payment for booking LAY003. "
        "The passenger asked for it on 03/12/2026; "
    )
    assert "7 days have passed" not in text
    _assert_request_and_deadline_dates(text, "03/12/2026")


def test_a_replayed_execution_carries_the_original_request_date_and_the_deadline():
    ledger = SpyLedger()
    later = [NOW]
    deps = replace(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger),
        clock=lambda: later[0],
    )
    graph = build_graph(deps, InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    _decide_and_resume(graph, ledger, request, APPROVE)
    before_execute = next(
        snapshot
        for snapshot in graph.get_state_history(_config())
        if snapshot.next == ("execute_refund",)
    )
    later[0] = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)  # the replay happens days later

    replayed = run_graph(graph, None, before_execute.config)

    assert ledger.execute_results == [True, False]
    text = [t for t in _tool_texts(replayed) if t.startswith(REFUND_EXECUTED)][0]
    assert "approved and sent for payment" in text
    _assert_request_and_deadline_dates(text, "03/12/2026")


def test_the_already_paid_answer_carries_the_same_facts():
    ledger = PayThenCrashLedger()
    script = _refund_twice_script("LAY003", "WITHDRAWAL")
    graph = build_graph(_deps(_model(LAY003=script), ledger), InMemorySaver())
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, _start("withdrawal-24h"), _config())

    result = run_graph(graph, {"messages": [HumanMessage(content="E o meu reembolso?")]}, _config())

    text = _tool_texts(result)[-1]
    assert text.startswith(
        f"{REFUND_EXECUTED}: R$ 380,00 was already approved and sent for payment for booking "
        "LAY003. The passenger asked for it on 03/12/2026; "
    )
    _assert_request_and_deadline_dates(text, "03/12/2026")


def _refund_twice_script(booking_code: str, basis: str) -> list:
    """The model asks for the refund, and asks again (new call id) after the passenger writes."""
    refund = call(
        "request_refund",
        booking_code=booking_code,
        basis=basis,
        justification="O passageiro pede o reembolso.",
    )
    return [call("get_booking", booking_code=booking_code), refund, refund, say("Tudo certo.")]


def test_a_crash_after_paying_does_not_let_a_new_message_refund_the_booking_again():
    ledger = PayThenCrashLedger()
    script = _refund_twice_script("LAY003", "WITHDRAWAL")
    graph = build_graph(_deps(_model(LAY003=script), ledger), InMemorySaver())
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, _start("withdrawal-24h"), _config())
    assert ledger.execute_results == [True]

    # No resume: the passenger writes again and the model asks for the refund again.
    result = run_graph(graph, {"messages": [HumanMessage(content="E o meu reembolso?")]}, _config())

    assert len(ledger.list()) == 1
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1
    assert ledger.execute_results == [True]
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert result["pending_refund"] is None
    assert _tool_texts(result)[-1].startswith(f"{REFUND_EXECUTED}: R$ 380,00")
    assert "already" in _tool_texts(result)[-1]


def test_a_crash_after_an_approval_does_not_open_a_second_pending_request():
    ledger = PayThenCrashLedger()
    script = _refund_twice_script("LAY001", "DELAY")
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    ledger.decide(request.id, True, APPROVE["note"], NOW)
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, Command(resume=APPROVE), _config())

    result = run_graph(graph, {"messages": [HumanMessage(content="E o meu reembolso?")]}, _config())

    assert ledger.list(RefundStatus.PENDING) == []
    assert len(ledger.list()) == 1
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert "already" in _tool_texts(result)[-1]


def test_the_checkpoint_before_a_payment_is_saved_before_the_money_moves():
    saver = SlowSaver()
    ledger = WatchingLedger(saver, _config())
    graph = build_graph(_deps(_model(LAY003=_refund_script("LAY003", "WITHDRAWAL")), ledger), saver)

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    assert ledger.saved_before_paying == [True]
    assert result["booking"]["status"] == BookingStatus.REFUNDED


def _ask_again_after_a_refund_script(booking_code: str, basis: str) -> list:
    """A completed refund, then the passenger writes again and the model asks for it once more."""
    refund = call(
        "request_refund",
        booking_code=booking_code,
        basis=basis,
        justification="O passageiro pede o reembolso.",
    )
    return [
        call("get_booking", booking_code=booking_code),
        refund,
        say("Reembolso feito."),
        refund,
        lambda tool_text: say(f"Não posso reembolsar de novo: {tool_text}"),
    ]


def _assert_the_airlines_rule_without_an_article(tool_text: str) -> None:
    """What the model reads for a status denial: the airline's rule, no article, no `(None)`."""
    assert "airline's rule, not Resolution 400" in tool_text
    assert "Art." not in tool_text
    assert "None" not in tool_text
    assert tool_text.rstrip(".").endswith("so cite no article for it")


def _write_again() -> dict:
    return {"messages": [HumanMessage(content="Pode reembolsar mais uma vez?")]}


def test_asking_again_after_an_automatic_refund_is_denied_without_an_error():
    ledger = InMemoryRefundLedger()
    script = _ask_again_after_a_refund_script("LAY003", "WITHDRAWAL")
    graph = build_graph(_deps(_model(LAY003=script), ledger), InMemorySaver())
    run_graph(graph, _start("withdrawal-24h"), _config())

    result = run_graph(graph, _write_again(), _config())

    assert len(ledger.list()) == 1
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert result["pending_refund"] is None
    assert _tool_texts(result)[-1].startswith(f"{REFUND_DENIED}: the booking was already refunded")
    _assert_the_airlines_rule_without_an_article(_tool_texts(result)[-1])


def test_asking_again_after_an_approved_refund_is_denied_without_an_error():
    ledger = InMemoryRefundLedger()
    script = _ask_again_after_a_refund_script("LAY001", "DELAY")
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    _decide_and_resume(graph, ledger, request, APPROVE)

    result = run_graph(graph, _write_again(), _config())

    assert len(ledger.list()) == 1
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert _tool_texts(result)[-1].startswith(f"{REFUND_DENIED}: the booking was already refunded")
    _assert_the_airlines_rule_without_an_article(_tool_texts(result)[-1])


def test_a_refund_asked_after_a_rebooking_is_denied_as_the_airlines_rule():
    script = [
        call("get_booking", booking_code="LAY002"),
        call("list_rebooking_options", booking_code="LAY002"),
        call("rebook", booking_code="LAY002", flight_number="VOO7001"),
        say("Reacomodado."),
        call(
            "request_refund",
            booking_code="LAY002",
            basis="CANCELLATION",
            justification="O passageiro mudou de ideia.",
        ),
        lambda tool_text: say(f"Não posso reembolsar: {tool_text}"),
    ]
    ledger = InMemoryRefundLedger()
    graph = build_graph(_deps(_model(LAY002=script), ledger), InMemorySaver())
    run_graph(graph, _start("cancelled"), _config())

    result = run_graph(graph, _write_again(), _config())

    assert ledger.list() == []
    assert result["booking"]["status"] == BookingStatus.REBOOKED
    denial = _tool_texts(result)[-1]
    assert denial.startswith(f"{REFUND_DENIED}: the booking was already rebooked")
    _assert_the_airlines_rule_without_an_article(denial)


def test_a_rebooking_denial_keeps_the_instruction_for_the_model_out_of_the_panels_step():
    ledger = InMemoryRefundLedger()
    script = _rebook_after_a_crash_script("LAY003", "WITHDRAWAL")
    graph = build_graph(_deps(_model(LAY003=script), ledger), InMemorySaver())
    result = run_graph(graph, _start("withdrawal-24h"), _config())

    result = run_graph(graph, {"messages": [HumanMessage(content="Quero outro voo.")]}, _config())

    tool_steps = [step for step in _steps_in(result) if step.kind == "tool"]
    denied = [step for step in tool_steps if step.result.startswith("Rebooking is not allowed")]
    assert denied
    for step in denied:
        assert "airline's rule, not Resolution 400" in step.result
        assert "cite no article" not in step.result
    told = [t for t in _tool_texts(result) if t.startswith("Rebooking is not allowed")]
    assert told
    assert all(t.endswith("so cite no article for it.") for t in told)


def _rebook_after_a_crash_script(booking_code: str, basis: str) -> list:
    """The refund request, then (after the crash and a new message) the model tries to rebook."""
    return [
        call("get_booking", booking_code=booking_code),
        call(
            "request_refund",
            booking_code=booking_code,
            basis=basis,
            justification="O passageiro pede o reembolso.",
        ),
        call("list_rebooking_options", booking_code=booking_code),
        call("rebook", booking_code=booking_code, flight_number="VOO7001"),
        say("Vou verificar a reserva."),
    ]


def test_a_crash_after_an_automatic_refund_does_not_let_the_booking_be_rebooked():
    # A delayed flight (so rebooking is allowed by the policy) with a fare under the limit.
    booking = make_booking(
        NOW, delay_minutes=300, fare_cents=30_000, purchased_hours_ago=720, departs_in_days=1
    )
    ledger = PayThenCrashLedger()
    script = _rebook_after_a_crash_script(booking.code, "DELAY")
    graph = build_graph(_deps(_model(**{booking.code: script}), ledger), InMemorySaver())
    start = {**_start("delay-5h"), "booking": booking.model_dump(mode="json")}
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, start, _config())
    assert ledger.execute_results == [True]

    result = run_graph(graph, {"messages": [HumanMessage(content="Quero outro voo.")]}, _config())

    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert not any(text.startswith("REBOOKED") for text in _tool_texts(result))
    assert "not allowed" in _tool_texts(result)[-1]
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1


def test_a_crash_after_an_approved_refund_does_not_let_the_booking_be_rebooked():
    ledger = PayThenCrashLedger()
    script = _rebook_after_a_crash_script("LAY001", "DELAY")
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    ledger.decide(request.id, True, APPROVE["note"], NOW)
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, Command(resume=APPROVE), _config())

    result = run_graph(graph, {"messages": [HumanMessage(content="Quero outro voo.")]}, _config())

    assert result["booking"]["status"] == BookingStatus.REFUNDED
    assert not any(text.startswith("REBOOKED") for text in _tool_texts(result))
    assert "not allowed" in _tool_texts(result)[-1]
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1


def test_a_model_that_never_stops_calling_tools_is_cut_off_and_the_next_message_works():
    endless = call("get_booking", booking_code="LAY001")
    script = [endless] * MAX_MODEL_CALLS_PER_TURN + [say("não usado"), say("Agora sim.")]
    graph = build_graph(_deps(_model(LAY001=script)), InMemorySaver())

    first = run_graph(graph, _start("delay-5h"), _config())

    model_replies = [m for m in first["messages"] if isinstance(m, AIMessage) and m.tool_calls]
    assert len(model_replies) == MAX_MODEL_CALLS_PER_TURN
    assert first["messages"][-1].content == TURN_LIMIT_TEXT
    assert not first["messages"][-1].tool_calls
    assert "__interrupt__" not in first
    assert graph.get_state(_config()).next == ()

    second = run_graph(graph, {"messages": [HumanMessage(content="Oi de novo.")]}, _config())

    assert second["messages"][-1].content == "Agora sim."


def test_the_cut_off_text_does_not_claim_failure_when_the_tenth_call_paid_a_refund():
    refund = call(
        "request_refund",
        booking_code="LAY003",
        basis="WITHDRAWAL",
        justification="O passageiro pede o reembolso.",
    )
    script = [call("get_booking", booking_code="LAY003")] * (MAX_MODEL_CALLS_PER_TURN - 1) + [
        refund
    ]
    ledger = InMemoryRefundLedger()
    graph = build_graph(_deps(_model(LAY003=script), ledger), InMemorySaver())

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    assert len(ledger.list(RefundStatus.EXECUTED)) == 1
    assert result["booking"]["status"] == BookingStatus.REFUNDED
    last = result["messages"][-1].content
    assert last == TURN_LIMIT_TEXT
    assert "não consegui concluir" not in last


REBOOKING_NOTICE = rebooking_notice(ART_REBOOKING)


def _answer_after(scenario_id: str, booking_code: str, script: list) -> str:
    """The last message of a one-turn conversation that follows `script`."""
    graph = build_graph(_deps(_model(**{booking_code: script})), InMemorySaver())
    return run_graph(graph, _start(scenario_id), _config())["messages"][-1].text


def _offer(booking_code: str) -> dict:
    return call("list_rebooking_options", booking_code=booking_code)


def _rebook(booking_code: str, flight: str = "VOO7001") -> dict:
    return call("rebook", booking_code=booking_code, flight_number=flight)


def test_the_rebooking_notice_states_the_right_and_its_article():
    assert REBOOKING_NOTICE == "Pelo Art. 28 da Resolução 400, a reacomodação é gratuita."
    assert extract_articles(REBOOKING_NOTICE) == ["28"]


CHOICE_NOTICE_CANCELLED = choice_notice(ART_CANCELLATION)
CHOICE_NOTICE_DELAY = choice_notice(ART_DELAY)


def test_the_choice_notice_says_the_passenger_chooses_and_cites_both_articles():
    assert CHOICE_NOTICE_CANCELLED == (
        "Pelo Art. 21, II da Resolução 400, a escolha é sua: posso trocar seu voo por um dos "
        "voos disponíveis, "
        "sem custo (Art. 28), ou pedir o reembolso da passagem. Outro meio de transporte é "
        "combinado no nosso balcão no aeroporto."
    )
    assert extract_articles(CHOICE_NOTICE_CANCELLED) == ["21", "28"]
    assert CHOICE_NOTICE_DELAY.startswith("Pelo Art. 21, I da Resolução 400, a escolha é sua")


def test_flights_offered_for_a_cancelled_flight_state_the_choice_of_art_21_ii():
    answer = _answer_after("cancelled", "LAY002", [_offer("LAY002"), say("Estes são os voos.")])

    assert answer == f"Estes são os voos.\n\n{CHOICE_NOTICE_CANCELLED}"


def test_flights_offered_for_a_long_delay_state_the_choice_of_art_21_i():
    delayed = make_booking(
        NOW, delay_minutes=300, fare_cents=89_000, purchased_hours_ago=720, departs_in_days=1
    )
    start = {
        "messages": [HumanMessage(content="Preciso de ajuda.")],
        "booking": delayed.model_dump(mode="json"),
    }
    script = [_offer(delayed.code), say("Estes são os voos.")]
    graph = build_graph(_deps(_model(**{delayed.code: script})), InMemorySaver())

    answer = run_graph(graph, start, _config())["messages"][-1].text

    assert answer == f"Estes são os voos.\n\n{CHOICE_NOTICE_DELAY}"


def test_flights_offered_on_the_delay_5h_scenario_state_the_choice():
    answer = _answer_after("delay-5h", "LAY001", [_offer("LAY001"), say("Estes são os voos.")])

    assert answer == f"Estes são os voos.\n\n{CHOICE_NOTICE_DELAY}"


def test_an_answer_that_already_gives_the_choice_gets_no_choice_notice():
    text = "Pelo Art. 21 da Resolução 400, você escolhe: outro voo ou o reembolso. Sem custo."

    answer = _answer_after("cancelled", "LAY002", [_offer("LAY002"), say(text)])

    # The choice is said, so no choice notice; art. 28 is missing, so the short rule adds it.
    assert answer == f"{text}\n\n{REBOOKING_NOTICE}"


@pytest.mark.parametrize(
    "text",
    [
        "Pelo Art. 21, você escolhe: outro voo ou reembolsar a passagem.",
        "Pelo Art. 21, você pode ser reembolsado ou trocar de voo.",
        "Pelo Art. 21, você escolhe entre outro voo e a devolução do valor.",
        "Pelo Art. 21, você escolhe entre outro voo e o dinheiro de volta.",
    ],
    ids=["reembolsar", "reembolsado", "devolução", "dinheiro de volta"],
)
def test_other_words_for_the_refund_also_count_as_stating_the_choice(text: str):
    answer = _answer_after("cancelled", "LAY002", [_offer("LAY002"), say(text)])

    # The choice is said in other words: no choice notice, only the missing art. 28.
    assert answer == f"{text}\n\n{REBOOKING_NOTICE}"


def test_an_answer_that_gives_the_choice_and_art_28_gets_nothing():
    text = "Art. 21: você escolhe o reembolso ou um voo sem custo (Art. 28)."

    assert _answer_after("cancelled", "LAY002", [_offer("LAY002"), say(text)]) == text


@pytest.mark.parametrize(
    "text",
    ["Art. 21: a escolha é sua.", "Posso fazer o reembolso, se quiser."],
    ids=["art 21 without refund", "refund without art 21"],
)
def test_an_answer_with_only_half_of_the_choice_still_gets_the_notice(text: str):
    answer = _answer_after("cancelled", "LAY002", [_offer("LAY002"), say(text)])

    assert answer == f"{text}\n\n{CHOICE_NOTICE_CANCELLED}"


def test_the_notice_never_comes_twice_in_one_answer():
    script = [_offer("LAY002"), _offer("LAY002"), say("Estes são os voos.")]

    answer = _answer_after("cancelled", "LAY002", script)

    assert answer.count(CHOICE_NOTICE_CANCELLED) == 1
    assert REBOOKING_NOTICE not in answer


def test_a_booking_moved_in_the_turn_gets_only_the_art_28_rule():
    answer = _answer_after(
        "cancelled",
        "LAY002",
        [_offer("LAY002"), _rebook("LAY002"), say("Pelo Art. 21, a escolha é sua.")],
    )

    assert answer == f"Pelo Art. 21, a escolha é sua.\n\n{REBOOKING_NOTICE}"


def test_a_booking_moved_in_the_turn_that_cites_art_28_gets_nothing():
    text = "Sem custo, como prevê o art. 28 da Resolução 400."

    script = [_offer("LAY002"), _rebook("LAY002"), say(text)]

    assert _answer_after("cancelled", "LAY002", script) == text


def test_a_long_delay_without_flights_listed_gets_no_choice_notice():
    short = make_booking(
        NOW, delay_minutes=180, fare_cents=89_000, purchased_hours_ago=720, departs_in_days=1
    )
    start = {
        "messages": [HumanMessage(content="Preciso de ajuda.")],
        "booking": short.model_dump(mode="json"),
    }
    text = "Com 3 horas de atraso a troca ainda não é um direito."
    graph = build_graph(
        _deps(_model(**{short.code: [_offer(short.code), say(text)]})), InMemorySaver()
    )

    result = run_graph(graph, start, _config())

    assert not any(t.startswith(FLIGHTS_OFFERED) for t in _tool_texts(result))
    assert result["messages"][-1].text == text


def test_a_denied_rebooking_gets_no_notice():
    text = "O atraso de 40 minutos não dá direito à troca."

    assert _answer_after("delay-40min", "LAY004", [_offer("LAY004"), say(text)]) == text


def test_a_flight_that_was_not_offered_gets_no_notice():
    text = "Não encontrei esse voo."

    assert _answer_after("cancelled", "LAY002", [_rebook("LAY002", "VOO9999"), say(text)]) == text


def test_no_available_flight_gets_no_notice():
    deps = replace(_deps(_model(LAY002=[_offer("LAY002"), say("Não há voos.")])), flights=_none)
    graph = build_graph(deps, InMemorySaver())

    result = run_graph(graph, _start("cancelled"), _config())

    assert result["messages"][-1].text == "Não há voos."


def _none(booking, now) -> list:
    return []


def _offer_then_ask_for_the_refund(text: str) -> tuple:
    """A delayed flight, so flights are offered; then a refund that pauses for a human."""
    refund = call(
        "request_refund",
        booking_code="LAY001",
        basis="DELAY",
        justification="O passageiro preferiu o reembolso.",
    )
    ledger = InMemoryRefundLedger()
    script = [_offer("LAY001"), refund, say(text)]
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    return graph, ledger, request


def test_a_turn_that_ends_in_a_refund_gets_no_notice():
    text = "Seu reembolso foi pago."
    graph, ledger, request = _offer_then_ask_for_the_refund(text)

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    assert any(t.startswith(FLIGHTS_OFFERED) for t in _tool_texts(result))
    assert result["messages"][-1].text == text


def test_a_refusal_after_flights_were_offered_names_the_rebooking_once():
    graph, ledger, request = _offer_then_ask_for_the_refund("não usado")

    result = _decide_and_resume(graph, ledger, request, REJECT)

    answer = f"{REFUSED} Motivo informado: {REJECT['note']}\n{REBOOKING_LEFT}"
    assert result["messages"][-1].text == answer


def test_flights_offered_after_a_refused_refund_get_only_the_art_28_notice():
    """The choice sentence offers the refund again, right after a human refused it."""
    refund = call(
        "request_refund",
        booking_code="LAY001",
        basis="DELAY",
        justification="O passageiro pediu o reembolso.",
    )
    ledger = InMemoryRefundLedger()
    script = [refund, say("não usado"), _offer("LAY001"), say("Estes são os voos.")]
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)
    _decide_and_resume(graph, ledger, request, REJECT)

    result = run_graph(graph, {"messages": [HumanMessage("Quais voos?")]}, _config())

    assert any(t.startswith(FLIGHTS_OFFERED) for t in _tool_texts(result))
    assert result["messages"][-1].text == f"Estes são os voos.\n\n{REBOOKING_NOTICE}"


def test_a_booking_moved_in_a_later_turn_than_the_offer_gets_the_article():
    offered = "Qual voo? (Art. 28 da Resolução 400)"
    script = [_offer("LAY002"), say(offered), _rebook("LAY002"), say("Pronto.")]
    graph = build_graph(_deps(_model(LAY002=script)), InMemorySaver())
    run_graph(graph, _start("cancelled"), _config())

    result = run_graph(graph, {"messages": [HumanMessage("O primeiro")]}, _config())

    assert result["messages"][-1].text == f"Pronto.\n\n{REBOOKING_NOTICE}"


def test_a_choice_stated_in_an_earlier_turn_is_not_written_again_when_flights_are_listed():
    """Turn 1 cites art. 21 and the refund and asks; turn 2 lists flights without citing."""
    asked = "Pelo Art. 21 você escolhe: outro voo ou o reembolso. Qual prefere?"
    script = [say(asked), _offer("LAY002"), say("Estes são os voos.")]
    graph = build_graph(_deps(_model(LAY002=script)), InMemorySaver())
    run_graph(graph, _start("cancelled"), _config())

    result = run_graph(graph, {"messages": [HumanMessage("Quero outro voo")]}, _config())

    assert any(t.startswith(FLIGHTS_OFFERED) for t in _tool_texts(result))
    # Only the art. 28 rule: the refund is not offered again to a passenger who chose the flight.
    assert result["messages"][-1].text == f"Estes são os voos.\n\n{REBOOKING_NOTICE}"


def test_flights_listed_again_in_a_later_turn_get_no_second_choice_notice():
    script = [_offer("LAY002"), say("Estes são os voos."), _offer("LAY002"), say("De novo.")]
    graph = build_graph(_deps(_model(LAY002=script)), InMemorySaver())

    first = run_graph(graph, _start("cancelled"), _config())
    second = run_graph(graph, {"messages": [HumanMessage("Mostre de novo")]}, _config())

    assert first["messages"][-1].text == f"Estes são os voos.\n\n{CHOICE_NOTICE_CANCELLED}"
    assert second["messages"][-1].text == f"De novo.\n\n{REBOOKING_NOTICE}"


def _flights_in_turn_one_state() -> dict:
    """Turn 1 listed flights and its answer did not state the choice; turn 2 is running."""
    booking = build_booking("cancelled", NOW)
    shown = ToolStep(
        turn=1,
        duration_ms=1,
        tool="list_rebooking_options",
        args={"booking_code": booking.code},
        ok=True,
        result=f"{FLIGHTS_OFFERED} (Brasília time):\n1. VOO7001",
    )
    return {
        "booking": booking.model_dump(mode="json"),
        "messages": [
            HumanMessage("Cancelaram meu voo."),
            AIMessage(content="Estes são os voos."),
            HumanMessage("Mostre de novo"),
        ],
        "steps": dump(shown),
    }


def test_flights_shown_in_an_earlier_turn_skip_the_choice_notice_whatever_was_said():
    state = _flights_in_turn_one_state()
    again = ToolStep(
        turn=2,
        duration_ms=1,
        tool="list_rebooking_options",
        args={},
        ok=True,
        result=f"{FLIGHTS_OFFERED} (Brasília time):\n1. VOO7001",
    )
    state["steps"] = state["steps"] + dump(again)

    assert _choice_or_rebooking_notice(AIMessage(content="De novo."), state, 2) == REBOOKING_NOTICE


def test_flights_shown_only_in_this_turn_still_get_the_choice_notice():
    state = _flights_in_turn_one_state()
    state["steps"][0]["turn"] = 2

    notice = _choice_or_rebooking_notice(AIMessage(content="Estes são os voos."), state, 2)

    assert notice == CHOICE_NOTICE_CANCELLED


def test_the_notice_never_goes_before_the_text_or_the_reasoning_of_a_reply():
    """With reasoning on, the provider opens the reply with a block that is not text."""
    thought = {"type": "reasoning", "id": "rs_1", "summary": []}
    text = {"type": "text", "text": "Certo."}
    tool = {"type": "function_call", "name": "request_refund", "arguments": "{}", "call_id": "c1"}
    notice = {"type": "text", "text": "\n\nAviso."}

    def content(*blocks: dict) -> list:
        return _with_notice(AIMessage(content=list(blocks), id="r"), "Aviso.").content

    assert content(thought, text) == [thought, text, notice]
    assert content(thought, text, tool) == [thought, text, notice, tool]
    assert content(thought, tool) == [thought, {"type": "text", "text": "Aviso."}, tool]


def test_the_notice_belongs_to_the_turn_of_the_rebooking_only():
    script = [_offer("LAY002"), say("Qual voo?"), say("De nada!")]
    graph = build_graph(_deps(_model(LAY002=script)), InMemorySaver())
    run_graph(graph, _start("cancelled"), _config())

    result = run_graph(graph, {"messages": [HumanMessage("Obrigado")]}, _config())

    assert result["messages"][-1].text == "De nada!"


# -- the passage of an article the code wrote (task A1.4) ---------------------------------------
# The sentences the code adds cite articles the rule search may never have brought, so the step
# that wrote the sentence carries the passage of each article, fetched by number.


def _steps_in(state: dict) -> list:
    return STEPS.validate_python(state["steps"])


def _final_model_step(state: dict) -> ModelStep:
    return [step for step in _steps_in(state) if isinstance(step, ModelStep)][-1]


def _articles_of(passages) -> list[str | None]:
    return [passage.article for passage in passages or []]


class _NoByArticle(StaticRetriever):
    """A retriever whose lookup by number fails, as a database that went away would."""

    def by_article(self, article: str) -> RuleChunk | None:
        raise RuntimeError("database went away")


def test_the_approval_notice_puts_the_passage_of_its_article_on_the_policy_step():
    ledger = InMemoryRefundLedger()
    # Without the booking lookup: no earlier step carries art. 21, so the policy step does.
    script = _refund_script("LAY001", "DELAY")[1:]
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())

    state = run_graph(graph, _start("delay-5h"), _config())

    (policy,) = [step for step in _steps_in(state) if isinstance(step, PolicyStep)]
    assert policy.passages is not None
    assert _articles_of(policy.passages) == ["21"]
    assert policy.passages[0].heading == "Art. 21"
    assert policy.passages[0].text.startswith("Art. 21. O transportador deverá oferecer")


def test_the_policy_step_skips_a_passage_the_booking_lookup_already_carries():
    graph = build_graph(_deps(_model(LAY001=_refund_script("LAY001", "DELAY"))), InMemorySaver())

    state = run_graph(graph, _start("delay-5h"), _config())

    steps = _steps_in(state)
    (lookup,) = [s for s in steps if isinstance(s, ToolStep) and s.tool == "get_booking"]
    (policy,) = [s for s in steps if isinstance(s, PolicyStep)]
    assert _articles_of(lookup.passages) == ["21"]
    assert policy.passages is None


def test_a_withdrawal_notice_puts_art_11_on_the_policy_step():
    booking = make_booking(NOW, fare_cents=90_000, purchased_hours_ago=2, departs_in_days=15)
    graph = build_graph(
        _deps(_model(**{booking.code: _refund_script(booking.code, "WITHDRAWAL")})),
        InMemorySaver(),
    )
    start = {**_start("delay-5h"), "booking": booking.model_dump(mode="json")}

    state = run_graph(graph, start, _config())

    (policy,) = [step for step in _steps_in(state) if isinstance(step, PolicyStep)]
    assert _articles_of(policy.passages) == ["11"]


def test_a_refund_without_a_notice_leaves_the_policy_step_without_passages():
    deps = replace(
        _deps(_model(LAY002=_refund_script("LAY002", "CANCELLATION"))),
        approval_limit_cents=1_000_000,
    )
    graph = build_graph(deps, InMemorySaver())

    state = run_graph(graph, _start("cancelled"), _config())

    (policy,) = [step for step in _steps_in(state) if isinstance(step, PolicyStep)]
    assert policy.outcome == "auto"
    assert policy.passages is None


def test_the_choice_notice_puts_arts_21_and_28_on_the_model_step_of_the_reply():
    graph = build_graph(
        _deps(_model(LAY002=[_offer("LAY002"), say("Estes são os voos.")])), InMemorySaver()
    )

    state = run_graph(graph, _start("cancelled"), _config())

    final = _final_model_step(state)
    assert _articles_of(final.passages) == ["21", "28"]
    assert final.passages is not None
    assert final.passages[1].text.startswith("Art. 28. A reacomodação será gratuita")
    # Only the reply that carries the notice has them: the step that asked for the flights has none.
    asking = [step for step in _steps_in(state) if isinstance(step, ModelStep)][0]
    assert asking.passages is None


def test_the_rebooking_notice_puts_art_28_on_the_model_step():
    script = [_offer("LAY002"), _rebook("LAY002"), say("Pelo Art. 21, a escolha é sua.")]
    graph = build_graph(_deps(_model(LAY002=script)), InMemorySaver())

    state = run_graph(graph, _start("cancelled"), _config())

    assert _articles_of(_final_model_step(state).passages) == ["28"]


def test_an_answer_that_needs_no_notice_has_no_passages_on_its_model_step():
    text = "Art. 21: você escolhe o reembolso ou um voo sem custo (Art. 28)."
    graph = build_graph(_deps(_model(LAY002=[_offer("LAY002"), say(text)])), InMemorySaver())

    state = run_graph(graph, _start("cancelled"), _config())

    assert _final_model_step(state).passages is None


def test_an_article_an_earlier_search_already_brought_is_not_attached_again():
    script = [
        call("search_rules", query="atraso de voo superior a quatro horas reacomodação"),
        _offer("LAY002"),
        say("Estes são os voos."),
    ]
    graph = build_graph(_deps(_model(LAY002=script)), InMemorySaver())

    state = run_graph(graph, _start("cancelled"), _config())

    search = next(step for step in _steps_in(state) if isinstance(step, ToolStep))
    found = set(_articles_of(search.passages))
    assert {"21"} <= found
    final = _final_model_step(state)
    expected = [article for article in ("21", "28") if article not in found]
    assert _articles_of(final.passages) == expected
    assert "21" not in _articles_of(final.passages)


def test_an_article_found_in_an_earlier_turn_is_not_attached_again():
    script = [_offer("LAY002"), say("Qual voo?"), _rebook("LAY002"), say("Pronto.")]
    graph = build_graph(_deps(_model(LAY002=script)), InMemorySaver())
    run_graph(graph, _start("cancelled"), _config())

    state = run_graph(graph, {"messages": [HumanMessage("O primeiro")]}, _config())

    models = [step for step in _steps_in(state) if isinstance(step, ModelStep)]
    # Turn 1 wrote the choice notice (21 and 28); turn 2 writes art. 28 again, already attached.
    assert [_articles_of(step.passages) for step in models if step.turn == 1][-1] == ["21", "28"]
    assert [step.passages for step in models if step.turn == 2][-1] is None


def test_a_lookup_that_fails_still_ends_the_turn_with_the_notice_and_no_passages(caplog):
    deps = replace(
        _deps(_model(LAY002=[_offer("LAY002"), say("Estes são os voos.")])),
        retriever=_NoByArticle(SAMPLE_RULES),
    )
    graph = build_graph(deps, InMemorySaver())

    with caplog.at_level("ERROR", logger="layover.agent.nodes"):
        state = run_graph(graph, _start("cancelled"), _config())

    assert state["messages"][-1].text == f"Estes são os voos.\n\n{CHOICE_NOTICE_CANCELLED}"
    assert _final_model_step(state).passages is None
    assert any(record.exc_info for record in caplog.records)


def test_a_failing_lookup_does_not_break_the_approval_pause():
    deps = replace(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY"))),
        retriever=_NoByArticle(SAMPLE_RULES),
    )
    graph = build_graph(deps, InMemorySaver())

    state = run_graph(graph, _start("delay-5h"), _config())

    assert graph.get_state(_config()).next == ("human_approval",)
    (policy,) = [step for step in _steps_in(state) if isinstance(step, PolicyStep)]
    assert policy.passages is None
    assert "Art. 21" in graph.get_state(_config()).values["messages"][-1].text


def test_an_article_the_store_does_not_have_is_skipped():
    only_28 = [chunk for chunk in SAMPLE_RULES if chunk.article == "28"]
    deps = replace(
        _deps(_model(LAY002=[_offer("LAY002"), say("Estes são os voos.")])),
        retriever=StaticRetriever(only_28),
    )
    graph = build_graph(deps, InMemorySaver())

    state = run_graph(graph, _start("cancelled"), _config())

    assert _articles_of(_final_model_step(state).passages) == ["28"]


# -- the passage of Art. 29 on a paid refund ------------------------------------------------------


def test_an_executed_refund_puts_the_passage_of_art_29_on_the_refund_step():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)

    state = _decide_and_resume(graph, ledger, request, APPROVE)

    (refund,) = [step for step in _steps_in(state) if isinstance(step, RefundStep)]
    assert refund.outcome == "executed"
    assert _articles_of(refund.passages) == ["29"]
    assert refund.passages is not None
    assert refund.passages[0].text.startswith("Art. 29")


def test_an_automatic_refund_puts_art_29_on_the_refund_step():
    graph = build_graph(
        _deps(_model(LAY003=_refund_script("LAY003", "WITHDRAWAL"))), InMemorySaver()
    )

    state = run_graph(graph, _start("withdrawal-24h"), _config())

    (refund,) = [step for step in _steps_in(state) if isinstance(step, RefundStep)]
    assert _articles_of(refund.passages) == ["29"]


def test_art_29_is_not_attached_again_when_a_search_already_brought_it():
    script = [
        call("search_rules", query="prazo para receber o reembolso em até 7 dias"),
        *_refund_script("LAY003", "WITHDRAWAL"),
    ]
    graph = build_graph(_deps(_model(LAY003=script)), InMemorySaver())

    state = run_graph(graph, _start("withdrawal-24h"), _config())

    search = next(step for step in _steps_in(state) if isinstance(step, ToolStep))
    assert "29" in _articles_of(search.passages)
    (refund,) = [step for step in _steps_in(state) if isinstance(step, RefundStep)]
    assert refund.passages is None


def test_a_failed_refund_has_no_passages():
    ledger = InMemoryRefundLedger()
    graph = build_graph(
        _deps(_model(LAY001=_refund_script("LAY001", "DELAY")), ledger), InMemorySaver()
    )
    request = _pause_on_delay_5h(graph, ledger)

    state = _decide_and_resume(graph, ledger, request, {"approved": False, "note": "no"})

    assert not [step for step in _steps_in(state) if isinstance(step, RefundStep)]


def test_a_lookup_that_fails_does_not_break_the_payment(caplog):
    ledger = InMemoryRefundLedger()
    deps = replace(
        _deps(_model(LAY003=_refund_script("LAY003", "WITHDRAWAL")), ledger),
        retriever=_NoByArticle(SAMPLE_RULES),
    )
    graph = build_graph(deps, InMemorySaver())

    with caplog.at_level("ERROR", logger="layover.agent.nodes"):
        state = run_graph(graph, _start("withdrawal-24h"), _config())

    (refund,) = [step for step in _steps_in(state) if isinstance(step, RefundStep)]
    assert refund.outcome == "executed"
    assert refund.passages is None
    assert len(ledger.list(RefundStatus.EXECUTED)) == 1


def test_an_already_paid_answer_puts_the_passage_of_art_29_on_the_policy_step():
    ledger = PayThenCrashLedger()
    script = _refund_twice_script("LAY003", "WITHDRAWAL")
    graph = build_graph(_deps(_model(LAY003=script), ledger), InMemorySaver())
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, _start("withdrawal-24h"), _config())

    state = run_graph(graph, {"messages": [HumanMessage(content="E o meu reembolso?")]}, _config())

    already = [
        step
        for step in _steps_in(state)
        if isinstance(step, PolicyStep) and step.outcome == "already_paid"
    ]
    assert [_articles_of(step.passages) for step in already] == [["29"]]


# -- the article of the right in the answer of a paid refund (task R1) -----------------------------
# The refund text the model reads carries the deadline and Art. 29, so the model sometimes cites
# only that and leaves out the article that grants the refund. The code writes the sentence when no
# agent message of the turn cites it.

RIGHT_NOTICE_ART_11 = "O reembolso é um direito seu pelo Art. 11 da Resolução 400."


def _refund_then_say(booking_code: str, basis: str, text: str) -> list:
    """request_refund straight away, then a fixed final answer."""
    request = call(
        "request_refund",
        booking_code=booking_code,
        basis=basis,
        justification="O passageiro pede o reembolso.",
    )
    return [request, say(text)]


def test_the_right_notice_names_the_article_in_portuguese():
    assert right_notice("Art. 11") == RIGHT_NOTICE_ART_11
    assert (
        right_notice("Art. 21, I")
        == "O reembolso é um direito seu pelo Art. 21, I da Resolução 400."
    )


def test_an_automatic_refund_answer_without_the_article_of_the_right_gets_the_sentence():
    text = "Seu reembolso foi enviado e o dinheiro chega em até 7 dias (Art. 29)."
    script = _refund_then_say("LAY003", "WITHDRAWAL", text)
    graph = build_graph(_deps(_model(LAY003=script)), InMemorySaver())

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    assert result["messages"][-1].text == f"{text}\n\n{RIGHT_NOTICE_ART_11}"


def test_an_automatic_refund_answer_that_cites_the_article_of_the_right_gets_nothing():
    text = "Pelo Art. 11, você desistiu a tempo. O reembolso foi enviado (Art. 29)."
    script = _refund_then_say("LAY003", "WITHDRAWAL", text)
    graph = build_graph(_deps(_model(LAY003=script)), InMemorySaver())

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    assert result["messages"][-1].text == text


def test_a_refund_approved_by_a_person_gets_no_sentence_because_the_pause_cited_the_article():
    text = "Seu reembolso foi aprovado e enviado (Art. 29)."
    ledger = InMemoryRefundLedger()
    script = _refund_then_say("LAY001", "DELAY", text)
    graph = build_graph(_deps(_model(LAY001=script), ledger), InMemorySaver())
    request = _pause_on_delay_5h(graph, ledger)

    result = _decide_and_resume(graph, ledger, request, APPROVE)

    assert "21" in extract_articles(result["messages"][-3].text)  # the notice of the pause
    assert result["messages"][-1].text == text


def test_a_turn_without_a_refund_gets_no_right_sentence():
    script = [call("get_booking", booking_code="LAY003"), say("Sua reserva está confirmada.")]
    graph = build_graph(_deps(_model(LAY003=script)), InMemorySaver())

    result = run_graph(graph, _start("withdrawal-24h"), _config())

    assert result["messages"][-1].text == "Sua reserva está confirmada."


def test_a_refund_paid_in_an_earlier_turn_adds_no_right_sentence_to_a_later_turn():
    script = [
        *_refund_then_say("LAY003", "WITHDRAWAL", "Reembolso enviado (Art. 11, Art. 29)."),
        say("De nada!"),
    ]
    graph = build_graph(_deps(_model(LAY003=script)), InMemorySaver())
    run_graph(graph, _start("withdrawal-24h"), _config())

    result = run_graph(graph, {"messages": [HumanMessage("Obrigado")]}, _config())

    assert result["messages"][-1].text == "De nada!"


def test_the_right_sentence_puts_the_passage_of_its_article_on_the_model_step():
    text = "Seu reembolso foi enviado e o dinheiro chega em até 7 dias (Art. 29)."
    script = _refund_then_say("LAY003", "WITHDRAWAL", text)
    graph = build_graph(_deps(_model(LAY003=script)), InMemorySaver())

    state = run_graph(graph, _start("withdrawal-24h"), _config())

    final = _final_model_step(state)
    assert _articles_of(final.passages) == ["11"]
    assert final.passages is not None
    assert final.passages[0].text.startswith("Art. 11")
