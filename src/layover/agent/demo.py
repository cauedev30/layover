"""The terminal demo: one scenario played from the first passenger line to the end.

    python -m layover.agent.demo --scenario delay-5h [--decision approve|reject]

It needs no API key, no database and no network: the model is the scripted fake, the checkpointer
and the refund ledger live in memory. It prints the conversation, each tool call and its result,
and, when a refund waits for a human, the pause, the human's decision and the resume.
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

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.scripted import ScriptedChatModel, Step
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.agent.tools import format_brl
from layover.config import get_settings
from layover.domain.refunds import InMemoryRefundLedger, RefundRequest
from layover.domain.scenarios import alternative_flights, build_booking, list_scenarios
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.types import Retriever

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


def play(
    scenario_id: str,
    *,
    decision: str,
    now: datetime,
    emit: Callable[[str], None],
    approval_limit_cents: int,
    scripts: dict[str, list[Step]] = SCENARIO_SCRIPTS,
    retriever: Retriever | None = None,
) -> Outcome:
    """Play the scenario's passenger lines against the graph, printing through `emit`.

    `now` is the one moment the whole run lives in (booking dates, clock, ledger). A refund above
    `approval_limit_cents` pauses; the function then records the human's `decision` in the ledger
    and resumes, as the real service will. `retriever` defaults to the fixed sample rules; pass a
    `VectorRetriever` to read the rules from the database.
    """
    scenario = next(s for s in list_scenarios() if s.id == scenario_id)
    booking = build_booking(scenario_id, now)
    ledger = InMemoryRefundLedger()
    deps = Deps(
        model=ScriptedChatModel(scripts=scripts),
        retriever=StaticRetriever(SAMPLE_RULES) if retriever is None else retriever,
        ledger=ledger,
        clock=lambda: now,
        approval_limit_cents=approval_limit_cents,
        flights=alternative_flights,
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

    for position, line in enumerate(scenario.suggested_messages):
        emit("")
        for text in _wrap("Passageiro:", line):
            emit(text)
        graph_input: dict = {"messages": [HumanMessage(content=line)]}
        if position == 0:
            graph_input["booking"] = booking.model_dump(mode="json")
        state = run_graph(graph, graph_input, config)
        shown = show_new(state, shown)
        if "__interrupt__" in state:
            paused = True
            request = ledger.get(state["__interrupt__"][0].value["request_id"])
            for text in _pause_lines(request, approval_limit_cents):
                emit(text)
            approved = decision == APPROVE
            note = _HUMAN_NOTES[decision]
            ledger.decide(request.id, approved, note, now)
            emit(f"Atendente: {'APROVOU' if approved else 'REJEITOU'} ({note})")
            emit("=== RETOMADA: o grafo continua de onde parou ===")
            state = run_graph(graph, Command(resume={"approved": approved, "note": note}), config)
            shown = show_new(state, shown)

    emit("")
    emit("=== FIM ===")
    emit(f"Reserva {booking.code}: {state['booking']['status']}.")
    for request in ledger.list():
        emit(f"Pedido {request.id[:8]}: {format_brl(request.amount_cents)}, {request.status}.")
    if not ledger.list():
        emit("Nenhum pedido de reembolso foi aberto.")
    return Outcome(state=state, ledger=ledger, paused=paused)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m layover.agent.demo",
        description="Plays one demo scenario in the terminal with the scripted model.",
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
    args = parser.parse_args(argv)
    # Accents break on a Windows console or pipe otherwise.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    play(
        args.scenario,
        decision=args.decision,
        now=datetime.now(UTC),
        emit=print,
        approval_limit_cents=get_settings().refund_approval_limit_cents,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
