"""A message that only announces the refund is no answer: the model gets one more call to act."""

from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.nodes import (
    ACT_OR_ASK_ORDER,
    QUOTA_EXHAUSTED_TEXT,
    RUN_DEADLINE,
    announces_refund,
    asks_for_refund,
)
from layover.agent.scripted import call, say
from layover.agent.steps import STEPS, ModelStep
from layover.domain.refunds import InMemoryRefundLedger, RefundStatus
from layover.domain.scenarios import alternative_flights, build_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
PROMISE = "Como você pediu o reembolso, vou solicitar agora."


def _refund(code: str = "LAY001", basis: str = "DELAY") -> AIMessage:
    return call("request_refund", booking_code=code, basis=basis, justification="Ele pediu.")


class Harness:
    """A graph whose model answers `replies` in order and remembers what each call read."""

    def __init__(self, replies: list[AIMessage | Exception], scenario: str = "delay-5h") -> None:
        self.replies = list(replies)
        self.read: list[list] = []
        self.exhausted = 0
        self.now = NOW
        self.ledger = InMemoryRefundLedger()
        self.scenario = scenario
        self.on_call = lambda: None
        harness = self

        class Fake(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "fake"

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                harness.read.append(list(messages))
                harness.on_call()
                reply = harness.replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                reply = reply.model_copy(deep=True)
                for tool_call in reply.tool_calls:
                    tool_call["id"] = f"call_{len(harness.read)}"
                reply.usage_metadata = {
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "total_tokens": 110,
                }
                return ChatResult(generations=[ChatGeneration(message=reply)])

        def on_exhausted() -> None:
            harness.exhausted += 1

        deps = Deps(
            model=Fake(),
            retriever=StaticRetriever(SAMPLE_RULES),
            ledger=self.ledger,
            clock=lambda: harness.now,
            approval_limit_cents=50_000,
            flights=alternative_flights,
            on_quota_exhausted=on_exhausted,
        )
        self.graph = build_graph(deps, InMemorySaver())
        self.config: dict = {"configurable": {"thread_id": "t"}}

    def run(self, text: str = "Meu voo atrasou 5 horas, quero meu dinheiro de volta.") -> dict:
        start: dict = {"messages": [HumanMessage(content=text)]}
        if not self.read:
            start["booking"] = build_booking(self.scenario, NOW).model_dump(mode="json")
        return run_graph(self.graph, start, self.config)

    def decide(self, approved: bool) -> dict:
        (request,) = self.ledger.list(RefundStatus.PENDING)
        self.ledger.decide(request.id, approved, "", NOW)
        return run_graph(
            self.graph, Command(resume={"approved": approved, "note": None}), self.config
        )


def _texts(state: dict) -> str:
    return "\n".join(m.text for m in state["messages"] if isinstance(m, AIMessage))


def _model_steps(state: dict) -> list[ModelStep]:
    return [s for s in STEPS.validate_python(state["steps"]) if isinstance(s, ModelStep)]


@pytest.mark.parametrize(
    "text",
    [
        # The four real ones: production (2026-12-23) and the stored eval runs.
        PROMISE,
        "O direito está no Art. 26. Como você pediu o reembolso, vou encaminhar a solicitação.",
        "Você pediu para cancelar e receber de volta. Vou solicitar o reembolso.",
        "Como você pediu para cancelar, vou solicitar o reembolso agora.",
        # Seen repeating case 1 with the real model: the pronoun joined to the verb.
        "Como você pediu o reembolso, vou solicitá-lo agora.",
        "Como você pediu o reembolso, vou solicitá-lo agora; um atendente da nossa equipe pode "
        "precisar aprovar.",
        "Certo.\nVou fazer o pedido de reembolso.",
    ],
)
def test_an_announced_refund_is_recognised(text):
    assert announces_refund(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Vou solicitar o reembolso integral da sua passagem?",
        "Vou solicitar o reembolso. Posso seguir?",
        "Se você confirmar, vou solicitar o reembolso.",
        "Quando você confirmar, vou pedir o reembolso.",
        "Esse critério ainda não foi atingido, então não vou solicitar o reembolso agora.",
        "Vou trocar seu voo pelo VOO7001.",
        "Posso pedir o reembolso ou trocar seu voo. Qual você prefere?",
        "Enviei seu pedido de reembolso de R$ 1.240,00.",
        "O reembolso de R$ 450,00 foi aprovado e enviado para pagamento.",
    ],
)
def test_a_question_a_condition_or_another_subject_is_not_an_announcement(text):
    assert not announces_refund(text)


@pytest.mark.parametrize(
    "text",
    [
        "Meu voo atrasou 5 horas, quero meu dinheiro de volta.",
        "Cancelaram meu voo. Não quero outro, quero o reembolso.",
        "Comprei ontem e desisti da viagem. Quero cancelar e receber de volta.",
        "Comprei a passagem ontem e me arrependi, quero cancelar.",
        "Pensando melhor, prefiro o reembolso.",
        "Gostaria de cancelar a passagem.",
    ],
)
def test_a_request_of_the_passenger_is_recognised(text):
    assert asks_for_refund(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Sim",
        "Comprei minha passagem ontem. Quais são os meus direitos?",
        "Comprei a passagem ontem e estou pensando em desistir. Eu teria direito a reembolso?",
        "Quero saber se tenho direito a reembolso.",
        "Se eu tiver direito a reembolso, em quanto tempo o dinheiro cai?",
        "Se atrasar mais, quero o reembolso.",
        "Não quero cancelar, só mudar a data.",
        "Quero viajar sem cancelar nada.",
        "Quero cancelar?",
        "Cancelaram meu voo.",
        "Cancelaram meu voo. Me coloca no próximo, por favor.",
        "Ainda não caiu, pode pagar de novo?",
    ],
)
def test_a_question_or_a_doubt_of_the_passenger_is_not_a_request(text):
    assert not asks_for_refund(text)


def test_a_passenger_who_only_asked_is_never_refunded_by_the_extra_call():
    # With the real model the extra call paid 10 of 10 of these, whatever the order said.
    harness = Harness([say(PROMISE), _refund("LAY003", "WITHDRAWAL")], scenario="withdrawal-24h")

    state = harness.run("Comprei minha passagem ontem. Quais são os meus direitos?")

    assert len(harness.read) == 1
    assert harness.ledger.list() == []
    assert _texts(state) == PROMISE


def test_a_promise_gets_a_second_call_that_opens_the_request():
    harness = Harness([call("get_booking", booking_code="LAY001"), say(PROMISE), _refund()])

    state = harness.run()

    assert len(harness.ledger.list(RefundStatus.PENDING)) == 1
    assert "__interrupt__" in state
    # The passenger never reads the promise: only the notice of the pause.
    assert PROMISE not in _texts(state)
    assert "Enviei seu pedido de reembolso" in _texts(state)
    # The second call read the promise and the order to act, and the order is not kept.
    assert harness.read[2][-2].text == PROMISE
    assert isinstance(harness.read[2][-1], SystemMessage)
    assert harness.read[2][-1].text == ACT_OR_ASK_ORDER
    assert not any(isinstance(m, SystemMessage) for m in state["messages"])


def test_the_dropped_promise_is_still_paid_for_and_recorded():
    harness = Harness([call("get_booking", booking_code="LAY001"), say(PROMISE), _refund()])

    state = harness.run()

    assert state["usage"]["input_tokens"] == 300
    assert state["usage"]["output_tokens"] == 30
    assert [s.tool_calls for s in _model_steps(state)] == [["get_booking"], [], ["request_refund"]]


def test_a_second_call_that_asks_instead_is_the_answer():
    question = "Você quer que eu peça o reembolso?"
    harness = Harness([say(PROMISE), say(question)])

    state = harness.run()

    assert _texts(state) == question
    assert harness.ledger.list() == []


def test_a_model_that_promises_again_ends_the_turn_as_before():
    harness = Harness([say(PROMISE), say(PROMISE)])

    state = harness.run()

    assert len(harness.read) == 2
    assert _texts(state) == PROMISE


def test_a_turn_gets_one_extra_call_at_most():
    harness = Harness([say(PROMISE), call("get_booking", booking_code="LAY001"), say(PROMISE)])

    state = harness.run()

    assert len(harness.read) == 3
    assert state["messages"][-1].text == PROMISE


def test_the_next_message_may_get_an_extra_call_again():
    harness = Harness([say(PROMISE), say("Você confirma?"), say(PROMISE), _refund()])
    harness.run()

    harness.run("Sim, quero o reembolso.")

    assert len(harness.ledger.list(RefundStatus.PENDING)) == 1


def test_a_promise_after_the_refund_was_checked_in_the_turn_gets_no_extra_call():
    harness = Harness([_refund("LAY004"), say(PROMISE)], scenario="delay-40min")

    state = harness.run()

    assert len(harness.read) == 2
    assert state["messages"][-1].text == PROMISE


def test_a_promise_after_a_human_refused_gets_no_extra_call():
    harness = Harness([_refund(), say(PROMISE)])
    harness.run()
    harness.decide(approved=False)

    state = harness.run("Por favor, peça de novo.")

    assert len(harness.read) == 2
    assert state["messages"][-1].text == PROMISE


def test_a_promise_past_the_deadline_gets_no_extra_call():
    harness = Harness([say(PROMISE)])
    harness.config["configurable"][RUN_DEADLINE] = NOW + timedelta(seconds=30)

    def pass_time() -> None:
        harness.now = NOW + timedelta(seconds=31)

    harness.on_call = pass_time

    state = harness.run()

    assert len(harness.read) == 1
    assert _texts(state) == PROMISE


def test_credit_that_ends_in_the_extra_call_ends_the_turn_with_its_own_text(quota_error):
    harness = Harness([say(PROMISE), quota_error])

    state = harness.run()

    assert _texts(state) == QUOTA_EXHAUSTED_TEXT
    assert harness.exhausted == 1
    assert [s.limited for s in _model_steps(state)] == [False, True]
    assert state["usage"]["input_tokens"] == 100
