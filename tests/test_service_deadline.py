"""The service gives each run of the graph a deadline, and refuses settings that cannot keep it."""

from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph
from layover.agent.nodes import TURN_LIMIT_TEXT
from layover.config import Mode, Settings
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.service import RUN_LEASE, ConversationService, build_service, check_time_budget
from layover.storage.conversations import Conversation

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


class MemoryConversations:
    def __init__(self) -> None:
        self.rows: dict[str, Conversation] = {}

    def create(self, conversation: Conversation) -> None:
        self.rows[conversation.id] = conversation

    def get(self, conversation_id: str) -> Conversation | None:
        return self.rows.get(conversation_id)

    def acquire_run(self, conversation_id: str, owner: str, ttl: timedelta) -> bool:
        return True

    def release_run(self, conversation_id: str, owner: str) -> None:
        pass


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _call(name: str, args: dict, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


REFUND = _call(
    "request_refund",
    {"booking_code": "LAY001", "basis": "DELAY", "justification": "Atraso de 5 horas."},
    "r1",
)
SEARCH = _call("search_rules", {"query": "atraso"}, "s1")


def _service(script: list[tuple[AIMessage, float]], **settings) -> tuple[ConversationService, list]:
    """A service whose model answers `script` in order; each answer takes the given seconds."""
    clock = Clock()
    calls: list[int] = []
    queue = list(script)

    class Fake(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "fake"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            reply, seconds = queue.pop(0)
            calls.append(1)
            clock.now += timedelta(seconds=seconds)
            return ChatResult(generations=[ChatGeneration(message=reply)])

    ledger = InMemoryRefundLedger()
    deps = Deps(
        model=Fake(),
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=ledger,
        clock=clock,
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )
    service = ConversationService(
        graphs={Mode.SCRIPTED: build_graph(deps, InMemorySaver())},
        conversations=MemoryConversations(),  # type: ignore[arg-type]
        ledger=ledger,
        clock=clock,
        settings=Settings(_env_file=None, **settings),
    )
    return service, calls


def test_a_new_message_gets_a_deadline_from_the_settings():
    # The first model call takes 60 s, more than the 50 s deadline: the search it asks for is
    # skipped and the turn ends with the apology, without a second model call.
    service, calls = _service([(SEARCH, 60), (AIMessage(content="never said"), 0)])
    conversation_id = service.start("delay-5h", None).id

    view = service.send(conversation_id, "Oi")

    assert len(calls) == 1
    assert view.messages[-1].text == TURN_LIMIT_TEXT


def test_a_longer_deadline_in_the_settings_lets_the_same_run_finish():
    service, calls = _service(
        [(SEARCH, 60), (AIMessage(content="Conforme o Art. 21."), 0)], run_deadline_seconds=100
    )
    conversation_id = service.start("delay-5h", None).id

    view = service.send(conversation_id, "Oi")

    assert len(calls) == 2
    assert view.messages[-1].text == "Conforme o Art. 21."


def test_the_run_that_resumes_after_a_decision_gets_its_own_new_deadline():
    # The pause lasts ten minutes, far past the first run's deadline: a stale deadline would end
    # the resumed run before its first model call. A fresh one lets that call happen (it takes
    # 60 s, over the 50 s deadline), and then cuts the run before the third.
    service, calls = _service([(REFUND, 0), (SEARCH, 60), (AIMessage(content="never said"), 0)])
    conversation_id = service.start("delay-5h", None).id
    paused = service.send(conversation_id, "Quero o reembolso")
    assert paused.pending_refund is not None
    service._clock.now += timedelta(minutes=10)  # type: ignore[attr-defined]

    service.decide(paused.pending_refund.request_id, True, None)

    view = service.get(conversation_id)
    assert len(calls) == 2  # request_refund, then the search call
    assert view.messages[-1].text == TURN_LIMIT_TEXT


# --- the startup check --------------------------------------------------------------------------


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql://nobody:nothing@127.0.0.1:1/none",
        **overrides,
    )


def test_the_defaults_leave_room_in_the_lease_for_one_more_call():
    settings = _settings()

    worst = settings.run_deadline_seconds + settings.openai_timeout_seconds * (
        settings.openai_max_retries + 1
    )
    assert worst < RUN_LEASE.total_seconds()


def test_a_deadline_that_could_outlive_the_lease_stops_the_start_before_any_database_is_opened():
    # 100 s of deadline + 15 s x (1 + 1) of one call = 130 s, over the 120 s lease.
    settings = _settings(run_deadline_seconds=100)

    with pytest.raises(ValueError, match="RUN_DEADLINE_SECONDS"):
        build_service(settings)


def test_more_retries_can_also_break_the_budget():
    settings = _settings(openai_max_retries=5)  # 50 + 15 x 6 = 140 s

    with pytest.raises(ValueError, match="lease"):
        build_service(settings)


def test_a_budget_just_under_the_lease_is_accepted():
    check_time_budget(_settings(run_deadline_seconds=89.0))  # 89 + 15 x 2 = 119 s, under 120 s
