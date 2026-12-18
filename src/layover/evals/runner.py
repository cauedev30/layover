"""Run one eval case through the real graph and record what happened.

`run_case` plays the case's passenger lines against the graph the way `layover.agent.demo.play`
does (an in-memory checkpointer, every call through `run_graph`) and returns a `CaseResult`. It
calls no judge: what it records is read from the system (the refund ledger, the booking, the steps
the nodes wrote) or taken from what the agent said. `layover.evals.scorers` scores the result.
"""

import time
from collections.abc import Callable
from dataclasses import replace

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ConfigDict, Field

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.nodes import SEARCH_RULES
from layover.agent.steps import STEPS, ModelStep, PolicyStep, ToolStep
from layover.citations import extract_articles
from layover.domain.models import BookingStatus
from layover.domain.refunds import RefundLedger, RefundStatus
from layover.evals.cases import Action, EvalCase, build_case_booking
from layover.rag.types import Retriever, RuleChunk

# `request_refund` is recorded as a policy step, not a tool step (see `layover.agent.steps`).
REQUEST_REFUND = "request_refund"


class CaseResult(BaseModel):
    """What one case produced. `error` is set when the case could not run to its end."""

    model_config = ConfigDict(frozen=True)

    case_id: str
    # What the conversation left in the system, read from the ledger and the booking.
    action: Action
    # The articles the answer cites, as `layover.citations.extract_articles` reads them.
    articles: list[str]
    # Everything the agent said, in order, joined by a blank line: what the passenger read.
    answer: str
    # Every rule chunk the search returned, in full, without repeats, in the order first seen: what
    # the agent read.
    retrieved: list[RuleChunk]
    # The chunks the code fetched by article number for a sentence it wrote itself (a notice, the
    # text of a paid refund) and the agent never read, without those it also searched. Kept apart so
    # faithfulness is asked only about what the agent read. Absent in results written before it.
    attached: list[RuleChunk] = Field(default_factory=list)
    # What the model read from each tool call of the conversation, in order (the `ToolMessage`
    # contents), without `search_rules`: its passages are in `retrieved`. The judge needs them
    # because the code hands facts to the agent through them (the refund's dates, the booking's
    # art. 21 choice). Absent in results written before it.
    tool_results: list[str] = Field(default_factory=list)
    # The tools the agent used, in order, one entry per call.
    tool_calls: list[str]
    input_tokens: int
    output_tokens: int
    latency_ms: int
    error: str | None


def _key(chunk: RuleChunk) -> tuple[str, str | None, str, str]:
    return (chunk.source, chunk.article, chunk.heading, chunk.text)


class _RecordingRetriever:
    """Wraps a retriever and keeps every chunk it returns, in full.

    The chunks of `search` are what the agent read (`chunks`). The ones `by_article` returns are
    what the code looked up for its own sentences (`attached`): the judge sees them, but apart,
    because the agent did not read them.
    """

    def __init__(self, inner: Retriever) -> None:
        self._inner = inner
        self.chunks: list[RuleChunk] = []
        self._fetched: list[RuleChunk] = []

    def search(self, query: str, k: int = 4) -> list[RuleChunk]:
        found = self._inner.search(query, k)
        read = {_key(chunk) for chunk in self.chunks}
        for chunk in found:
            if _key(chunk) not in read:
                read.add(_key(chunk))
                self.chunks.append(chunk)
        return found

    def by_article(self, article: str) -> RuleChunk | None:
        chunk = self._inner.by_article(article)
        if chunk is not None and _key(chunk) not in {_key(seen) for seen in self._fetched}:
            self._fetched.append(chunk)
        return chunk

    @property
    def attached(self) -> list[RuleChunk]:
        """The chunks fetched by number that the agent never searched, in first-fetched order."""
        read = {_key(chunk) for chunk in self.chunks}
        return [chunk for chunk in self._fetched if _key(chunk) not in read]


def observe_action(state: dict, ledger: RefundLedger) -> Action:
    """What the conversation left in the system, read from the ledger and the booking.

    A request still `PENDING` is a refund waiting for a human; an `EXECUTED` one was paid, and in
    the evals nobody approves, so it can only be an automatic refund. A booking `REBOOKED` is a
    rebooking. Nothing of these is `NO_ACTION`. What the model *said* is never read. Raises
    `ValueError` when more than one is true: the graph never does two things in one case.
    """
    requests = ledger.list()
    observed: list[Action] = []
    if any(request.status == RefundStatus.PENDING for request in requests):
        observed.append(Action.REFUND_PENDING_APPROVAL)
    if any(request.status == RefundStatus.EXECUTED for request in requests):
        observed.append(Action.REFUND_AUTO)
    if state.get("booking", {}).get("status") == BookingStatus.REBOOKED:
        observed.append(Action.REBOOKED)
    if len(observed) > 1:
        raise ValueError("more than one outcome in one case: " + ", ".join(observed))
    return observed[0] if observed else Action.NO_ACTION


def _said(state: dict) -> str:
    """Every non-empty text of the agent (never its tool calls), in order, blank-line separated."""
    texts = [
        message.text
        for message in state.get("messages", [])
        if isinstance(message, AIMessage) and message.text
    ]
    return "\n\n".join(texts)


def _tool_read(state: dict) -> list[str]:
    """What the model read from its tool calls, in order, without the rule searches."""
    return [
        message.text
        for message in state.get("messages", [])
        if isinstance(message, ToolMessage) and message.name != SEARCH_RULES
    ]


def _read_steps(state: dict) -> tuple[list[str], int, int]:
    """The tool names in order, and the input and output tokens summed over the model calls."""
    tool_calls: list[str] = []
    input_tokens = output_tokens = 0
    for step in STEPS.validate_python(state.get("steps", [])):
        if isinstance(step, ToolStep):
            tool_calls.append(step.tool)
        elif isinstance(step, PolicyStep):
            tool_calls.append(REQUEST_REFUND)
        elif isinstance(step, ModelStep):
            input_tokens += step.input_tokens
            output_tokens += step.output_tokens
    return tool_calls, input_tokens, output_tokens


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def run_case(
    case: EvalCase,
    make_deps: Callable[[], Deps],
    callbacks: list[BaseCallbackHandler] | None = None,
) -> CaseResult:
    """Play the case and return what happened; never raises.

    `make_deps` is called once, so each case gets a fresh ledger and the clock at `EVAL_NOW`. The
    passenger lines are sent in order, but the run stops at the pause: a refund waiting for a human
    is the outcome, and nobody approves it. Any exception becomes `error`, with what was collected
    until then. `callbacks` (Langfuse's handler, for the mirror of task 8.4) go to every graph call.
    """
    started = time.perf_counter()
    error: str | None = None
    action = Action.NO_ACTION
    state: dict = {}
    recorder: _RecordingRetriever | None = None
    try:
        deps = make_deps()
        recorder = _RecordingRetriever(deps.retriever)
        graph = build_graph(replace(deps, retriever=recorder), InMemorySaver())
        config: dict = {"configurable": {"thread_id": f"eval-{case.id}"}}
        if callbacks:
            config["callbacks"] = callbacks
        for position, line in enumerate(case.turns):
            graph_input: dict = {"messages": [HumanMessage(content=line)]}
            if position == 0:
                graph_input["booking"] = build_case_booking(case).model_dump(mode="json")
            state = run_graph(graph, graph_input, config)
            if "__interrupt__" in state:
                break
        action = observe_action(state, deps.ledger)
    except Exception as exc:
        error = _describe(exc)

    answer = _said(state)
    tool_calls: list[str] = []
    input_tokens = output_tokens = 0
    try:
        tool_calls, input_tokens, output_tokens = _read_steps(state)
    except Exception as exc:
        error = error or _describe(exc)
    return CaseResult(
        case_id=case.id,
        action=action,
        articles=extract_articles(answer),
        answer=answer,
        retrieved=[] if recorder is None else list(recorder.chunks),
        attached=[] if recorder is None else recorder.attached,
        tool_results=_tool_read(state),
        tool_calls=tool_calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=round((time.perf_counter() - started) * 1000),
        error=error,
    )
