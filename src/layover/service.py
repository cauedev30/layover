"""The conversation service: runs the graph for one conversation at a time, with all its state in
PostgreSQL.

Nothing is kept in Python between calls, with one exception on purpose: the `LimitGuard` remembers
that OpenAI said the credit is over (`layover.limits`; a restarted process finds out again with one
call). A conversation is its row in `conversations` plus the
checkpoints the graph saved under the same id (its `thread_id`) plus the requests in the ledger,
so any process that knows the id can continue it, also after another one died mid-run.

Only one request runs the graph of a conversation at a time. It takes a lease on the
conversation's row (`ConversationStore.acquire_run`) and gives it back when done; a lease nobody
gives back runs out after `RUN_LEASE`. So "the graph has steps left and nobody holds the lease"
means a process died mid-run, and `get`, `send` and a repeated `decide` finish that run.

One crash window needs care: the process dies after the ledger recorded a human's decision but
before the graph was resumed. The request is then no longer pending, so no inbox button is left to
press. `get` and `send` close that window themselves (`_resume_if_decided`).
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import AwareDatetime, BaseModel, Field

from layover.agent.deps import Clock, Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.models import build_chat_model, cost_usd
from layover.agent.nodes import RUN_DEADLINE
from layover.agent.scripted import ScriptedChatModel
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.agent.steps import STEPS, ApprovalStep, ModelStep, PolicyStep, RefundStep, ToolStep
from layover.agent.tools import FLIGHTS_OFFERED
from layover.citations import extract_articles
from layover.config import Mode, Settings
from layover.domain.models import Booking
from layover.domain.policy import RefundBasis
from layover.domain.refunds import RefundLedger, RefundRequest, RefundStatus
from layover.domain.scenarios import (
    alternative_flights,
    build_booking,
    due_suggestions,
    list_scenarios,
)
from layover.limits import DemoLimits, LimitGuard, hash_ip
from layover.observability.tracing import Tracing, build_tracing
from layover.rag.embeddings import build_embedder
from layover.rag.retriever import VectorRetriever
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.store import RuleStore, require_rules_of
from layover.rag.types import Retriever
from layover.storage.conversations import Conversation, ConversationStore
from layover.storage.db import create_pool
from layover.storage.refunds import PostgresRefundLedger

logger = logging.getLogger(__name__)


@dataclass
class _Request:
    """What happened in one request, for `_run_lease`: did it run the graph?"""

    ran_graph: bool = False


# The request being served by this thread (set by `_run_lease`, read by `_run`). A context variable
# and not an attribute of the service: the service is shared by the threads of the API.
_current_request: ContextVar[_Request | None] = ContextVar("current_request", default=None)


class ConversationNotFound(Exception):
    """No conversation has this id."""


class ApprovalNotFound(Exception):
    """No refund request has this id."""


class ConversationAwaitingApproval(Exception):
    """The conversation waits for a human to decide a refund; it takes no new message."""


class ConversationBusy(Exception):
    """Another request is running this conversation's graph right now."""


class ScenarioNotFound(Exception):
    """No demo scenario has this id."""


class ModeUnavailable(Exception):
    """The conversation was made in a mode this service has no graph for (`live` without a key)."""


# How long a request may hold a conversation's graph. A run takes seconds; the lease only has to
# outlive one, and it frees a conversation whose process died.
RUN_LEASE = timedelta(minutes=2)


def check_time_budget(settings: Settings) -> None:
    """Refuse settings under which a run could outlast `RUN_LEASE`.

    The deadline stops a run from starting a model call or a rule search, but one already started
    can take `timeout * (retries + 1)` more. So that is the worst case: the deadline plus one call.
    """
    one_call = settings.openai_timeout_seconds * (settings.openai_max_retries + 1)
    worst = settings.run_deadline_seconds + one_call
    if worst >= RUN_LEASE.total_seconds():
        raise ValueError(
            f"LAYOVER_RUN_DEADLINE_SECONDS ({settings.run_deadline_seconds:g}) plus one OpenAI "
            f"call (LAYOVER_OPENAI_TIMEOUT_SECONDS x (LAYOVER_OPENAI_MAX_RETRIES + 1) = "
            f"{one_call:g}) is {worst:g} seconds, which does not stay under the conversation "
            f"lease of {RUN_LEASE.total_seconds():g} seconds"
        )


# `GET /api/approvals?limit=`: how many waiting and how many other requests: default and maximum.
APPROVALS_DEFAULT_LIMIT = 50
APPROVALS_MAX_LIMIT = 200

ConversationStatus = Literal["active", "awaiting_approval", "running"]


class MessageView(BaseModel):
    role: Literal["passenger", "agent"]
    text: str
    articles: list[str]


class UsageView(BaseModel):
    input_tokens: int
    output_tokens: int
    cost_usd: float
    model_ms: int


class PendingRefundView(BaseModel):
    request_id: str
    amount_cents: int


class ModelStepView(ModelStep):
    """A model step with what its tokens cost. The price is configuration, so the state keeps only
    the tokens and the view works the cost out."""

    cost_usd: float


# What each node did, discriminated by `kind` (task 7.4). Only the model step is changed here.
StepView = Annotated[
    ModelStepView | ToolStep | PolicyStep | ApprovalStep | RefundStep, Field(discriminator="kind")
]


class ConversationView(BaseModel):
    id: str
    scenario_id: str
    mode: Mode
    # `running`: a request is past the pause and still working (its answer is not there yet).
    # Clients keep polling while the status is `awaiting_approval` or `running`.
    status: ConversationStatus
    booking: Booking
    messages: list[MessageView]
    pending_refund: PendingRefundView | None
    suggested_messages: list[str]
    usage: UsageView
    # What the nodes did, in order, for the whole conversation. Empty for a conversation made
    # before the steps existed.
    steps: list[StepView]


class ApprovalView(BaseModel):
    """A `RefundRequest` as the API shows it: the conversation's id is the thread's id."""

    id: str
    conversation_id: str
    tool_call_id: str
    booking_code: str
    passenger_name: str
    amount_cents: int
    basis: RefundBasis
    delay_minutes: int
    article: str
    recommendation: str
    status: RefundStatus
    created_at: AwareDatetime
    decided_at: AwareDatetime | None
    decision_note: str | None
    executed_at: AwareDatetime | None


def _flights_listed(state: dict) -> bool:
    """Whether a list of alternative flights was shown in this conversation."""
    return any(
        isinstance(message, ToolMessage) and message.text.startswith(FLIGHTS_OFFERED)
        for message in state.get("messages", [])
    )


def _approval_view(request: RefundRequest) -> ApprovalView:
    data = request.model_dump()
    data["conversation_id"] = data.pop("thread_id")
    return ApprovalView.model_validate(data)


def _config(conversation_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": conversation_id}}


def approval_wait_seconds(request: RefundRequest) -> float | None:
    """How long the refund waited for a human: from its creation to the decision (None if open).

    The tracing puts this number on the run that resumes after the decision.
    """
    if request.decided_at is None:
        return None
    return (request.decided_at - request.created_at).total_seconds()


class ConversationService:
    """Starts conversations, takes the passenger's lines and the human's decisions."""

    def __init__(
        self,
        graphs: dict[Mode, CompiledStateGraph],
        conversations: ConversationStore,
        ledger: RefundLedger,
        clock: Clock,
        settings: Settings,
        on_close: Callable[[], None] | None = None,
        tracing: Tracing | None = None,
        guard: LimitGuard | None = None,
    ) -> None:
        self._graphs = graphs
        self._conversations = conversations
        self._ledger = ledger
        self._clock = clock
        self._settings = settings
        self._on_close = on_close
        self._tracing = tracing or Tracing()
        # Without a guard of its own the service makes one from the settings, so no service can
        # run `live` without limits. `build_service` passes the one its live graph tells about the
        # credit.
        self._guard = guard or LimitGuard(conversations, DemoLimits.from_settings(settings), clock)
        self._ip_salt = _filled(settings.ip_hash_salt)
        if settings.mode is Mode.LIVE and self._ip_salt is None:
            logger.warning(
                "LAYOVER_IP_HASH_SALT is not set: visitors cannot be told apart, so the "
                "per-visitor conversation cap is off and only the daily cap holds"
            )
        self._scenarios = {scenario.id: scenario for scenario in list_scenarios()}

    def start(self, scenario_id: str, client_ip: str | None) -> ConversationView:
        """A new conversation. Nothing is written to the graph: its first run carries the booking.

        In `live` mode the limits choose the mode of the conversation (`LimitGuard`): past the daily
        cap, the visitor's cap or an exhausted credit it is born `scripted`, and nobody is refused.
        The visitor's address is stored only as a keyed hash (`ip_hash`), and not at all without a
        salt. In `scripted` mode everything is scripted and no count is made.
        """
        if scenario_id not in self._scenarios:
            raise ScenarioNotFound(scenario_id)
        ip_hash = None
        if self._settings.mode is Mode.LIVE and client_ip and self._ip_salt:
            ip_hash = hash_ip(client_ip, self._ip_salt)

        def create(store: ConversationStore, mode: Mode) -> Conversation:
            conversation = Conversation(
                id=uuid4().hex,
                scenario_id=scenario_id,
                mode=mode,
                ip_hash=ip_hash,
                created_at=self._clock(),
            )
            store.create(conversation)
            return conversation

        if self._settings.mode is Mode.LIVE:
            # Count and create as one step: in a burst, each one sees the ones before it.
            with self._conversations.exclusive() as store:
                conversation = create(store, self._guard.mode_for_new_conversation(ip_hash, store))
        else:
            conversation = create(self._conversations, Mode.SCRIPTED)
        return self._view(conversation, {}, "active")

    def send(self, conversation_id: str, text: str) -> ConversationView:
        """The passenger's next line; runs the graph until it answers or pauses for a human.

        Raises `ConversationBusy` when another request is running this conversation, and
        `TurnLimitReached` when it already has the most passenger messages the demo takes.
        """
        conversation = self._load(conversation_id)
        graph = self._graph_for(conversation)
        config = _config(conversation.id)
        with self._run_lease(conversation.id) as deadline:
            if deadline is None:
                raise ConversationBusy(conversation.id)
            snapshot = self._settle(conversation, deadline)
            if snapshot.interrupts:
                # A new message would drop the pause, and the approved refund would never be paid.
                raise ConversationAwaitingApproval(conversation.id)
            # In both modes: the scripted one costs nothing, but a conversation must end somewhere.
            self._guard.check_turn(
                sum(isinstance(m, HumanMessage) for m in snapshot.values.get("messages", []))
            )
            graph_input: dict[str, Any] = {"messages": [HumanMessage(content=text)]}
            if not snapshot.values.get("messages"):
                # The booking's dates are relative to when the conversation started, not to now.
                booking = build_booking(conversation.scenario_id, conversation.created_at)
                graph_input["booking"] = booking.model_dump(mode="json")
            self._run(graph, graph_input, conversation, "turn", deadline)
            snapshot = graph.get_state(config)
        return self._view_of(conversation, snapshot)

    def get(self, conversation_id: str) -> ConversationView:
        """The conversation as it is now.

        When no other request is running it, the call first mends what a dead process left: a
        pause on a request the ledger already decided is resumed (or the conversation would stay
        stuck), and a run cut short is finished. The lease makes that safe, since with nobody
        holding it a run with steps left can only be a dead one. While another request holds the
        lease, the graph is not touched and the view says `running` if that request is past the
        pause. The web app polls this call.
        """
        conversation = self._load(conversation_id)
        graph = self._graph_for(conversation)
        with self._run_lease(conversation.id) as deadline:
            if deadline is not None:
                snapshot = self._settle(conversation, deadline)
            else:
                snapshot = graph.get_state(_config(conversation.id))
        return self._view_of(conversation, snapshot)

    def list_approvals(
        self, status: RefundStatus | None, limit: int = APPROVALS_DEFAULT_LIMIT
    ) -> list[ApprovalView]:
        """The waiting requests and then the others, at most `limit` of each, newest first."""
        return [_approval_view(request) for request in self._ledger.list(status, limit)]

    def decide(self, request_id: str, approved: bool, note: str | None) -> ApprovalView:
        """Record the human's decision in the ledger, then let the paused conversation go on.

        The graph resumes with what the ledger says, not with the arguments: if the decision was
        already recorded (a retry after a crash), the first one stands. When another request holds
        the conversation's lease, the decision is only recorded: the next `get`, or a repeated
        `decide`, carries it on from the ledger.
        """
        request = self._ledger.get(request_id)
        if request is not None:
            owner = self._conversations.get(request.thread_id)
            if owner is not None:
                # Before the ledger records anything: a decision this service cannot carry on
                # would be recorded and then stuck.
                self._graph_for(owner)
        try:
            decided = self._ledger.decide(request_id, approved, note or "", self._clock())
        except KeyError:
            raise ApprovalNotFound(request_id) from None
        conversation = self._conversations.get(decided.thread_id)
        if conversation is not None:
            with self._run_lease(conversation.id) as deadline:
                if deadline is not None:
                    self._continue(conversation, decided, deadline)
        current = self._ledger.get(request_id)
        assert current is not None
        return _approval_view(current)

    def close(self) -> None:
        """Send the traces still queued and release what the service holds (the connection pool).

        Calling it again does nothing more.
        """
        self._tracing.flush()
        on_close, self._on_close = self._on_close, None
        if on_close is not None:
            on_close()

    def _continue(
        self, conversation: Conversation, decided: RefundRequest, deadline: datetime
    ) -> None:
        graph = self._graph_for(conversation)
        config = _config(conversation.id)
        snapshot = graph.get_state(config)
        waiting_for_this = (
            bool(snapshot.interrupts) and snapshot.interrupts[0].value["request_id"] == decided.id
        )
        if waiting_for_this and decided.status in (RefundStatus.APPROVED, RefundStatus.REJECTED):
            # Worked out once: the approval step and the trace's metadata carry the same number.
            waited = approval_wait_seconds(decided)
            answer = {
                "approved": decided.status == RefundStatus.APPROVED,
                "note": decided.decision_note,
                "waited_seconds": waited,
            }
            self._run(
                graph,
                Command(resume=answer),
                conversation,
                "resume",
                deadline,
                approval_wait_seconds=waited,
            )
        elif self._was_cut(snapshot):
            self._run(graph, None, conversation, "resume", deadline)

    def _run(
        self,
        graph: CompiledStateGraph,
        graph_input: Any,
        conversation: Conversation,
        trace_name: Literal["turn", "resume"],
        deadline: datetime,
        *,
        approval_wait_seconds: float | None = None,
    ) -> None:
        """Run or resume the graph until `deadline` (the lease's, see `_run_lease`), and traced.

        Every start of the graph comes through here (a new message, a resume after a decision,
        the end of a cut run), so no request can outlast the lease and every run lands in the
        conversation's Langfuse session. `trace_name` is `turn` for a passenger's message and
        `resume` for the rest (a decision, or a run a dead process left half done).
        """
        config = _config(conversation.id)
        config["configurable"][RUN_DEADLINE] = deadline
        config["callbacks"] = self._tracing.callbacks()
        config["metadata"] = self._tracing.metadata(
            conversation, trace_name=trace_name, approval_wait_seconds=approval_wait_seconds
        )
        request = _current_request.get()
        if request is not None:
            # Marked before the run, so a run that raises still gets its traces sent.
            request.ran_graph = True
        run_graph(graph, graph_input, config)

    @staticmethod
    def _was_cut(snapshot: Any) -> bool:
        """A run with steps left that is not waiting for a human: the process died in it."""
        return bool(snapshot.next) and not snapshot.interrupts

    def _graph_for(self, conversation: Conversation) -> CompiledStateGraph:
        graph = self._graphs.get(conversation.mode)
        if graph is None:
            raise ModeUnavailable(conversation.mode.value)
        return graph

    def _load(self, conversation_id: str) -> Conversation:
        conversation = self._conversations.get(conversation_id)
        if conversation is None:
            raise ConversationNotFound(conversation_id)
        return conversation

    def _resume_if_decided(self, conversation: Conversation, deadline: datetime) -> Any:
        """The graph's snapshot, after resuming a pause whose request is no longer pending.

        Safe to repeat: the resume answer comes from the ledger and its `execute` is idempotent.
        """
        graph = self._graph_for(conversation)
        snapshot = graph.get_state(_config(conversation.id))
        if snapshot.interrupts:
            request = self._ledger.get(snapshot.interrupts[0].value["request_id"])
            if request is not None and request.status != RefundStatus.PENDING:
                self._continue(conversation, request, deadline)
                snapshot = graph.get_state(_config(conversation.id))
        return snapshot

    @contextmanager
    def _run_lease(self, conversation_id: str) -> Iterator[datetime | None]:
        """Try to take the right to run this conversation's graph.

        Yields the request's deadline when the lease was taken, and None when it was not. One
        request can run the graph more than once under the lease (finish a cut run, resume a
        decided pause, then the new message), so the deadline is set here, once, and every run
        under the lease stops at it: the lease covers the whole request, not each run. A run
        that starts after it ends at once with the apology.

        A fresh owner per request, and only the owner gives the lease back, so a request whose
        lease ran out cannot free the one that took over. When the request has run the graph (at
        least once, even if a run raised), the traces are sent once, after the lease is given back.
        """
        owner = uuid4().hex
        held = self._conversations.acquire_run(conversation_id, owner, RUN_LEASE)
        deadline = self._clock() + timedelta(seconds=self._settings.run_deadline_seconds)
        request = _Request()
        token = _current_request.set(request)
        try:
            yield deadline if held else None
        finally:
            _current_request.reset(token)
            try:
                if held:
                    self._conversations.release_run(conversation_id, owner)
            finally:
                if request.ran_graph:
                    # Once per request, after the lease is back (a conversation must not stay
                    # locked while Langfuse is slow), and also when a run raised: that trace is the
                    # one to read. The container can stop between two visits, and what is still
                    # queued then is lost. A failure to send is logged and swallowed
                    # (`Tracing.flush`); with tracing off it is a no-op. `docs/observability.md`
                    # says how long it can block.
                    self._tracing.flush()

    def _settle(self, conversation: Conversation, deadline: datetime) -> Any:
        """The snapshot after mending what a dead process left. Call it holding the lease."""
        snapshot = self._resume_if_decided(conversation, deadline)
        if self._was_cut(snapshot):
            # The process died during the last run. Finish it, or its half-done step (a refund
            # about to be paid, say) would be skipped by whatever comes next.
            graph = self._graph_for(conversation)
            self._run(graph, None, conversation, "resume", deadline)
            snapshot = graph.get_state(_config(conversation.id))
        return snapshot

    def _view_of(self, conversation: Conversation, snapshot: Any) -> ConversationView:
        status: ConversationStatus
        if snapshot.interrupts:
            status = "awaiting_approval"
        elif snapshot.next:
            status = "running"
        else:
            status = "active"
        return self._view(conversation, snapshot.values, status)

    def _view(
        self, conversation: Conversation, state: dict, status: ConversationStatus
    ) -> ConversationView:
        messages: list[MessageView] = []
        for message in state.get("messages", []):
            if isinstance(message, HumanMessage):
                messages.append(MessageView(role="passenger", text=message.text, articles=[]))
            elif isinstance(message, AIMessage) and message.text:
                articles = extract_articles(message.text)
                messages.append(MessageView(role="agent", text=message.text, articles=articles))
        said = sum(message.role == "passenger" for message in messages)
        pending = state.get("pending_refund")
        usage = state.get("usage", {})
        input_tokens = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)
        booking = state.get("booking")
        current = (
            Booking.model_validate(booking)
            if booking
            else build_booking(conversation.scenario_id, conversation.created_at)
        )
        live = conversation.mode is Mode.LIVE
        return ConversationView(
            id=conversation.id,
            scenario_id=conversation.scenario_id,
            mode=conversation.mode,
            status=status,
            booking=current,
            messages=messages,
            pending_refund=(
                PendingRefundView(
                    request_id=pending["request_id"], amount_cents=pending["amount_cents"]
                )
                if status == "awaiting_approval" and pending
                else None
            ),
            suggested_messages=due_suggestions(
                conversation.scenario_id,
                said,
                current.status,
                flights_listed=_flights_listed(state),
            ),
            usage=UsageView(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                # The scripted model's tokens are made up, so they cost nothing.
                cost_usd=(cost_usd(input_tokens, output_tokens, self._settings) if live else 0.0),
                model_ms=usage.get("model_ms", 0),
            ),
            steps=[
                self._step_view(step, live)
                for step in STEPS.validate_python(state.get("steps", []))
            ],
        )

    def _step_view(self, step: Any, live: bool) -> Any:
        if not isinstance(step, ModelStep):
            return step
        # As for the conversation's usage: the scripted model's tokens are made up.
        cost = cost_usd(step.input_tokens, step.output_tokens, self._settings) if live else 0.0
        return ModelStepView(**step.model_dump(), cost_usd=cost)


def _filled(secret: Any) -> str | None:
    value = secret.get_secret_value().strip() if secret is not None else ""
    return value or None


def build_service(settings: Settings) -> ConversationService:
    """The service on the PostgreSQL in `settings`. It makes no tables: run the bootstrap first.

    In `scripted` mode it has one graph, with the scripted model and the database's own embedder
    (the rule search reports a mismatch on the first question). In `live` mode it has two: the real
    model, which searches the rules with the live embedder (so the service refuses to start unless
    the database was bootstrapped with it), and the scripted one, for the conversations the limits
    send to the script and those made earlier in `scripted` mode. That one searches the rules by
    keyword in memory, so it makes no OpenAI call. The `LimitGuard` is shared by the service and
    the live graph, which tells it when the credit is over.
    """
    if settings.database_url is None:
        raise ValueError("DATABASE_URL is not set; the service keeps everything in PostgreSQL")
    check_time_budget(settings)
    live = settings.mode is Mode.LIVE
    if live and not (
        settings.openai_api_key and settings.openai_api_key.get_secret_value().strip()
    ):
        raise ValueError("LAYOVER_MODE=live needs the OPENAI_API_KEY environment variable")
    pool = create_pool(settings.database_url.get_secret_value())
    try:
        ledger = PostgresRefundLedger(pool)

        def clock() -> datetime:
            return datetime.now(UTC)  # the one place that reads the real time

        store = RuleStore(pool)
        embedder = build_embedder(settings)
        if live:
            require_rules_of(store, embedder.name)
        vector_retriever = VectorRetriever(store, embedder)
        checkpointer = PostgresSaver(pool)
        conversations = ConversationStore(pool)
        guard = LimitGuard(conversations, DemoLimits.from_settings(settings), clock)

        def graph_with(
            model: BaseChatModel, retriever: Retriever, **extra: Callable[[], None]
        ) -> CompiledStateGraph:
            deps = Deps(
                model=model,
                retriever=retriever,
                ledger=ledger,
                clock=clock,
                approval_limit_cents=settings.refund_approval_limit_cents,
                flights=alternative_flights,
                **extra,
            )
            return build_graph(deps, checkpointer)

        # In `live` mode the scripted graph searches the rules by keyword, in memory
        # (`StaticRetriever`): the scripts make no OpenAI call, and a search that embeds the
        # question would fail exactly when the credit is gone and the script is all that is left.
        # In `scripted` mode the database's own embedder (the hashing one) searches, as before.
        scripted_retriever = StaticRetriever(SAMPLE_RULES) if live else vector_retriever
        graphs = {
            Mode.SCRIPTED: graph_with(
                ScriptedChatModel(scripts=SCENARIO_SCRIPTS), scripted_retriever
            )
        }
        if live:
            graphs[Mode.LIVE] = graph_with(
                build_chat_model(settings),
                vector_retriever,
                on_quota_exhausted=guard.live_exhausted,
            )
        # After every check that can refuse the start: a refused start must not leave a Langfuse
        # client behind with traces to flush.
        tracing = build_tracing(settings)
        return ConversationService(
            graphs=graphs,
            conversations=conversations,
            ledger=ledger,
            clock=clock,
            settings=settings,
            on_close=pool.close,
            tracing=tracing,
            guard=guard,
        )
    except Exception:
        pool.close()
        raise
