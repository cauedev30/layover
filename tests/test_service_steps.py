"""The steps in the conversation view (task 7.4): what the graph recorded, priced for the screen.

The first tests run the service on an in-memory checkpointer and ledger; the last ones, marked
`integration`, run it on PostgreSQL, where the steps must survive in the checkpoint.
"""

from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph
from layover.agent.scripted import ScriptedChatModel
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.config import Mode, Settings
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights, list_scenarios
from layover.observability.tracing import Tracing
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.service import ConversationService, ConversationView
from layover.storage.conversations import Conversation

START = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
SCENARIO = next(s for s in list_scenarios() if s.id == "delay-5h")


class Clock:
    """A clock the test moves, shared by the graph and the service."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


class MemoryConversations:
    """The few methods of `ConversationStore` the service uses, kept in a dict."""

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


class Tokens(BaseChatModel):
    """Answers once with fixed token counts, so the model step has something to price."""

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


class SpyTracing(Tracing):
    """Remembers the `approval_wait_seconds` each run was given."""

    def __init__(self) -> None:
        super().__init__()
        self.waits: list[float | None] = []

    def metadata(self, conversation, *, trace_name="turn", approval_wait_seconds=None):
        self.waits.append(approval_wait_seconds)
        return super().metadata(
            conversation, trace_name=trace_name, approval_wait_seconds=approval_wait_seconds
        )


def _service(
    model: BaseChatModel, mode: Mode, clock: Clock, tracing: Tracing | None = None
) -> tuple[ConversationService, MemoryConversations]:
    ledger = InMemoryRefundLedger()
    deps = Deps(
        model=model,
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=ledger,
        clock=clock,
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )
    store = MemoryConversations()
    service = ConversationService(
        graphs={mode: build_graph(deps, InMemorySaver())},
        conversations=store,  # type: ignore[arg-type]
        ledger=ledger,
        clock=clock,
        settings=Settings(_env_file=None, mode=mode),
        tracing=tracing,
    )
    return service, store


def _scripted_service(clock: Clock, tracing: Tracing | None = None):
    model = ScriptedChatModel(scripts=SCENARIO_SCRIPTS)
    return _service(model, Mode.SCRIPTED, clock, tracing)


def _to_the_pause(service: ConversationService) -> ConversationView:
    conversation_id = service.start("delay-5h", None).id
    # The first line already asks for the money back, so the refund pauses the conversation there.
    view = service.send(conversation_id, SCENARIO.suggested_messages[0])
    assert view.status == "awaiting_approval"
    return view


def test_the_view_has_no_steps_before_the_first_message():
    service, _ = _scripted_service(Clock())

    assert service.start("delay-5h", None).steps == []


def test_a_conversation_whose_checkpoint_has_no_steps_returns_an_empty_list():
    service, store = _scripted_service(Clock())
    conversation = Conversation(
        id="old", scenario_id="delay-5h", mode=Mode.SCRIPTED, ip_hash=None, created_at=START
    )
    store.create(conversation)
    # The state of a conversation saved before 7.4: messages and usage, and no `steps` key.
    old_state = {"messages": [], "usage": {"input_tokens": 5, "output_tokens": 5, "model_ms": 1}}

    view = service._view(conversation, old_state, "active")

    assert view.steps == []


def test_the_pause_shows_the_steps_so_far_and_no_approval():
    service, _ = _scripted_service(Clock())

    view = _to_the_pause(service)

    assert [step.kind for step in view.steps] == [
        "model",
        "tool",
        "model",
        "tool",
        "model",
        "policy",
    ]
    policy = view.steps[-1]
    assert policy.kind == "policy"
    assert policy.outcome == "needs_approval"
    assert view.steps[3].passages  # the search, with the passages it found


def test_a_decision_adds_the_approval_with_the_wait_and_the_refund_and_traces_the_same_wait():
    clock = Clock()
    tracing = SpyTracing()
    service, _ = _scripted_service(clock, tracing)
    paused = _to_the_pause(service)
    assert paused.pending_refund is not None
    clock.now = START + timedelta(minutes=3, seconds=30)

    service.decide(paused.pending_refund.request_id, True, "Atraso comprovado.")

    view = service.get(paused.id)
    tail = view.steps[-3:]
    assert [step.kind for step in tail] == ["approval", "refund", "model"]
    approval = tail[0]
    assert approval.kind == "approval"
    assert (approval.approved, approval.note) == (True, "Atraso comprovado.")
    assert approval.waited_seconds == 210.0
    assert tail[1].outcome == "executed"
    assert tracing.waits[-1] == approval.waited_seconds


def test_a_rejection_records_not_approved_and_the_note():
    service, _ = _scripted_service(Clock())
    paused = _to_the_pause(service)
    assert paused.pending_refund is not None

    service.decide(paused.pending_refund.request_id, False, "Dados não conferem.")

    view = service.get(paused.id)
    approval = next(step for step in view.steps if step.kind == "approval")
    assert (approval.approved, approval.note) == (False, "Dados não conferem.")
    assert not any(step.kind == "refund" for step in view.steps)


def test_deciding_twice_does_not_add_a_second_approval():
    service, _ = _scripted_service(Clock())
    paused = _to_the_pause(service)
    assert paused.pending_refund is not None
    request_id = paused.pending_refund.request_id
    service.decide(request_id, True, "ok")
    steps = service.get(paused.id).steps

    service.decide(request_id, True, "ok")
    service.decide(request_id, False, "mudei de ideia")

    assert service.get(paused.id).steps == steps


def test_a_live_model_step_has_the_cost_of_its_tokens_and_a_scripted_one_costs_nothing():
    clock = Clock()
    live, live_store = _service(Tokens(), Mode.LIVE, clock)
    scripted, scripted_store = _service(Tokens(), Mode.SCRIPTED, clock)
    for store, mode in ((live_store, Mode.LIVE), (scripted_store, Mode.SCRIPTED)):
        store.create(
            Conversation(
                id=f"c-{mode.value}",
                scenario_id="delay-5h",
                mode=mode,
                ip_hash=None,
                created_at=START,
            )
        )

    live_view = live.send("c-live", "oi")
    scripted_view = scripted.send("c-scripted", "oi")

    (live_step,) = live_view.steps
    (scripted_step,) = scripted_view.steps
    assert live_step.kind == "model" and scripted_step.kind == "model"
    assert (live_step.input_tokens, live_step.output_tokens) == (1_000_000, 1_000_000)
    assert live_step.cost_usd == pytest.approx(0.60)
    assert scripted_step.cost_usd == 0.0


# -- on PostgreSQL ----------------------------------------------------------------------------


@pytest.mark.integration
def test_the_steps_survive_in_the_postgres_checkpoint_across_the_pause(service):
    paused = _to_the_pause(service)
    assert [step.kind for step in paused.steps][-2:] == ["model", "policy"]
    assert paused.pending_refund is not None

    service.decide(paused.pending_refund.request_id, True, "Atraso comprovado.")
    view = service.get(paused.id)

    kinds = [step.kind for step in view.steps]
    assert kinds[-3:] == ["approval", "refund", "model"]
    assert kinds.count("approval") == 1 and kinds.count("refund") == 1
    approval = next(step for step in view.steps if step.kind == "approval")
    assert approval.waited_seconds is not None and approval.waited_seconds >= 0
    # The same steps, through another service on the same database.
    assert service.get(paused.id).steps == view.steps
    assert all(step.turn == 1 for step in view.steps)  # the pause and its resume are one turn
    # The view has the steps with the model's price, even when it is zero (scripted).
    model_steps = [step for step in view.steps if step.kind == "model"]
    assert model_steps and all(step.cost_usd == 0.0 for step in model_steps)


@pytest.mark.integration
def test_a_rejection_on_postgres_records_not_approved_and_the_note(service):
    paused = _to_the_pause(service)
    assert paused.pending_refund is not None

    service.decide(paused.pending_refund.request_id, False, "Dados não conferem.")

    view = service.get(paused.id)
    approval = next(step for step in view.steps if step.kind == "approval")
    assert (approval.approved, approval.note) == (False, "Dados não conferem.")
