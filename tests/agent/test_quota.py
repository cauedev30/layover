"""OpenAI's 429 `insufficient_quota` ends the turn with an answer; an ordinary 429 does not."""

from datetime import UTC, datetime

import openai
import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.models import is_quota_exhausted
from layover.agent.nodes import QUOTA_EXHAUSTED_TEXT
from layover.agent.steps import STEPS, ModelStep
from layover.domain.refunds import InMemoryRefundLedger, RefundStatus
from layover.domain.scenarios import alternative_flights, build_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)

REFUND = AIMessage(
    content="",
    tool_calls=[
        {
            "name": "request_refund",
            "args": {"booking_code": "LAY003", "basis": "WITHDRAWAL", "justification": "Desistiu."},
            "id": "r1",
        }
    ],
)


class Harness:
    """A graph whose model answers `replies` in order; an exception in the list is raised."""

    def __init__(self, replies: list[AIMessage | Exception], scenario: str = "delay-5h") -> None:
        self.replies = list(replies)
        self.model_calls = 0
        self.exhausted = 0
        self.ledger = InMemoryRefundLedger()
        self.scenario = scenario
        harness = self

        class Fake(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "fake"

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                harness.model_calls += 1
                reply = harness.replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return ChatResult(generations=[ChatGeneration(message=reply)])

        def on_exhausted() -> None:
            harness.exhausted += 1

        deps = Deps(
            model=Fake(),
            retriever=StaticRetriever(SAMPLE_RULES),
            ledger=self.ledger,
            clock=lambda: NOW,
            approval_limit_cents=50_000,
            flights=alternative_flights,
            on_quota_exhausted=on_exhausted,
        )
        self.graph = build_graph(deps, InMemorySaver())
        self.config = {"configurable": {"thread_id": "t"}}

    def run(self) -> dict:
        start = {
            "messages": [HumanMessage(content="Oi")],
            "booking": build_booking(self.scenario, NOW).model_dump(mode="json"),
        }
        return run_graph(self.graph, start, self.config)


def test_the_error_that_arrives_is_the_sdks_rate_limit_error_with_the_code(quota_error):
    assert isinstance(quota_error, openai.RateLimitError)
    assert quota_error.status_code == 429
    assert quota_error.code == "insufficient_quota"
    assert is_quota_exhausted(quota_error)


@pytest.mark.parametrize(
    "code",
    [
        "insufficient_quota",
        "credit_balance_exhausted",
        "project_spend_limit_exceeded",
        "api_key_spend_limit_exceeded",
        "organization_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
    ],
)
def test_every_code_of_a_spent_budget_is_enough_on_its_own(code: str, openai_error):
    """OpenAI documents the `code` of each limit but not its `type`, so the code must suffice."""
    error = openai_error(429, {"message": "limit", "type": "billing", "param": None, "code": code})

    assert error.type != "insufficient_quota"
    assert is_quota_exhausted(error)


def test_the_broad_type_is_enough_when_the_code_is_one_we_do_not_know(openai_error):
    assert is_quota_exhausted(
        openai_error(
            429, {"message": "limit", "type": "insufficient_quota", "param": None, "code": "new"}
        )
    )


def test_an_ordinary_rate_limit_is_not_an_exhausted_credit(rate_limit_error):
    assert isinstance(rate_limit_error, openai.RateLimitError)
    assert rate_limit_error.status_code == 429
    assert not is_quota_exhausted(rate_limit_error)


def test_other_errors_are_not_an_exhausted_credit():
    assert not is_quota_exhausted(ValueError("insufficient_quota"))
    assert not is_quota_exhausted(RuntimeError())


def test_an_exhausted_credit_ends_the_turn_with_one_final_answer(quota_error):
    harness = Harness([quota_error])

    result = harness.run()

    assert result["messages"][-1].content == QUOTA_EXHAUSTED_TEXT
    assert harness.exhausted == 1
    assert harness.model_calls == 1
    assert not harness.graph.get_state(harness.config).next  # finished: nothing is left to run


def test_the_answer_says_what_the_visitor_needs_to_know():
    text = QUOTA_EXHAUSTED_TEXT.lower()

    assert "limite" in text and "ia" in text  # the demo's AI usage limit is over
    assert "roteiro" in text  # a new conversation follows a script
    # A refund may have been paid in this very turn, so the text must not say the request failed.
    assert "concluído" in text
    for failure in ("falhou", "erro", "não foi possível", "não consegui"):
        assert failure not in text


def test_the_ended_turn_is_a_limited_model_step_with_no_tokens(quota_error):
    harness = Harness([quota_error])

    result = harness.run()

    steps = STEPS.validate_python(result["steps"])
    assert len(steps) == 1
    step = steps[0]
    assert isinstance(step, ModelStep)
    assert step.limited and step.tool_calls == []
    assert (step.input_tokens, step.output_tokens) == (0, 0)


def test_a_later_look_at_the_conversation_does_not_call_the_model_again(quota_error):
    harness = Harness([quota_error])
    harness.run()
    calls = harness.model_calls

    state = harness.graph.get_state(harness.config)

    assert harness.model_calls == calls
    assert not state.next and not state.interrupts
    assert state.values["messages"][-1].content == QUOTA_EXHAUSTED_TEXT


def test_a_refund_paid_in_the_turn_stays_paid_when_the_credit_ends_after_it(quota_error):
    # The agent asks for the refund, the system pays it, and the call that would say so is the one
    # that finds the credit gone: the passenger must not be told it failed.
    harness = Harness([REFUND, quota_error], scenario="withdrawal-24h")

    result = harness.run()

    assert [r.status for r in harness.ledger.list()] == [RefundStatus.EXECUTED]
    assert result["booking"]["status"] == "REFUNDED"
    assert result["messages"][-1].content == QUOTA_EXHAUSTED_TEXT


def test_an_ordinary_rate_limit_still_leaves_the_graph_as_before(rate_limit_error):
    harness = Harness([rate_limit_error])

    with pytest.raises(openai.RateLimitError):
        harness.run()

    assert harness.exhausted == 0
