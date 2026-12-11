from datetime import UTC, datetime

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.models import build_chat_model, build_judge_model, cost_usd
from layover.agent.nodes import MAX_MODEL_CALLS_PER_TURN
from layover.config import Settings
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights, build_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


def _settings(**overrides) -> Settings:
    values = {"openai_api_key": "sk-test-not-a-real-key", "_env_file": None, **overrides}
    return Settings(**values)


def test_cost_multiplies_tokens_by_the_price_per_million():
    settings = _settings()

    assert cost_usd(1_000_000, 0, settings) == pytest.approx(0.10)
    assert cost_usd(0, 1_000_000, settings) == pytest.approx(0.50)
    assert cost_usd(2_000_000, 4_000_000, settings) == pytest.approx(2.20)
    assert cost_usd(0, 0, settings) == 0.0


def test_cost_follows_the_prices_in_the_settings():
    settings = _settings(price_input_usd_per_mtok=1.0, price_output_usd_per_mtok=3.0)

    assert cost_usd(500_000, 500_000, settings) == pytest.approx(2.0)


def test_the_openai_model_is_built_from_the_settings():
    settings = _settings()

    model = build_chat_model(settings)

    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "gpt-6-luna"
    assert model.use_responses_api is True
    assert model.reasoning_effort == "none"
    assert model.temperature == 0
    assert model.max_tokens == settings.chat_max_output_tokens
    assert model.request_timeout == settings.openai_timeout_seconds
    assert model.max_retries == settings.openai_max_retries
    assert model.openai_api_key is not None
    assert model.openai_api_key.get_secret_value() == "sk-test-not-a-real-key"


def test_temperature_is_left_out_when_the_model_reasons():
    # The model refuses `temperature` unless reasoning is off.
    model = build_chat_model(_settings(chat_reasoning_effort="low"))

    assert isinstance(model, ChatOpenAI)
    assert model.reasoning_effort == "low"
    assert model.temperature is None


def test_the_judge_model_reasons_at_its_own_effort_and_the_agents_stays_as_it_is():
    settings = _settings(chat_reasoning_effort="none", judge_reasoning_effort="medium")

    judge = build_judge_model(settings)
    agent = build_chat_model(settings)

    assert isinstance(judge, ChatOpenAI)
    assert isinstance(agent, ChatOpenAI)
    assert judge.reasoning_effort == "medium"
    assert judge.temperature is None
    assert agent.reasoning_effort == "none"
    assert agent.temperature == 0


def test_the_judge_reasons_a_little_by_default_and_shares_the_agents_model_and_limits():
    settings = _settings()

    judge = build_judge_model(settings)

    assert isinstance(judge, ChatOpenAI)
    assert settings.judge_reasoning_effort == "low"
    assert judge.reasoning_effort == "low"
    assert judge.model_name == "gpt-6-luna"
    assert judge.use_responses_api is True
    assert judge.max_tokens == settings.chat_max_output_tokens
    assert judge.request_timeout == settings.openai_timeout_seconds
    assert judge.max_retries == settings.openai_max_retries


def test_the_judge_with_no_key_or_another_provider_is_the_same_error():
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_judge_model(_settings(openai_api_key=None))
    with pytest.raises(ValueError, match="openai"):
        build_judge_model(_settings(chat_model="anthropic:claude"))


@pytest.mark.parametrize("name", ["anthropic:claude", "gpt-6-luna", ":gpt-6-luna", "openai:"])
def test_a_provider_that_is_not_supported_is_an_error_that_names_the_ones_that_are(name):
    with pytest.raises(ValueError, match="openai"):
        build_chat_model(_settings(chat_model=name))


def test_the_openai_model_needs_the_key():
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_chat_model(_settings(openai_api_key=None))


# --- the `agent` node with a model that talks back -----------------------------------------------


class _Replies:
    """Stands in for the model: answers with the given messages in order."""

    def __init__(self, replies: list[AIMessage]) -> None:
        self.replies = list(replies)
        self.seen: list[list] = []
        self.bind_kwargs: dict = {}


def _graph(replies: _Replies):
    class Fake(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "fake"

        def bind_tools(self, tools, **kwargs):
            replies.bind_kwargs = kwargs
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            replies.seen.append(list(messages))
            reply = replies.replies.pop(0)
            return ChatResult(generations=[ChatGeneration(message=reply)])

    deps = Deps(
        model=Fake(),
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=InMemoryRefundLedger(),
        clock=lambda: NOW,
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )
    return build_graph(deps, InMemorySaver())


def _start() -> dict:
    return {
        "messages": [HumanMessage(content="Oi")],
        "booking": build_booking("delay-5h", NOW).model_dump(mode="json"),
    }


def _with_usage(message: AIMessage, input_tokens: int, output_tokens: int) -> AIMessage:
    message.usage_metadata = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "output_token_details": {"reasoning": output_tokens // 2},
    }
    return message


def test_the_model_is_bound_to_one_tool_call_at_a_time():
    replies = _Replies([AIMessage(content="Olá!")])

    run_graph(_graph(replies), _start(), {"configurable": {"thread_id": "t"}})

    assert replies.bind_kwargs == {"parallel_tool_calls": False}


def test_usage_sums_the_real_counters_and_does_not_count_reasoning_twice():
    replies = _Replies(
        [
            _with_usage(
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "get_booking", "args": {"booking_code": "LAY001"}, "id": "c1"}
                    ],
                ),
                100,
                40,
            ),
            _with_usage(AIMessage(content="Pronto."), 160, 30),
        ]
    )

    result = run_graph(_graph(replies), _start(), {"configurable": {"thread_id": "t"}})

    # `output_tokens` already includes the reasoning tokens: only it is summed.
    assert result["usage"]["input_tokens"] == 260
    assert result["usage"]["output_tokens"] == 70
    assert result["usage"]["model_ms"] >= 0


def _broken_call(call_id: str | None = "bad1") -> AIMessage:
    return AIMessage(
        content="",
        invalid_tool_calls=[
            {
                "name": "get_booking",
                "args": '{"booking_code": "LAY0',
                "id": call_id,
                "error": "bad json",
                "type": "invalid_tool_call",
            }
        ],
    )


def test_a_tool_call_with_broken_json_gets_an_error_back_and_the_model_tries_again():
    replies = _Replies([_broken_call(), AIMessage(content="Desculpe, vou tentar de novo.")])

    result = run_graph(_graph(replies), _start(), {"configurable": {"thread_id": "t"}})

    kinds = [type(m).__name__ for m in result["messages"]]
    assert kinds == ["HumanMessage", "AIMessage", "ToolMessage", "AIMessage"]
    error = result["messages"][2]
    assert isinstance(error, ToolMessage)
    assert error.tool_call_id == "bad1"
    assert "get_booking" in error.text
    assert "not valid JSON" in error.text
    assert result["messages"][-1].text == "Desculpe, vou tentar de novo."
    # The second call saw the error.
    assert isinstance(replies.seen[1][-1], ToolMessage)


def test_a_valid_call_next_to_a_broken_one_is_not_run_and_both_get_an_answer():
    mixed = AIMessage(
        content="",
        tool_calls=[{"name": "request_refund", "args": {}, "id": "ok1"}],
        invalid_tool_calls=_broken_call().invalid_tool_calls,
    )
    replies = _Replies([mixed, AIMessage(content="Certo.")])

    result = run_graph(_graph(replies), _start(), {"configurable": {"thread_id": "t"}})

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert {m.tool_call_id for m in tool_messages} == {"ok1", "bad1"}
    assert result.get("pending_refund") is None


def test_a_broken_call_without_an_id_still_gets_a_tool_message():
    replies = _Replies([_broken_call(None), AIMessage(content="Certo.")])

    result = run_graph(_graph(replies), _start(), {"configurable": {"thread_id": "t"}})

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert tool_messages[0].tool_call_id


def test_a_model_that_always_breaks_its_calls_is_stopped_by_the_turn_limit():
    replies = _Replies([_broken_call(f"bad{i}") for i in range(MAX_MODEL_CALLS_PER_TURN + 2)])

    result = run_graph(_graph(replies), _start(), {"configurable": {"thread_id": "t"}})

    assert len(replies.seen) == MAX_MODEL_CALLS_PER_TURN
    assert isinstance(result["messages"][-1], AIMessage)
    assert not result["messages"][-1].invalid_tool_calls
