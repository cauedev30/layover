"""Which graphs a service has for each mode, and what a conversation of another mode does."""

from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from psycopg_pool import ConnectionPool

from layover.agent.deps import Deps
from layover.agent.graph import build_graph
from layover.config import Mode, Settings
from layover.domain.policy import RefundBasis, assess_refund
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights, build_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.service import (
    ConversationNotFound,
    ConversationService,
    ModeUnavailable,
    build_service,
)
from layover.storage.conversations import Conversation

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


class MemoryConversations:
    """The few methods of `ConversationStore` the service uses, kept in a dict."""

    def __init__(self) -> None:
        self.rows: dict[str, Conversation] = {}

    def exclusive(self) -> AbstractContextManager["MemoryConversations"]:
        return nullcontext(self)

    def create(self, conversation: Conversation) -> None:
        self.rows[conversation.id] = conversation

    def get(self, conversation_id: str) -> Conversation | None:
        return self.rows.get(conversation_id)

    def acquire_run(self, conversation_id: str, owner: str, ttl: timedelta) -> bool:
        return True

    def release_run(self, conversation_id: str, owner: str) -> None:
        pass

    def count_since(self, since: datetime, mode: Mode | None = None) -> int:
        return 0  # the demo's limits are tested in `test_service_limits.py`

    def count_by_ip_since(self, ip_hash: str, since: datetime) -> int:
        return 0


class Tokens(BaseChatModel):
    """Answers once with fixed token counts, so the view has something to price."""

    @property
    def _llm_type(self) -> str:
        return "tokens"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        reply = AIMessage(content="Olá!")
        reply.usage_metadata = {
            "input_tokens": 1_000_000,
            "output_tokens": 1_000_000,
            "total_tokens": 2_000_000,
        }
        return ChatResult(generations=[ChatGeneration(message=reply)])


def _graph(ledger: InMemoryRefundLedger):
    deps = Deps(
        model=Tokens(),
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=ledger,
        clock=lambda: NOW,
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )
    return build_graph(deps, InMemorySaver())


def _service(modes: list[Mode], mode: Mode) -> tuple[ConversationService, MemoryConversations]:
    ledger = InMemoryRefundLedger()
    store = MemoryConversations()
    service = ConversationService(
        graphs={m: _graph(ledger) for m in modes},
        conversations=store,  # type: ignore[arg-type]
        ledger=ledger,
        clock=lambda: NOW,
        settings=Settings(_env_file=None, mode=mode),
    )
    return service, store


def _stored(store: MemoryConversations, mode: Mode) -> str:
    conversation = Conversation(
        id=f"c-{mode.value}",
        scenario_id="delay-5h",
        mode=mode,
        ip_hash=None,
        created_at=NOW,
    )
    store.create(conversation)
    return conversation.id


def test_start_stores_the_mode_of_the_service():
    service, store = _service([Mode.SCRIPTED, Mode.LIVE], Mode.LIVE)

    view = service.start("delay-5h", None)

    assert view.mode is Mode.LIVE
    assert store.rows[view.id].mode is Mode.LIVE


def test_a_conversation_whose_mode_has_no_graph_is_mode_unavailable_not_a_key_error():
    service, store = _service([Mode.SCRIPTED], Mode.SCRIPTED)
    conversation_id = _stored(store, Mode.LIVE)

    with pytest.raises(ModeUnavailable):
        service.get(conversation_id)
    with pytest.raises(ModeUnavailable):
        service.send(conversation_id, "oi")


def test_deciding_a_request_of_an_unavailable_mode_leaves_the_ledger_untouched():
    service, store = _service([Mode.SCRIPTED], Mode.SCRIPTED)
    conversation_id = _stored(store, Mode.LIVE)
    ledger = service._ledger
    assessment = _assessment()
    request = ledger.open(conversation_id, "call-1", _booking(), assessment, "x", NOW)

    with pytest.raises(ModeUnavailable):
        service.decide(request.id, True, None)

    assert ledger.get(request.id).status.name == "PENDING"


def test_unknown_conversation_is_still_not_found():
    service, _ = _service([Mode.SCRIPTED], Mode.SCRIPTED)

    with pytest.raises(ConversationNotFound):
        service.get("nope")


def test_a_live_conversation_shows_what_its_tokens_cost():
    service, store = _service([Mode.SCRIPTED, Mode.LIVE], Mode.LIVE)
    live_id = _stored(store, Mode.LIVE)

    view = service.send(live_id, "oi")

    assert (view.usage.input_tokens, view.usage.output_tokens) == (1_000_000, 1_000_000)
    assert view.usage.cost_usd == pytest.approx(0.60)


def test_a_scripted_conversation_costs_nothing():
    service, store = _service([Mode.SCRIPTED, Mode.LIVE], Mode.LIVE)
    scripted_id = _stored(store, Mode.SCRIPTED)

    view = service.send(scripted_id, "oi")

    assert view.usage.input_tokens == 1_000_000
    assert view.usage.cost_usd == 0.0


def _booking():
    return build_booking("delay-5h", NOW)


def _assessment():
    return assess_refund(_booking(), RefundBasis.DELAY, NOW + timedelta(hours=1), 50_000)


# --- build_service ----------------------------------------------------------------------------


def test_live_without_a_key_stops_before_any_database_is_opened(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(
        _env_file=None,
        mode=Mode.LIVE,
        openai_api_key=None,
        database_url="postgresql://nobody:nothing@127.0.0.1:1/none",
    )

    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_service(settings)


@pytest.mark.integration
def test_in_scripted_mode_the_service_has_only_the_scripted_graph(settings: Settings, pool):
    service = build_service(settings)
    try:
        assert set(service._graphs) == {Mode.SCRIPTED}
    finally:
        service.close()


@pytest.mark.integration
def test_in_live_mode_the_service_has_both_graphs_and_starts_live_conversations(
    settings: Settings, pool: ConnectionPool
):
    live = Settings(
        _env_file=None,
        mode=Mode.LIVE,
        database_url=settings.database_url,
        openai_api_key="sk-test-not-a-real-key",
    )
    # The service refuses to start on rules the live embedder did not make. No search runs here,
    # so relabelling the scripted rules stands in for a live bootstrap (which would call OpenAI).
    with pool.connection() as conn:
        conn.execute("UPDATE rule_chunks SET embedder_name = 'openai:text-embedding-3-small'")
    service = build_service(live)
    try:
        assert set(service._graphs) == {Mode.SCRIPTED, Mode.LIVE}
        started = service.start("delay-5h", None)
        assert started.mode is Mode.LIVE
        assert service.get(started.id).mode is Mode.LIVE
    finally:
        service.close()


@pytest.mark.integration
def test_in_live_mode_a_scripted_conversation_searches_the_rules_without_openai(
    settings: Settings, pool: ConnectionPool
):
    # A daily cap of 0 sends every new conversation to the script. Its rule search must not embed
    # the question (the key below is not real, so an OpenAI call would fail and the step would not
    # be `ok`): it reads the sample rules in memory.
    live = Settings(
        _env_file=None,
        mode=Mode.LIVE,
        database_url=settings.database_url,
        openai_api_key="sk-test-not-a-real-key",
        daily_conversation_cap=0,
    )
    with pool.connection() as conn:
        conn.execute("UPDATE rule_chunks SET embedder_name = 'openai:text-embedding-3-small'")
    service = build_service(live)
    try:
        started = service.start("delay-5h", None)
        assert started.mode is Mode.SCRIPTED

        view = service.send(started.id, "Meu voo atrasou 5 horas.")

        searches = [
            step for step in view.steps if step.kind == "tool" and step.tool == "search_rules"
        ]
        assert len(searches) == 1
        assert searches[0].ok
        assert searches[0].passages
        assert "Art. 21" in view.messages[-1].text
    finally:
        service.close()
