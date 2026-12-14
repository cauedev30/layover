"""The service under the demo's limits: the mode of a new conversation, the turn limit, the credit
that runs out, and the traces sent at the end of every run. No database and no key are needed."""

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import openai
import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph
from layover.agent.nodes import QUOTA_EXHAUSTED_TEXT
from layover.agent.scripted import ScriptedChatModel
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.config import Mode, Settings
from layover.domain.policy import RefundBasis, assess_refund
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights, build_booking
from layover.limits import DemoLimits, LimitGuard, TurnLimitReached
from layover.observability.tracing import Tracing
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.service import ConversationAwaitingApproval, ConversationService
from layover.storage.conversations import Conversation

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
SALT = "test-salt-not-a-secret"
IP = "203.0.113.7"


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """`Settings(_env_file=None)` still reads the environment; these tests count on the defaults."""
    for name in list(os.environ):
        if name.startswith(("LAYOVER_", "LANGFUSE_")) or name in ("DATABASE_URL", "OPENAI_API_KEY"):
            monkeypatch.delenv(name)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class MemoryConversations:
    """`ConversationStore` in a dict, with its two counting queries."""

    def __init__(self) -> None:
        self.rows: dict[str, Conversation] = {}
        self.queries = 0
        self.held = False
        self.created_while_held: list[bool] = []

    @contextmanager
    def exclusive(self) -> Iterator["MemoryConversations"]:
        self.held = True
        try:
            yield self
        finally:
            self.held = False

    def create(self, conversation: Conversation) -> None:
        self.created_while_held.append(self.held)
        self.rows[conversation.id] = conversation

    def get(self, conversation_id: str) -> Conversation | None:
        return self.rows.get(conversation_id)

    def acquire_run(self, conversation_id: str, owner: str, ttl: timedelta) -> bool:
        return True

    def release_run(self, conversation_id: str, owner: str) -> None:
        pass

    def count_since(self, since: datetime, mode: Mode | None = None) -> int:
        self.queries += 1
        return sum(
            row.created_at >= since and (mode is None or row.mode is mode)
            for row in self.rows.values()
        )

    def count_by_ip_since(self, ip_hash: str, since: datetime) -> int:
        self.queries += 1
        return sum(row.created_at >= since and row.ip_hash == ip_hash for row in self.rows.values())


class Flushes:
    def __init__(self) -> None:
        self.count = 0

    def flush(self) -> None:
        self.count += 1


class Rig:
    """A service with a live graph (a model that answers "Olá!" or raises what it is given), a
    scripted graph (the real scripts) and the real `LimitGuard`, on a clock and a store of its own.
    """

    def __init__(self, mode: Mode = Mode.LIVE, tracing: Tracing | None = None, **settings) -> None:
        self.clock = Clock()
        self.store = MemoryConversations()
        self.ledger = InMemoryRefundLedger()
        self.live_calls = 0
        self.live_raises: Exception | None = None
        rig = self

        class Live(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "live-fake"

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                rig.live_calls += 1
                if rig.live_raises is not None:
                    raise rig.live_raises
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="Olá!"))])

        self.settings = Settings(_env_file=None, mode=mode, **settings)
        self.guard = LimitGuard(
            self.store,  # type: ignore[arg-type]
            DemoLimits.from_settings(self.settings),
            self.clock,
        )

        def deps(model: BaseChatModel, **extra) -> Deps:
            return Deps(
                model=model,
                retriever=StaticRetriever(SAMPLE_RULES),
                ledger=self.ledger,
                clock=self.clock,
                approval_limit_cents=50_000,
                flights=alternative_flights,
                **extra,
            )

        graphs = {
            Mode.SCRIPTED: build_graph(
                deps(ScriptedChatModel(scripts=SCENARIO_SCRIPTS)), InMemorySaver()
            )
        }
        if mode is Mode.LIVE:
            graphs[Mode.LIVE] = build_graph(
                deps(Live(), on_quota_exhausted=self.guard.live_exhausted), InMemorySaver()
            )
        self.service = ConversationService(
            graphs=graphs,
            conversations=self.store,  # type: ignore[arg-type]
            ledger=self.ledger,
            clock=self.clock,
            settings=self.settings,
            tracing=tracing,
            guard=self.guard,
        )


def _salted(**settings) -> dict:
    return {"ip_hash_salt": SALT, **settings}


# --- the mode of a new conversation -------------------------------------------------------------


def test_the_31st_live_conversation_of_the_day_is_born_scripted_with_no_error():
    rig = Rig(**_salted())
    modes = [rig.service.start("delay-5h", f"198.51.100.{n}").mode for n in range(31)]

    assert modes[:30] == [Mode.LIVE] * 30
    assert modes[30] is Mode.SCRIPTED


def test_the_16th_conversation_of_one_visitor_is_born_scripted_with_no_error():
    rig = Rig(**_salted())
    modes = [rig.service.start("delay-5h", IP).mode for _ in range(16)]

    assert modes == [Mode.LIVE] * 15 + [Mode.SCRIPTED]
    assert rig.service.start("delay-5h", "198.51.100.1").mode is Mode.LIVE  # another visitor


def test_a_conversation_born_live_before_the_cap_stays_live():
    rig = Rig(**_salted(daily_conversation_cap=1))
    first = rig.service.start("delay-5h", IP)
    second = rig.service.start("delay-5h", "198.51.100.1")
    assert (first.mode, second.mode) == (Mode.LIVE, Mode.SCRIPTED)

    view = rig.service.send(first.id, "Oi")

    assert view.mode is Mode.LIVE
    assert view.messages[-1].text == "Olá!"
    assert rig.service.get(first.id).mode is Mode.LIVE


def test_the_next_utc_day_the_caps_start_from_zero():
    rig = Rig(**_salted(daily_conversation_cap=2))
    rig.clock.now = datetime(2026, 12, 12, 23, 59, tzinfo=UTC)
    assert [rig.service.start("delay-5h", None).mode for _ in range(3)] == [
        Mode.LIVE,
        Mode.LIVE,
        Mode.SCRIPTED,
    ]

    rig.clock.now = datetime(2026, 12, 13, 0, 1, tzinfo=UTC)

    assert rig.service.start("delay-5h", None).mode is Mode.LIVE


def test_in_scripted_mode_everything_is_scripted_and_nothing_is_counted():
    rig = Rig(Mode.SCRIPTED, **_salted())

    views = [rig.service.start("delay-5h", IP) for _ in range(40)]

    assert {view.mode for view in views} == {Mode.SCRIPTED}
    assert rig.store.queries == 0
    assert {row.ip_hash for row in rig.store.rows.values()} == {None}


def test_without_a_salt_nothing_identifies_a_visitor_and_the_daily_cap_still_holds():
    rig = Rig(daily_conversation_cap=20)

    modes = [rig.service.start("delay-5h", IP).mode for _ in range(21)]

    assert modes == [Mode.LIVE] * 20 + [Mode.SCRIPTED]  # the per-visitor 15 did not stop anyone
    assert {row.ip_hash for row in rig.store.rows.values()} == {None}


def test_a_live_service_without_a_salt_warns_once_when_it_is_built(caplog):
    with caplog.at_level(logging.WARNING):
        rig = Rig()
        rig.service.start("delay-5h", IP)
        rig.service.start("delay-5h", IP)

    warnings = [r for r in caplog.records if "IP_HASH_SALT" in r.getMessage()]
    assert len(warnings) == 1


def test_a_service_with_a_salt_or_in_scripted_mode_does_not_warn(caplog):
    with caplog.at_level(logging.WARNING):
        Rig(**_salted())
        Rig(Mode.SCRIPTED)

    assert not [r for r in caplog.records if "IP_HASH_SALT" in r.getMessage()]


def test_the_plain_ip_is_in_neither_the_stored_row_nor_the_logs(caplog):
    rig = Rig(**_salted())

    with caplog.at_level(logging.DEBUG):
        view = rig.service.start("delay-5h", IP)
        rig.service.send(view.id, "Oi")
        rig.service.get(view.id)

    row = rig.store.rows[view.id]
    assert row.ip_hash is not None and len(row.ip_hash) == 64
    assert IP not in row.model_dump_json()
    assert IP not in caplog.text
    assert IP not in view.model_dump_json()


# --- the turn limit -----------------------------------------------------------------------------


def test_the_13th_turn_is_refused_and_the_graph_does_not_run():
    rig = Rig(**_salted())
    conversation_id = rig.service.start("delay-5h", None).id
    for turn in range(12):
        rig.service.send(conversation_id, f"Mensagem {turn}")
    assert rig.live_calls == 12

    with pytest.raises(TurnLimitReached):
        rig.service.send(conversation_id, "Mensagem 13")

    assert rig.live_calls == 12
    view = rig.service.get(conversation_id)
    assert [m.text for m in view.messages if m.role == "passenger"][-1] == "Mensagem 11"


def test_the_turn_limit_also_holds_in_scripted_mode():
    rig = Rig(Mode.SCRIPTED, max_turns=2)
    conversation_id = rig.service.start("delay-40min", None).id
    rig.service.send(conversation_id, "Oi")
    rig.service.send(conversation_id, "E agora?")

    with pytest.raises(TurnLimitReached):
        rig.service.send(conversation_id, "Mais uma")


def test_a_conversation_waiting_for_a_human_gets_the_approval_error_not_the_turn_limit():
    # delay-5h pauses for approval on its first line. With one turn allowed the second would be past
    # the limit, but the pause is the reason that matters to the passenger, and it comes first.
    rig = Rig(Mode.SCRIPTED, max_turns=1)
    conversation_id = rig.service.start("delay-5h", None).id
    paused = rig.service.send(
        conversation_id, "Meu voo atrasou 5 horas, quero o dinheiro de volta."
    )
    assert paused.status == "awaiting_approval"

    with pytest.raises(ConversationAwaitingApproval):
        rig.service.send(conversation_id, "Mais uma")


# --- the credit that runs out -------------------------------------------------------------------


def test_an_exhausted_credit_is_a_clear_answer_and_new_conversations_become_scripted(quota_error):
    rig = Rig(**_salted())
    conversation_id = rig.service.start("delay-5h", IP).id
    rig.live_raises = quota_error

    view = rig.service.send(conversation_id, "Oi")

    assert view.status == "active"
    assert view.messages[-1].text == QUOTA_EXHAUSTED_TEXT
    assert rig.live_calls == 1
    # Looking again (the web app polls) must not call the model: the run is finished, not cut.
    assert rig.service.get(conversation_id).messages[-1].text == QUOTA_EXHAUSTED_TEXT
    assert rig.live_calls == 1
    # Until 00:00 UTC every new conversation is scripted; then the live mode is tried again.
    assert rig.service.start("delay-5h", "198.51.100.1").mode is Mode.SCRIPTED
    rig.clock.now = datetime(2026, 12, 13, 0, 0, 1, tzinfo=UTC)
    assert rig.service.start("delay-5h", "198.51.100.1").mode is Mode.LIVE


def test_the_conversation_that_met_the_exhausted_credit_can_still_be_continued(quota_error):
    rig = Rig(**_salted())
    conversation_id = rig.service.start("delay-5h", None).id
    rig.live_raises = quota_error
    rig.service.send(conversation_id, "Oi")
    rig.live_raises = None  # the credit came back (a top-up)

    view = rig.service.send(conversation_id, "Voltei")

    assert view.messages[-1].text == "Olá!"


def test_an_ordinary_rate_limit_does_not_mark_the_guard(rate_limit_error):
    rig = Rig(**_salted())
    conversation_id = rig.service.start("delay-5h", None).id
    rig.live_raises = rate_limit_error

    with pytest.raises(openai.RateLimitError):
        rig.service.send(conversation_id, "Oi")

    assert rig.service.start("delay-5h", None).mode is Mode.LIVE


# --- the traces leave at the end of every run ---------------------------------------------------


def _traced(**settings) -> tuple[Rig, Flushes]:
    flushes = Flushes()
    return Rig(Mode.SCRIPTED, tracing=Tracing(client=flushes), **settings), flushes


def test_the_traces_are_flushed_once_per_graph_run():
    rig, flushes = _traced()
    conversation_id = rig.service.start("delay-5h", None).id
    assert flushes.count == 0  # starting runs no graph

    paused = rig.service.send(
        conversation_id, "Meu voo atrasou 5 horas, quero o dinheiro de volta."
    )
    assert flushes.count == 1
    assert paused.pending_refund is not None
    rig.service.get(conversation_id)  # nothing to mend, so no run, so no flush
    assert flushes.count == 1

    rig.service.decide(paused.pending_refund.request_id, True, None)  # the resume is a run
    assert flushes.count == 2
    rig.service.send(conversation_id, "Em quanto tempo recebo o dinheiro de volta?")
    assert flushes.count == 3


def test_the_traces_are_flushed_also_when_the_run_raises():
    flushes = Flushes()
    rig = Rig(tracing=Tracing(client=flushes), **_salted())
    conversation_id = rig.service.start("delay-5h", None).id
    rig.live_raises = RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        rig.service.send(conversation_id, "Oi")

    assert flushes.count == 1


def test_a_request_that_runs_the_graph_twice_flushes_once():
    # The first request dies in the model call and leaves a cut run. The next `send` finishes that
    # run and then takes the new message: two graph runs, one request, one flush (after the lease).
    flushes = Flushes()
    rig = Rig(tracing=Tracing(client=flushes), **_salted())
    conversation_id = rig.service.start("delay-5h", None).id
    rig.live_raises = RuntimeError("the process died")
    with pytest.raises(RuntimeError):
        rig.service.send(conversation_id, "Oi")
    assert flushes.count == 1
    rig.live_raises = None

    rig.service.send(conversation_id, "E então?")

    assert rig.live_calls == 3  # the failed call, the finishing call, the new message's call
    assert flushes.count == 2


def test_the_flush_comes_after_the_lease_is_given_back():
    events: list[str] = []
    rig = Rig(Mode.SCRIPTED, tracing=Tracing(client=_Recorder(events)))
    release = rig.store.release_run

    def release_run(conversation_id: str, owner: str) -> None:
        events.append("release")
        release(conversation_id, owner)

    rig.store.release_run = release_run  # type: ignore[method-assign]
    conversation_id = rig.service.start("delay-5h", None).id

    rig.service.send(conversation_id, "Meu voo atrasou 5 horas.")

    assert events == ["release", "flush"]


class _Recorder:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def flush(self) -> None:
        self.events.append("flush")


def test_a_poll_that_runs_nothing_does_not_flush():
    flushes = Flushes()
    rig = Rig(Mode.SCRIPTED, tracing=Tracing(client=flushes))
    conversation_id = rig.service.start("delay-5h", None).id
    rig.service.send(conversation_id, "Meu voo atrasou 5 horas.")
    flushes.count = 0

    for _ in range(3):
        rig.service.get(conversation_id)

    assert flushes.count == 0


def test_a_refused_send_runs_nothing_and_does_not_flush():
    flushes = Flushes()
    rig = Rig(Mode.SCRIPTED, tracing=Tracing(client=flushes), max_turns=1)
    conversation_id = rig.service.start("delay-40min", None).id
    rig.service.send(conversation_id, "Oi")
    flushes.count = 0

    with pytest.raises(TurnLimitReached):
        rig.service.send(conversation_id, "De novo")

    assert flushes.count == 0


def test_with_tracing_off_a_run_flushes_nothing_and_does_not_fail():
    rig = Rig(Mode.SCRIPTED)  # `Tracing()` is the disabled one
    conversation_id = rig.service.start("delay-5h", None).id

    view = rig.service.send(conversation_id, "Meu voo atrasou 5 horas.")

    assert view.messages[-1].role == "agent"
    assert not rig.service._tracing.enabled


# --- the list of refund requests ----------------------------------------------------------------


def test_the_approvals_list_keeps_the_newest_requests_up_to_the_limit():
    rig = Rig(Mode.SCRIPTED)
    booking = build_booking("delay-5h", NOW)
    assessment = assess_refund(booking, RefundBasis.DELAY, NOW + timedelta(hours=1), 50_000)
    opened = [
        rig.ledger.open(f"t{n}", "c", booking, assessment, "x", NOW + timedelta(minutes=n))
        for n in range(5)
    ]

    newest = [view.id for view in rig.service.list_approvals(None, 2)]

    assert newest == [opened[4].id, opened[3].id]
    assert len(rig.service.list_approvals(None)) == 5  # the default (50) keeps all five


def test_a_live_start_counts_and_creates_under_one_lock():
    """Otherwise a burst of creates would all read the count from before any of them."""
    rig = Rig()

    rig.service.start("delay-5h", IP)

    assert rig.store.created_while_held == [True]
