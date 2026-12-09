"""Tracing: off without keys, one Langfuse session per conversation, and never in the test suite."""

import os
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph
from layover.config import Mode, Settings
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights
from layover.observability.tracing import Tracing, build_tracing
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.service import ConversationService, approval_wait_seconds
from layover.storage.conversations import Conversation

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CONVERSATION = Conversation(
    id="c0ffee", scenario_id="delay-5h", mode=Mode.LIVE, ip_hash=None, created_at=NOW
)


def _fake_keys(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "langfuse_public_key": "pk-lf-fake",
        "langfuse_secret_key": "sk-lf-fake",
        "langfuse_base_url": "http://localhost:9",
    }
    return Settings(_env_file=None, **{**values, **overrides})


# --- off without keys ---------------------------------------------------------------------------


def test_without_keys_tracing_is_off_and_every_call_does_nothing() -> None:
    tracing = build_tracing(Settings(_env_file=None))

    assert tracing.enabled is False
    assert tracing.callbacks() == []
    assert tracing.metadata(CONVERSATION) == {}
    tracing.flush()


@pytest.mark.parametrize(
    "overrides",
    [
        {"langfuse_secret_key": None},
        {"langfuse_public_key": None},
        {"langfuse_public_key": "  "},
        {"langfuse_secret_key": ""},
    ],
)
def test_tracing_needs_both_keys(overrides: dict[str, Any]) -> None:
    assert build_tracing(_fake_keys(**overrides)).enabled is False


def test_the_disabled_tracing_neither_imports_nor_calls_langfuse() -> None:
    # A fresh interpreter, since this process may have imported Langfuse for another test.
    code = (
        "import sys\n"
        "from layover.config import Settings\n"
        "from layover.observability.tracing import build_tracing\n"
        "import layover.service\n"
        "t = build_tracing(Settings(_env_file=None))\n"
        "assert not t.enabled and t.callbacks() == []\n"
        "t.flush()\n"
        "loaded = [m for m in sys.modules if m.split('.')[0] == 'langfuse']\n"
        "assert not loaded, loaded\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("LANGFUSE_")}
    result = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, cwd=os.getcwd()
    )

    assert result.returncode == 0, result.stderr[-800:]


# --- with keys ----------------------------------------------------------------------------------


def test_with_keys_the_handler_is_built_without_touching_the_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from langfuse.langchain import CallbackHandler

    attempts: list[object] = []

    def refuse(self: socket.socket, address: object) -> None:
        attempts.append(address)
        raise OSError("the tracing tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", lambda self, address: attempts.append(address))

    tracing = build_tracing(_fake_keys())
    first, second = tracing.callbacks(), tracing.callbacks()
    tracing.flush()

    assert tracing.enabled is True
    assert [type(h) for h in first] == [CallbackHandler]
    # One handler per graph run: the resume after a human's decision must start its own trace,
    # not continue the one that paused (a shared handler would link them).
    assert first[0] is not second[0]
    assert attempts == []


def test_the_metadata_names_the_session_the_trace_and_the_tags() -> None:
    tracing = build_tracing(_fake_keys())

    turn = tracing.metadata(CONVERSATION)
    resume = tracing.metadata(CONVERSATION, trace_name="resume", approval_wait_seconds=42.5)

    assert turn == {
        "langfuse_session_id": "c0ffee",
        "langfuse_trace_name": "turn",
        "langfuse_tags": ["scenario:delay-5h", "mode:live"],
    }
    assert resume["langfuse_session_id"] == "c0ffee"
    assert resume["langfuse_trace_name"] == "resume"
    assert resume["approval_wait_seconds"] == 42.5


def test_a_failing_flush_never_breaks_the_caller() -> None:
    class Broken:
        def flush(self) -> None:
            raise RuntimeError("langfuse is down")

    Tracing(client=Broken(), handler_factory=BaseCallbackHandler).flush()


# --- the suite never sends ----------------------------------------------------------------------


def test_no_langfuse_variable_reaches_an_unmarked_test() -> None:
    # `scripts/com_chaves.py` injects the Langfuse keys into every command, pytest included; the
    # autouse fixture in `tests/conftest.py` takes them out unless the test is marked `live`.
    assert [name for name in os.environ if name.startswith("LANGFUSE_")] == []
    assert build_tracing(Settings(_env_file=None)).enabled is False


# --- the service puts the conversation's id on every run ----------------------------------------


class Recorder(BaseCallbackHandler):
    """Stands in for Langfuse's handler: keeps what each graph run's root was told."""

    def __init__(self) -> None:
        self.roots: list[dict[str, Any]] = []
        self.tools: list[tuple[str, str]] = []  # (name, what it answered)

    def on_tool_start(self, serialized: dict[str, Any] | None, input_str: str, **kwargs: Any):
        self.tools.append((kwargs["name"], ""))

    def on_tool_end(self, output: Any, **kwargs: Any) -> None:
        name, _ = self.tools[-1]
        self.tools[-1] = (name, str(output))

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        if parent_run_id is None:
            self.roots.append(metadata or {})


class Flushes:
    def __init__(self) -> None:
        self.count = 0

    def flush(self) -> None:
        self.count += 1


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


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


REFUND = AIMessage(
    content="",
    tool_calls=[
        {
            "name": "request_refund",
            "args": {
                "booking_code": "LAY001",
                "basis": "DELAY",
                "justification": "Atraso de 5 horas.",
            },
            "id": "r1",
        }
    ],
)


def _service(replies: list[AIMessage]) -> tuple[ConversationService, Recorder, Flushes, Clock]:
    clock = Clock()
    queue = list(replies)

    class Fake(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "fake"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=queue.pop(0))])

    ledger = InMemoryRefundLedger()
    deps = Deps(
        model=Fake(),
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=ledger,
        clock=clock,
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )
    recorder, flushes = Recorder(), Flushes()
    service = ConversationService(
        graphs={Mode.SCRIPTED: build_graph(deps, InMemorySaver())},
        conversations=MemoryConversations(),  # type: ignore[arg-type]
        ledger=ledger,
        clock=clock,
        settings=Settings(_env_file=None),
        tracing=Tracing(client=flushes, handler_factory=lambda: recorder),
    )
    return service, recorder, flushes, clock


def test_every_run_of_a_conversation_carries_its_id_as_the_session() -> None:
    service, recorder, _, clock = _service([REFUND, AIMessage(content="Reembolso pago.")])
    conversation_id = service.start("delay-5h", None).id

    paused = service.send(conversation_id, "Quero o reembolso")
    assert paused.pending_refund is not None
    clock.now += timedelta(seconds=90)
    service.decide(paused.pending_refund.request_id, True, None)

    assert [root["langfuse_session_id"] for root in recorder.roots] == [conversation_id] * 2
    assert [root["langfuse_trace_name"] for root in recorder.roots] == ["turn", "resume"]
    assert all(
        root["langfuse_tags"] == ["scenario:delay-5h", "mode:scripted"] for root in recorder.roots
    )


def test_the_resume_says_how_long_the_pause_lasted_and_the_turn_does_not() -> None:
    service, recorder, _, clock = _service([REFUND, AIMessage(content="Reembolso pago.")])
    conversation_id = service.start("delay-5h", None).id
    paused = service.send(conversation_id, "Quero o reembolso")
    assert paused.pending_refund is not None
    clock.now += timedelta(seconds=90)

    service.decide(paused.pending_refund.request_id, True, None)

    turn, resume = recorder.roots
    assert "approval_wait_seconds" not in turn
    assert resume["approval_wait_seconds"] == 90.0


def test_closing_the_service_flushes_the_tracing() -> None:
    service, _, flushes, _ = _service([])

    service.close()

    assert flushes.count >= 1


def test_approval_wait_is_the_time_from_the_request_to_the_decision() -> None:
    service, _, _, clock = _service([REFUND, AIMessage(content="Reembolso pago.")])
    conversation_id = service.start("delay-5h", None).id
    paused = service.send(conversation_id, "Quero o reembolso")
    assert paused.pending_refund is not None
    ledger = service._ledger
    pending = ledger.get(paused.pending_refund.request_id)
    assert pending is not None and pending.decided_at is None
    assert approval_wait_seconds(pending) is None

    clock.now += timedelta(minutes=3)
    decided = ledger.decide(pending.id, True, "", clock())

    assert approval_wait_seconds(decided) == 180.0


def test_each_tool_call_is_its_own_observation_with_what_it_answered() -> None:
    search = AIMessage(
        content="",
        tool_calls=[{"name": "search_rules", "args": {"query": "atraso"}, "id": "s1"}],
    )
    service, recorder, _, _ = _service([search, AIMessage(content="Conforme o Art. 21.")])
    conversation_id = service.start("delay-5h", None).id

    service.send(conversation_id, "Meu voo atrasou")

    assert [name for name, _ in recorder.tools] == ["search_rules"]
    assert recorder.tools[0][1]  # the excerpts the model was given
