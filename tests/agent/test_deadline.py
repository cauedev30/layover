"""The deadline of one run: past it, no new model call and no rule search."""

from datetime import UTC, datetime, timedelta

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.nodes import DEADLINE_TOOL_TEXT, TURN_LIMIT_TEXT
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights, build_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _search_call() -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": "search_rules", "args": {"query": "atraso"}, "id": "s1"}],
    )


class Harness:
    """A graph whose model answers from a list and takes `model_takes` seconds per call."""

    def __init__(self, replies: list[AIMessage], model_takes: float = 0.0) -> None:
        self.clock = FakeClock()
        self.replies = list(replies)
        self.model_calls = 0
        self.searches = 0
        harness = self

        class Fake(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "fake"

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                harness.model_calls += 1
                harness.clock.now += timedelta(seconds=model_takes)
                return ChatResult(generations=[ChatGeneration(message=harness.replies.pop(0))])

        class Retriever(StaticRetriever):
            def search(self, query, *args, **kwargs):
                harness.searches += 1
                return super().search(query, *args, **kwargs)

        deps = Deps(
            model=Fake(),
            retriever=Retriever(SAMPLE_RULES),
            ledger=InMemoryRefundLedger(),
            clock=self.clock,
            approval_limit_cents=50_000,
            flights=alternative_flights,
        )
        self.graph = build_graph(deps, InMemorySaver())

    def run(self, deadline: datetime | None) -> dict:
        configurable: dict = {"thread_id": "t"}
        if deadline is not None:
            configurable["run_deadline"] = deadline
        start = {
            "messages": [HumanMessage(content="Oi")],
            "booking": build_booking("delay-5h", NOW).model_dump(mode="json"),
        }
        return run_graph(self.graph, start, {"configurable": configurable})


def test_past_the_deadline_the_agent_makes_no_model_call_and_apologises():
    harness = Harness([AIMessage(content="never said")])

    result = harness.run(deadline=NOW - timedelta(seconds=1))

    assert harness.model_calls == 0
    assert result["messages"][-1].content == TURN_LIMIT_TEXT


def test_a_deadline_that_has_not_passed_changes_nothing():
    harness = Harness([_search_call(), AIMessage(content="Art. 21")])

    result = harness.run(deadline=NOW + timedelta(seconds=50))

    assert harness.model_calls == 2
    assert harness.searches == 1
    assert result["messages"][-1].content == "Art. 21"


def test_without_a_deadline_a_run_goes_on_however_late_the_clock_says_it_is():
    harness = Harness([_search_call(), AIMessage(content="Art. 21")], model_takes=3_600)

    result = harness.run(deadline=None)

    assert harness.model_calls == 2
    assert harness.searches == 1
    assert result["messages"][-1].content == "Art. 21"


def test_a_deadline_that_passes_during_the_model_call_stops_the_search_and_the_next_call():
    # The first call takes 60 s, so the deadline (50 s) is gone when its search_rules call arrives.
    harness = Harness([_search_call(), AIMessage(content="never said")], model_takes=60)

    result = harness.run(deadline=NOW + timedelta(seconds=50))

    assert harness.model_calls == 1
    assert harness.searches == 0
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert [m.content for m in tool_messages] == [DEADLINE_TOOL_TEXT]
    assert tool_messages[0].tool_call_id == "s1"
    assert result["messages"][-1].content == TURN_LIMIT_TEXT


def test_a_search_past_the_deadline_is_recorded_as_a_refused_tool_step():
    harness = Harness([_search_call(), AIMessage(content="never said")], model_takes=60)

    result = harness.run(deadline=NOW + timedelta(seconds=50))

    tool_steps = [step for step in result["steps"] if step["kind"] == "tool"]
    assert len(tool_steps) == 1
    assert (tool_steps[0]["tool"], tool_steps[0]["ok"]) == ("search_rules", False)
    assert tool_steps[0]["result"] == DEADLINE_TOOL_TEXT
    assert tool_steps[0]["passages"] is None
    assert tool_steps[0]["args"] == {"query": "atraso"}
