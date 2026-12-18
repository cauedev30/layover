"""The terminal demo: one scenario played from the first passenger line to the end.

    python -m layover.agent.demo --scenario delay-5h [--decision approve|reject] [--steps]
    python scripts/com_chaves.py uv run python -m layover.agent.demo --scenario delay-5h --live
        [--say "first passenger line" --say "second line" ...]

By default it needs no API key, no database and no network: the model is the scripted fake, the
checkpointer and the refund ledger live in memory. It prints the conversation, each tool call and
its result, and, when a refund waits for a human, the pause, the human's decision and the resume.

`--live` plays the scenario through the real service instead, the one the web app uses: the real
model, the rules searched in PostgreSQL, the run deadline, and one Langfuse session per run when
the Langfuse keys are set. It needs DATABASE_URL and OPENAI_API_KEY, and spends a fraction of a
cent. `--say` replaces the scenario's suggested lines with your own (prompt tuning, task 7.2).

`--steps` also prints what the nodes did in each run, one line per step (the records the
"Bastidores" panel draws): `[turn] kind  details`.
"""

import argparse
import io
import sys
import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from layover.agent.graph import build_graph, run_graph
from layover.agent.scripted import Step as ScriptStep
from layover.agent.scripted_deps import scripted_deps
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.agent.steps import (
    STEPS,
    ApprovalStep,
    ModelStep,
    PolicyStep,
    RefundStep,
    Step,
    ToolStep,
)
from layover.agent.tools import (
    DENIAL_TEXT,
    FLIGHTS_OFFERED,
    NO_REASON_GIVEN,
    REFUND_DENIED,
    REFUND_EXECUTED,
    REFUND_FAILED,
    REFUND_REJECTED,
    format_brl,
)
from layover.bootstrap import bootstrap
from layover.config import Mode, Settings, get_settings
from layover.domain.models import BookingStatus
from layover.domain.refunds import InMemoryRefundLedger, RefundRequest
from layover.domain.scenarios import build_booking, due_suggestions, list_scenarios
from layover.rag.types import Retriever
from layover.service import (
    ConversationService,
    ConversationView,
    ModelStepView,
    approval_wait_seconds,
    build_service,
)
from layover.storage.db import create_pool

APPROVE = "approve"
REJECT = "reject"
_HUMAN_NOTES = {
    APPROVE: "Atraso comprovado nos registros do voo.",
    REJECT: "Os dados do titular do cartão não conferem com os da reserva.",
}
_WIDTH = 96
_MAX_RESULT_CHARS = 300


@dataclass(frozen=True)
class Outcome:
    """How a played scenario ended: the final state, the ledger and whether it paused."""

    state: dict
    ledger: InMemoryRefundLedger
    paused: bool


def _wrap(label: str, text: str) -> list[str]:
    """`text` under `label`, wrapped, keeping the line breaks the text already has."""
    indent = " " * (len(label) + 1)
    lines: list[str] = []
    for position, paragraph in enumerate(text.split("\n")):
        first = f"{label} " if position == 0 else indent
        lines.extend(
            textwrap.wrap(paragraph, _WIDTH, initial_indent=first, subsequent_indent=indent)
            or [first.rstrip()]
        )
    return lines


def _shorten(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= _MAX_RESULT_CHARS:
        return flat
    return flat[:_MAX_RESULT_CHARS].rsplit(" ", 1)[0] + " ..."


def _describe(message: BaseMessage) -> list[str]:
    if isinstance(message, AIMessage):
        lines: list[str] = []
        if message.content:
            lines += _wrap("Agente:", message.text)
        for tool_call in message.tool_calls:
            args = ", ".join(f"{key}={value!r}" for key, value in tool_call["args"].items())
            lines += _wrap("  -> ferramenta:", f"{tool_call['name']}({args})")
        return lines
    if isinstance(message, ToolMessage):
        return _wrap("  <- resultado:", _shorten(message.text))
    return []


def _pause_lines(request: RefundRequest, limit_cents: int) -> list[str]:
    return [
        "",
        "=== PAUSA: o reembolso espera um atendente ===",
        f"Pedido {request.id[:8]}: {format_brl(request.amount_cents)} para a reserva "
        f"{request.booking_code} ({request.article}).",
        f"O valor passa do limite de aprovação automática ({format_brl(limit_cents)}).",
        "O grafo parou e guardou seu estado. Nada foi pago.",
    ]


def _args_text(args: dict) -> str:
    return " ".join(
        f"{key}={value!r}" if not isinstance(value, str) else f'{key}="{value}"'
        for key, value in args.items()
    )


def format_step(step: Step | ModelStepView) -> str:
    """One step as a compact line: `  [turn] kind  details`."""
    head = f"  [{step.turn}] "
    if isinstance(step, ModelStep):
        parts = [f"model {step.input_tokens} in / {step.output_tokens} out"]
        if isinstance(step, ModelStepView):
            parts.append(f"US$ {step.cost_usd:.5f}")
        parts.append(f"{step.duration_ms / 1000:.1f} s")
        if step.tool_calls:
            parts.append("→ " + ", ".join(step.tool_calls))
        if step.limited:
            parts.append("(turn limit or deadline)")
        return head + "  ".join(parts)
    if isinstance(step, ToolStep):
        parts = [f"tool {step.tool} {'ok' if step.ok else 'refused'}"]
        if step.args:
            parts.append(_args_text(step.args))
        if not step.ok:
            parts.append(_shorten(step.result))
        elif step.passages is not None:
            articles = [f"Art. {p.article}" if p.article else p.heading for p in step.passages]
            parts.append("→ " + (", ".join(articles) or "no passages"))
        return head + "  ".join(parts)
    if isinstance(step, PolicyStep):
        parts = [f"policy {step.outcome}"]
        if step.denial is not None:
            parts.append(str(step.denial))
        if step.amount_cents is not None:
            parts.append(format_brl(step.amount_cents))
        if step.article is not None:
            parts.append(step.article)
        if step.outcome in ("auto", "needs_approval"):
            parts.append(f"limit {format_brl(step.approval_limit_cents)}")
        return head + "  ".join(parts)
    if isinstance(step, ApprovalStep):
        parts = [f"approval {'approved' if step.approved else 'rejected'}"]
        if step.waited_seconds is not None:
            parts.append(f"waited {step.waited_seconds:.0f} s")
        if step.note:
            parts.append(f'"{step.note}"')
        return head + "  ".join(parts)
    return head + f"refund {step.outcome}  {format_brl(step.amount_cents)}"


def play(
    scenario_id: str,
    *,
    decision: str,
    now: datetime,
    emit: Callable[[str], None],
    approval_limit_cents: int,
    scripts: dict[str, list[ScriptStep]] = SCENARIO_SCRIPTS,
    retriever: Retriever | None = None,
    show_steps: bool = False,
) -> Outcome:
    """Play the scenario's passenger lines against the graph, printing through `emit`.

    `now` is the one moment the whole run lives in (booking dates, clock, ledger). A refund above
    `approval_limit_cents` pauses; the function then records the human's `decision` in the ledger
    and resumes, as the real service will. `retriever` defaults to the fixed sample rules; pass a
    `VectorRetriever` to read the rules from the database. `show_steps` also prints the steps each
    run recorded.
    """
    scenario = next(s for s in list_scenarios() if s.id == scenario_id)
    booking = build_booking(scenario_id, now)
    ledger = InMemoryRefundLedger()
    deps = scripted_deps(
        now=now,
        ledger=ledger,
        approval_limit_cents=approval_limit_cents,
        scripts=scripts,
        retriever=retriever,
    )
    graph = build_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": f"demo-{scenario_id}"}}

    emit(f"Cenário: {scenario.title} (reserva {booking.code}, {booking.passenger_name})")
    limit_text = format_brl(approval_limit_cents)
    emit(f"Modelo: roteiro fixo, sem chave de API. Limite sem aprovação: {limit_text}.")

    shown = 0
    paused = False
    state: dict = {}

    def show_new(state: dict, already_shown: int) -> int:
        """Print the messages added since the last call; return how many exist now."""
        for message in state["messages"][already_shown:]:
            for text in _describe(message):
                emit(text)
        return len(state["messages"])

    steps_shown = 0

    def show_new_steps(state: dict) -> None:
        """Print the steps recorded since the last call (only with `show_steps`)."""
        nonlocal steps_shown
        if show_steps:
            for step in STEPS.validate_python(state["steps"][steps_shown:]):
                emit(format_step(step))
        steps_shown = len(state["steps"])

    for position, line in enumerate(scenario.suggested_messages):
        # As in the web app: a line whose moment has not come is not said (after a rejected
        # refund there is no "Ainda não caiu, pode pagar de novo?").
        if position > 0 and not _offered(scenario_id, position, state):
            continue
        emit("")
        for text in _wrap("Passageiro:", line):
            emit(text)
        graph_input: dict = {"messages": [HumanMessage(content=line)]}
        if position == 0:
            graph_input["booking"] = booking.model_dump(mode="json")
        state = run_graph(graph, graph_input, config)
        shown = show_new(state, shown)
        show_new_steps(state)
        if "__interrupt__" in state:
            paused = True
            request = ledger.get(state["__interrupt__"][0].value["request_id"])
            for text in _pause_lines(request, approval_limit_cents):
                emit(text)
            approved = decision == APPROVE
            note = _HUMAN_NOTES[decision]
            decided = ledger.decide(request.id, approved, note, now)
            emit(f"Atendente: {'APROVOU' if approved else 'REJEITOU'} ({note})")
            emit("=== RETOMADA: o grafo continua de onde parou ===")
            answer = {
                "approved": approved,
                "note": note,
                "waited_seconds": approval_wait_seconds(decided),
            }
            state = run_graph(graph, Command(resume=answer), config)
            shown = show_new(state, shown)
            show_new_steps(state)

    emit("")
    emit("=== FIM ===")
    emit(f"Reserva {booking.code}: {state['booking']['status']}.")
    for request in ledger.list():
        emit(f"Pedido {request.id[:8]}: {format_brl(request.amount_cents)}, {request.status}.")
    if not ledger.list():
        emit("Nenhum pedido de reembolso foi aberto.")
    return Outcome(state=state, ledger=ledger, paused=paused)


def _offered(scenario_id: str, said: int, state: dict) -> bool:
    """Whether the passenger's next line is on offer after `said` lines, from the graph's state."""
    status = BookingStatus(state["booking"]["status"])
    flights_listed = any(
        isinstance(message, ToolMessage) and message.text.startswith(FLIGHTS_OFFERED)
        for message in state["messages"]
    )
    return bool(due_suggestions(scenario_id, said, status, flights_listed=flights_listed))


def _call_lines(call: str, args: dict, result: str | None) -> list[str]:
    shown = ", ".join(f"{key}={value!r}" for key, value in args.items())
    lines = _wrap("  -> ferramenta:", f"{call}({shown})")
    if result is not None:
        lines += _wrap("  <- resultado:", _shorten(result))
    return lines


def _step_lines(step: Step | ModelStepView) -> list[str]:
    """The tool call and its result, as the default `--live` output shows them.

    A `request_refund` is not a tool step: it is a `PolicyStep` (the call), then an `ApprovalStep`
    and a `RefundStep` (the result). The lines are rebuilt from the step's data, so they say what
    the call and the result meant, without the model's own `justification` text.
    """
    if isinstance(step, ToolStep):
        return _call_lines(step.tool, step.args, step.result)
    if isinstance(step, PolicyStep):
        args = {"booking_code": step.booking_code, "basis": step.basis}
        shown = {key: str(value) for key, value in args.items() if value is not None}
        result: str | None = None
        if step.outcome == "denied":
            reason = DENIAL_TEXT.get(step.denial, "the booking is not eligible")
            cited = f" ({step.article})" if step.article else ""
            result = f"{REFUND_DENIED}: {reason}{cited}."
        elif step.outcome == "already_paid":
            result = (
                f"{REFUND_EXECUTED}: {format_brl(step.amount_cents or 0)} was already refunded "
                f"for booking {step.booking_code}."
            )
        elif step.outcome == "invalid":
            result = "pedido inválido: argumentos ou reserva não conferem."
        return _call_lines("request_refund", shown, result)
    if isinstance(step, ApprovalStep) and not step.approved:
        return _wrap("  <- resultado:", f"{REFUND_REJECTED}: {step.note or NO_REASON_GIVEN}")
    if isinstance(step, RefundStep):
        if step.outcome == "failed":
            return _wrap("  <- resultado:", f"{REFUND_FAILED}: nothing was paid.")
        return _wrap(
            "  <- resultado:", f"{REFUND_EXECUTED}: {format_brl(step.amount_cents)} refunded."
        )
    return []


def play_live(
    service: ConversationService,
    scenario_id: str,
    *,
    decision: str,
    emit: Callable[[str], None],
    approval_limit_cents: int,
    lines: Sequence[str] | None = None,
    show_steps: bool = False,
) -> ConversationView:
    """Play the scenario through the real service, printing through `emit`; return the last view.

    `lines` replaces the scenario's suggested passenger lines. When a refund waits for a human, the
    human's `decision` goes through `service.decide`, which resumes the conversation, as in the web
    app. The conversation id is also its Langfuse session id. Everything printed comes from the
    view the service returns: the agent's messages and the tool calls (from its steps). Of each run
    the tool calls print first and then the agent's words, since the view does not say which came
    first. `show_steps` also prints every step.
    """
    view = service.start(scenario_id, None)
    scenario = next(s for s in list_scenarios() if s.id == scenario_id)
    booking = view.booking
    emit(f"Cenário: {scenario.title} (reserva {booking.code}, {booking.passenger_name})")
    emit(f"Conversa e sessão no Langfuse: {view.id}")

    messages_shown = 0
    steps_shown = 0

    def show_new() -> None:
        nonlocal messages_shown, steps_shown
        for step in view.steps[steps_shown:]:
            for text in _step_lines(step):
                emit(text)
        for message in view.messages[messages_shown:]:
            if message.role == "agent":
                for text in _wrap("Agente:", message.text):
                    emit(text)
        if show_steps:
            for step in view.steps[steps_shown:]:
                emit(format_step(step))
        messages_shown = len(view.messages)
        steps_shown = len(view.steps)

    for line in scenario.suggested_messages if lines is None else lines:
        emit("")
        for text in _wrap("Passageiro:", line):
            emit(text)
        view = service.send(view.id, line)
        show_new()
        if view.pending_refund is not None:
            emit("")
            emit("=== PAUSA: o reembolso espera um atendente ===")
            emit(
                f"Pedido {view.pending_refund.request_id[:8]}: "
                f"{format_brl(view.pending_refund.amount_cents)}, acima do limite de aprovação "
                f"automática ({format_brl(approval_limit_cents)}). Nada foi pago."
            )
            approved = decision == APPROVE
            note = _HUMAN_NOTES[decision]
            emit(f"Atendente: {'APROVOU' if approved else 'REJEITOU'} ({note})")
            service.decide(view.pending_refund.request_id, approved, note)
            emit("=== RETOMADA: o grafo continua de onde parou ===")
            view = service.get(view.id)
            show_new()

    emit("")
    emit("=== FIM ===")
    emit(f"Reserva {view.booking.code}: {view.booking.status}. Conversa: {view.status}.")
    last = next((m for m in reversed(view.messages) if m.role == "agent"), None)
    cited = ", ".join(last.articles) if last and last.articles else "nenhum"
    emit(f"Artigos citados na última resposta do agente: {cited}.")
    usage = view.usage
    emit(
        f"Uso: {usage.input_tokens} tokens de entrada, {usage.output_tokens} de saída, "
        f"US$ {usage.cost_usd:.6f}, {usage.model_ms / 1000:.1f} s no modelo."
    )
    return view


def _load_rules(settings: Settings) -> None:
    """Load the rules with the real embedder; later runs find them loaded and skip it."""
    if settings.database_url is None:  # build_service has refused this already
        raise RuntimeError("DATABASE_URL is not set")
    pool = create_pool(settings.database_url.get_secret_value())
    try:
        bootstrap(pool, settings)
    finally:
        pool.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m layover.agent.demo",
        description="Plays one demo scenario in the terminal (scripted model, or the real one).",
    )
    parser.add_argument(
        "--scenario", required=True, choices=[s.id for s in list_scenarios()], help="the case"
    )
    parser.add_argument(
        "--decision",
        choices=[APPROVE, REJECT],
        default=APPROVE,
        help="what the human does when a refund waits for approval (default: approve)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="the real model through the real service (needs DATABASE_URL and OPENAI_API_KEY)",
    )
    parser.add_argument(
        "--say",
        action="append",
        metavar="TEXT",
        help="a passenger line instead of the scenario's own; repeat it for more (needs --live)",
    )
    parser.add_argument(
        "--steps",
        action="store_true",
        help="also print what each node did in every run, one line per step",
    )
    args = parser.parse_args(argv)
    if args.say and not args.live:
        parser.error("--say needs --live: the scripted model only knows the scenario's own lines")
    # Accents break on a Windows console or pipe otherwise.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.live:
        settings = Settings(mode=Mode.LIVE)
        try:
            # Its ValueErrors are the missing configuration (DATABASE_URL, OPENAI_API_KEY), raised
            # before any network; errors from the database or OpenAI later are not caught here.
            service = build_service(settings)
        except ValueError as error:
            print(f"--live não pode rodar: {error}", file=sys.stderr)
            return 2
        try:
            _load_rules(settings)
            print(f"Modelo: {settings.chat_model} (real), pelo serviço da tela.")
            play_live(
                service,
                args.scenario,
                decision=args.decision,
                emit=print,
                approval_limit_cents=settings.refund_approval_limit_cents,
                lines=args.say,
                show_steps=args.steps,
            )
        finally:
            service.close()
        return 0
    play(
        args.scenario,
        decision=args.decision,
        now=datetime.now(UTC),
        emit=print,
        approval_limit_cents=get_settings().refund_approval_limit_cents,
        show_steps=args.steps,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
