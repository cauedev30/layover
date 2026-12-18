"""The steps each node records in the state (task 7.4), with the scripted model and no database."""

from datetime import UTC, datetime

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from layover.agent.demo import APPROVE, REJECT, play
from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.nodes import MAX_MODEL_CALLS_PER_TURN
from layover.agent.scripted import ScriptedChatModel, call, say
from layover.agent.steps import (
    MAX_PASSAGE_CHARS,
    MAX_RESULT_CHARS,
    STEPS,
    ApprovalStep,
    ModelStep,
    PolicyStep,
    RefundStep,
    ToolStep,
    current_turn,
    cut,
)
from layover.domain.refunds import InMemoryRefundLedger, RefundStatus
from layover.domain.scenarios import alternative_flights, build_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.types import RuleChunk

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
LIMIT_CENTS = 50_000


def _play(scenario_id: str, decision: str = APPROVE) -> list:
    outcome = play(
        scenario_id,
        decision=decision,
        now=NOW,
        emit=lambda _text: None,
        approval_limit_cents=LIMIT_CENTS,
    )
    return STEPS.validate_python(outcome.state["steps"])


def _shape(steps: list) -> list[tuple]:
    """Each step as (turn, kind, what it was): the tool, or the outcome, or the tools it asked."""
    shape: list[tuple] = []
    for step in steps:
        if isinstance(step, ModelStep):
            shape.append((step.turn, "model", tuple(step.tool_calls)))
        elif isinstance(step, ToolStep):
            shape.append((step.turn, "tool", step.tool))
        elif isinstance(step, (PolicyStep, RefundStep)):
            shape.append((step.turn, step.kind, step.outcome))
        else:
            shape.append((step.turn, step.kind, step.approved))
    return shape


# -- the four scenarios, in script order ------------------------------------------------------


def test_delay_5h_records_the_search_the_policy_and_after_approving_the_approval_and_refund():
    steps = _play("delay-5h")

    assert _shape(steps) == [
        (1, "model", ("get_booking",)),
        (1, "tool", "get_booking"),
        (1, "model", ("search_rules",)),
        (1, "tool", "search_rules"),
        (1, "model", ("request_refund",)),
        (1, "policy", "needs_approval"),
        (1, "approval", True),
        (1, "refund", "executed"),
        (1, "model", ()),
        (2, "model", ("request_refund",)),
        (2, "policy", "denied"),
        (2, "model", ()),
    ]
    search = steps[3]
    assert isinstance(search, ToolStep)
    assert search.ok
    assert search.passages
    assert {passage.article for passage in search.passages} >= {"21"}
    policy = steps[5]
    assert isinstance(policy, PolicyStep)
    assert (policy.booking_code, policy.basis, policy.eligible) == ("LAY001", "DELAY", True)
    assert (policy.amount_cents, policy.article, policy.approval_limit_cents) == (
        124_000,
        "Art. 21, I",
        LIMIT_CENTS,
    )
    assert policy.denial is None
    refund = steps[7]
    assert isinstance(refund, RefundStep)
    assert refund.amount_cents == 124_000
    # The second line asks to be paid again: the code refuses, by the airline's rule (no article).
    again = steps[10]
    assert isinstance(again, PolicyStep)
    assert (again.eligible, again.denial, again.article) == (False, "ALREADY_REFUNDED", None)


def test_delay_40min_records_a_denied_policy_with_the_reason_and_no_approval():
    steps = _play("delay-40min")

    assert _shape(steps) == [
        (1, "model", ("get_booking",)),
        (1, "tool", "get_booking"),
        (1, "model", ("search_rules",)),
        (1, "tool", "search_rules"),
        (1, "model", ("request_refund",)),
        (1, "policy", "denied"),
        (1, "model", ()),
        (2, "model", ("search_rules",)),
        (2, "tool", "search_rules"),
        (2, "model", ()),
    ]
    policy = steps[5]
    assert isinstance(policy, PolicyStep)
    assert policy.eligible is False
    assert policy.denial == "DELAY_NOT_OVER_4H"
    assert policy.article == "Art. 21, I"
    assert policy.amount_cents is None


def test_withdrawal_24h_records_an_automatic_policy_and_the_refund_with_no_approval():
    steps = _play("withdrawal-24h")

    assert [(step.kind, getattr(step, "outcome", None)) for step in steps] == [
        ("model", None),
        ("tool", None),
        ("model", None),
        ("tool", None),
        ("model", None),
        ("policy", "auto"),
        ("refund", "executed"),
        ("model", None),
        ("model", None),
        ("policy", "denied"),
        ("model", None),
    ]
    assert [step.turn for step in steps] == [1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2]
    assert not any(isinstance(step, ApprovalStep) for step in steps)


def test_cancelled_records_the_rebooking_tools():
    steps = _play("cancelled")

    tools = [step.tool for step in steps if isinstance(step, ToolStep)]
    assert tools == ["get_booking", "search_rules", "list_rebooking_options", "rebook"]
    others = [
        step
        for step in steps
        if isinstance(step, ToolStep) and step.tool not in ("search_rules", "get_booking")
    ]
    assert others and all(step.passages is None for step in others)
    assert not any(isinstance(step, (PolicyStep, ApprovalStep, RefundStep)) for step in steps)


def test_a_rejection_records_the_approval_as_not_approved_with_the_note_and_no_refund():
    steps = _play("delay-5h", REJECT)

    approval = next(step for step in steps if isinstance(step, ApprovalStep))
    assert approval.approved is False
    assert approval.note == "Os dados do titular do cartão não conferem com os da reserva."
    assert not any(isinstance(step, RefundStep) for step in steps)


# -- the graph, step by step ------------------------------------------------------------------


def _deps(model: ScriptedChatModel, ledger=None, retriever=None) -> Deps:
    return Deps(
        model=model,
        retriever=retriever or StaticRetriever(SAMPLE_RULES),
        ledger=ledger if ledger is not None else InMemoryRefundLedger(),
        clock=lambda: NOW,
        approval_limit_cents=LIMIT_CENTS,
        flights=alternative_flights,
    )


def _start(scenario_id: str = "delay-5h") -> dict:
    return {
        "messages": [HumanMessage(content="Preciso de ajuda.")],
        "booking": build_booking(scenario_id, NOW).model_dump(mode="json"),
    }


def _config() -> dict:
    return {"configurable": {"thread_id": "t1"}}


def _steps_of(state: dict) -> list:
    return STEPS.validate_python(state["steps"])


def _refund_script() -> list:
    return [
        call(
            "request_refund",
            booking_code="LAY001",
            basis="DELAY",
            justification="O voo atrasou.",
        ),
        say("Feito."),
    ]


def test_an_invalid_argument_records_a_tool_step_that_is_not_ok():
    model = ScriptedChatModel(scripts={"LAY001": [call("get_booking"), say("Desculpe.")]})
    graph = build_graph(_deps(model), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start(), _config()))

    tool = next(step for step in steps if isinstance(step, ToolStep))
    assert tool.ok is False
    assert tool.tool == "get_booking"
    assert tool.args == {}
    assert "booking_code" in tool.result
    assert tool.node == "tools"


def test_an_unknown_tool_and_a_refund_next_to_another_tool_are_recorded_as_not_ok():
    both = AIMessage(
        content="",
        tool_calls=[
            {"name": "get_booking", "args": {"booking_code": "LAY001"}, "id": "x"},
            {"name": "request_refund", "args": {}, "id": "y"},
        ],
    )
    unknown = call("fly_to_the_moon", booking_code="LAY001")
    model = ScriptedChatModel(scripts={"LAY001": [both, unknown, say("Certo.")]})
    graph = build_graph(_deps(model), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start(), _config()))

    tools = [step for step in steps if isinstance(step, ToolStep)]
    assert [(step.tool, step.ok) for step in tools] == [
        ("get_booking", True),
        ("request_refund", False),
        ("fly_to_the_moon", False),
    ]
    assert tools[1].args == {}
    assert "alone" in tools[1].result


def test_a_booking_that_is_not_found_is_still_a_valid_call():
    model = ScriptedChatModel(
        scripts={"LAY001": [call("get_booking", booking_code="NOPE99"), say("Certo.")]}
    )
    graph = build_graph(_deps(model), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start(), _config()))

    tool = next(step for step in steps if isinstance(step, ToolStep))
    assert tool.ok is True
    assert "not found" in tool.result


def test_the_call_limit_records_a_limited_model_step_with_no_tokens():
    script = [call("get_booking", booking_code="LAY001")] * MAX_MODEL_CALLS_PER_TURN + [say("x")]
    graph = build_graph(_deps(ScriptedChatModel(scripts={"LAY001": script})), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start(), _config()))

    models = [step for step in steps if isinstance(step, ModelStep)]
    assert [step.limited for step in models] == [False] * MAX_MODEL_CALLS_PER_TURN + [True]
    last = models[-1]
    assert (last.input_tokens, last.output_tokens, last.duration_ms) == (0, 0, 0)
    assert last.tool_calls == []


def test_broken_json_records_the_model_step_and_a_tool_step_of_the_agent_node():
    broken = AIMessage(
        content="",
        invalid_tool_calls=[
            {
                "name": "get_booking",
                "args": '{"booking_code": "LAY0',
                "id": "bad1",
                "error": "bad json",
                "type": "invalid_tool_call",
            }
        ],
    )
    model = ScriptedChatModel(scripts={"LAY001": [broken, say("Desculpe.")]})
    graph = build_graph(_deps(model), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start(), _config()))

    assert [step.kind for step in steps] == ["model", "tool", "model"]
    assert steps[0].tool_calls == ["get_booking"]
    broken_step = steps[1]
    assert isinstance(broken_step, ToolStep)
    assert (broken_step.node, broken_step.ok, broken_step.args) == ("agent", False, {})
    assert "not valid JSON" in broken_step.result


def test_a_valid_call_skipped_next_to_a_broken_one_gets_a_refused_tool_step_of_the_agent_node():
    mixed = AIMessage(
        content="",
        tool_calls=[{"name": "get_booking", "args": {"booking_code": "LAY001"}, "id": "ok1"}],
        invalid_tool_calls=[
            {
                "name": "search_rules",
                "args": '{"query": "atra',
                "id": "bad1",
                "error": "bad json",
                "type": "invalid_tool_call",
            }
        ],
    )
    model = ScriptedChatModel(scripts={"LAY001": [mixed, say("Desculpe.")]})
    graph = build_graph(_deps(model), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start(), _config()))

    assert [step.kind for step in steps] == ["model", "tool", "tool", "model"]
    assert steps[0].tool_calls == ["get_booking", "search_rules"]
    broken, skipped = steps[1], steps[2]
    assert isinstance(broken, ToolStep) and isinstance(skipped, ToolStep)
    assert (broken.tool, broken.node, broken.ok, broken.args) == (
        "search_rules",
        "agent",
        False,
        {},
    )
    assert "not valid JSON" in broken.result
    assert (skipped.tool, skipped.node, skipped.ok) == ("get_booking", "agent", False)
    assert skipped.args == {"booking_code": "LAY001"}
    assert skipped.result.startswith("Not run")


def test_the_model_step_carries_the_tokens_the_model_reported():
    reply = AIMessage(content="Oi.")
    reply.usage_metadata = {"input_tokens": 812, "output_tokens": 64, "total_tokens": 876}

    class Reporting(ScriptedChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            result = super()._generate(messages, stop, run_manager, **kwargs)
            result.generations[0].message.usage_metadata = reply.usage_metadata
            return result

    model = Reporting(scripts={"LAY001": [say("Oi.")]})
    graph = build_graph(_deps(model), InMemorySaver())

    state = run_graph(graph, _start(), _config())

    (step,) = _steps_of(state)
    assert (step.input_tokens, step.output_tokens) == (812, 64)
    assert step.duration_ms == state["usage"]["model_ms"]


def test_a_long_result_and_a_long_passage_are_cut():
    long_text = "Art. 21. " + "palavra " * 500
    chunk = RuleChunk(source="t", article="21", heading="Art. 21", text=long_text, score=0.0)

    class Retriever:
        def search(self, query: str, k: int = 4) -> list[RuleChunk]:
            return [chunk]

        def by_article(self, article: str) -> RuleChunk | None:
            return None

    model = ScriptedChatModel(
        scripts={"LAY001": [call("search_rules", query="atraso"), say("Certo.")]}
    )
    graph = build_graph(_deps(model, retriever=Retriever()), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start(), _config()))

    tool = next(step for step in steps if isinstance(step, ToolStep))
    assert len(tool.result) == MAX_RESULT_CHARS and tool.result.endswith("…")
    assert tool.passages is not None
    (passage,) = tool.passages
    assert len(passage.text) == MAX_PASSAGE_CHARS and passage.text.endswith("…")
    assert (passage.article, passage.heading) == ("21", "Art. 21")


def test_the_get_booking_step_carries_the_art_21_passage_the_code_fetched():
    model = ScriptedChatModel(
        scripts={"LAY002": [call("get_booking", booking_code="LAY002"), say("Certo.")]}
    )
    graph = build_graph(_deps(model), InMemorySaver())

    steps = _steps_of(run_graph(graph, _start("cancelled"), _config()))

    tool = next(step for step in steps if isinstance(step, ToolStep))
    assert tool.tool == "get_booking" and tool.ok is True
    assert "Under Art. 21, II of Resolution 400" in tool.result
    assert tool.passages is not None
    assert [passage.article for passage in tool.passages] == ["21"]


def test_cut_leaves_a_short_text_alone_and_is_idempotent():
    assert cut("curto", 10) == "curto"
    assert cut("a" * 10, 10) == "a" * 10
    once = cut("a" * 50, 10)
    assert once == "a" * 9 + "…"
    assert cut(once, 10) == once


def test_current_turn_counts_the_passengers_messages():
    messages = [HumanMessage(content="a"), AIMessage(content="b"), HumanMessage(content="c")]
    assert current_turn({"messages": messages}) == 2  # type: ignore[typeddict-item]


def test_a_search_that_finds_nothing_is_ok_with_no_passages_and_one_that_fails_has_none():
    class Empty:
        def search(self, query: str, k: int = 4) -> list[RuleChunk]:
            return []

        def by_article(self, article: str) -> RuleChunk | None:
            return None

    class Broken:
        def search(self, query: str, k: int = 4) -> list[RuleChunk]:
            raise RuntimeError("database went away")

        def by_article(self, article: str) -> RuleChunk | None:
            raise RuntimeError("database went away")

    for retriever, expected in ((Empty(), []), (Broken(), None)):
        model = ScriptedChatModel(
            scripts={"LAY001": [call("search_rules", query="atraso"), say("Certo.")]}
        )
        graph = build_graph(_deps(model, retriever=retriever), InMemorySaver())
        state = run_graph(graph, _start(), {"configurable": {"thread_id": str(expected)}})
        tool = next(step for step in _steps_of(state) if isinstance(step, ToolStep))
        assert tool.ok is True
        assert tool.passages == expected


class PayThenCrashLedger(InMemoryRefundLedger):
    """Pays, then dies before anything is saved: a process killed right after `execute`."""

    def __init__(self) -> None:
        super().__init__()
        self.crash_next = True

    def execute(self, request_id: str, now: datetime) -> bool:
        result = super().execute(request_id, now)
        if result and self.crash_next:
            self.crash_next = False
            raise RuntimeError("process died after paying")
        return result


# -- the policy steps -------------------------------------------------------------------------


def _policy(state: dict) -> PolicyStep:
    return next(step for step in _steps_of(state) if isinstance(step, PolicyStep))


def test_an_invalid_refund_request_records_an_invalid_policy_step():
    script = [call("request_refund", booking_code="LAY001", basis="BOGUS", justification="x")]
    model = ScriptedChatModel(scripts={"LAY001": [*script, say("Desculpe.")]})
    graph = build_graph(_deps(model), InMemorySaver())

    policy = _policy(run_graph(graph, _start(), _config()))

    assert policy.outcome == "invalid"
    assert policy.booking_code == "LAY001"
    assert (policy.basis, policy.eligible, policy.denial) == (None, None, None)
    assert (policy.amount_cents, policy.article) == (None, None)
    assert policy.approval_limit_cents == LIMIT_CENTS


def test_a_refund_request_for_an_unknown_booking_records_an_invalid_policy_step():
    script = [call("request_refund", booking_code="NOPE99", basis="DELAY", justification="x")]
    model = ScriptedChatModel(scripts={"LAY001": [*script, say("Desculpe.")]})
    graph = build_graph(_deps(model), InMemorySaver())

    policy = _policy(run_graph(graph, _start(), _config()))

    assert (policy.outcome, policy.booking_code, policy.basis) == ("invalid", "NOPE99", "DELAY")
    assert policy.eligible is None


def test_a_request_after_a_payment_the_state_missed_records_already_paid_with_the_amount():
    ledger = PayThenCrashLedger()
    refund = call("request_refund", booking_code="LAY003", basis="WITHDRAWAL", justification="x")
    model = ScriptedChatModel(scripts={"LAY003": [refund, refund, say("Já foi pago.")]})
    graph = build_graph(_deps(model, ledger), InMemorySaver())
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, _start("withdrawal-24h"), _config())

    state = run_graph(graph, {"messages": [HumanMessage(content="E o reembolso?")]}, _config())

    policies = [step for step in _steps_of(state) if isinstance(step, PolicyStep)]
    assert [step.outcome for step in policies] == ["auto", "already_paid"]
    paid = policies[1]
    assert (paid.amount_cents, paid.booking_code, paid.basis) == (38_000, "LAY003", "WITHDRAWAL")
    assert (paid.eligible, paid.denial, paid.article) == (None, None, None)
    assert paid.turn == 2


# -- the approval and the resume trap ---------------------------------------------------------


def _pause(ledger: InMemoryRefundLedger | None = None):
    ledger = ledger if ledger is not None else InMemoryRefundLedger()
    model = ScriptedChatModel(scripts={"LAY001": _refund_script()})
    graph = build_graph(_deps(model, ledger), InMemorySaver())
    run_graph(graph, _start(), _config())
    (request,) = ledger.list(RefundStatus.PENDING)
    return graph, ledger, request


def test_the_pause_records_no_step_and_the_resume_records_the_approval_with_the_wait():
    graph, ledger, request = _pause()

    paused = graph.get_state(_config()).values["steps"]
    assert [step["kind"] for step in paused] == ["model", "policy"]

    ledger.decide(request.id, True, "Atraso comprovado.", NOW)
    answer = {"approved": True, "note": "Atraso comprovado.", "waited_seconds": 42.5}
    state = run_graph(graph, Command(resume=answer), _config())

    approvals = [step for step in _steps_of(state) if isinstance(step, ApprovalStep)]
    assert len(approvals) == 1
    assert (approvals[0].approved, approvals[0].note, approvals[0].waited_seconds) == (
        True,
        "Atraso comprovado.",
        42.5,
    )
    assert approvals[0].turn == 1  # the resume stays in the turn of the pause


def test_a_resume_without_waited_seconds_or_note_records_none():
    graph, ledger, request = _pause()
    ledger.decide(request.id, False, "", NOW)

    state = run_graph(graph, Command(resume={"approved": False, "note": None}), _config())

    approval = next(step for step in _steps_of(state) if isinstance(step, ApprovalStep))
    assert (approval.approved, approval.note, approval.waited_seconds) == (False, None, None)
    # What the model reads keeps its fallback; the step keeps what was given.
    assert "no reason given" in state["messages"][-2].content


def test_resuming_again_after_a_crash_in_the_refund_records_one_approval_and_one_refund():
    graph, ledger, request = _pause(PayThenCrashLedger())
    ledger.decide(request.id, True, "ok", NOW)
    with pytest.raises(RuntimeError, match="died after paying"):
        run_graph(graph, Command(resume={"approved": True, "note": "ok"}), _config())

    # The service would resume the cut run with no input; and a repeated `decide` would resume
    # with the answer again. Neither may write the approval a second time.
    state = run_graph(graph, None, _config())

    steps = _steps_of(state)
    assert [step.kind for step in steps].count("approval") == 1
    refunds = [step for step in steps if isinstance(step, RefundStep)]
    assert [step.outcome for step in refunds] == ["replayed"]
    assert refunds[0].amount_cents == 124_000


def test_resuming_twice_records_one_approval_and_one_refund():
    graph, ledger, request = _pause()
    ledger.decide(request.id, True, "ok", NOW)
    answer = {"approved": True, "note": "ok"}
    first = run_graph(graph, Command(resume=answer), _config())
    assert [step["kind"] for step in first["steps"]].count("approval") == 1

    # Nothing is paused any more: a second resume must not add a thing.
    second = run_graph(graph, Command(resume=answer), _config())

    kinds = [step["kind"] for step in second["steps"]]
    assert kinds.count("approval") == 1
    assert kinds.count("refund") == 1
    assert second["steps"] == first["steps"]


def test_the_refund_step_records_executed_and_failed():
    graph, ledger, request = _pause()
    ledger.decide(request.id, True, "ok", NOW)
    state = run_graph(graph, Command(resume={"approved": True, "note": "ok"}), _config())
    refund = next(step for step in _steps_of(state) if isinstance(step, RefundStep))
    assert (refund.outcome, refund.amount_cents) == ("executed", 124_000)

    # Approved in the resume, but the ledger still says pending: nothing is paid.
    graph, ledger, _request = _pause()
    state = run_graph(graph, Command(resume={"approved": True, "note": "ok"}), _config())
    refund = next(step for step in _steps_of(state) if isinstance(step, RefundStep))
    assert (refund.outcome, refund.amount_cents) == ("failed", 124_000)
