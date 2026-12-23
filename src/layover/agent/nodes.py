"""The five nodes of the graph, and the functions that route between them.

The model proposes (`agent`), the code verifies (`check_refund`), a human approves
(`human_approval`). Only `check_refund` records a request and only `execute_refund` refunds.

`human_approval` does nothing but pause: when the graph resumes, LangGraph runs the pausing node
again from its first line, so any side effect before `interrupt()` would happen twice.
"""

import logging
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import get_callback_manager_for_config
from langgraph.graph import END
from langgraph.types import interrupt
from pydantic import BaseModel, ValidationError

from layover.agent.deps import Deps
from layover.agent.models import is_quota_exhausted
from layover.agent.prompts import build_system_prompt
from layover.agent.state import AgentState
from layover.agent.steps import (
    ApprovalStep,
    ModelStep,
    Passage,
    PolicyOutcome,
    PolicyStep,
    RefundOutcome,
    RefundStep,
    ToolStep,
    current_turn,
    dump,
    elapsed_ms,
)
from layover.agent.tools import (
    DENIAL_TEXT,
    FLIGHTS_OFFERED,
    HANDLERS,
    NO_REASON_GIVEN,
    REBOOKED,
    REFUND_DENIED,
    REFUND_EXECUTED,
    REFUND_FAILED,
    REFUND_REJECTED,
    TOOL_SCHEMAS,
    RequestRefundArgs,
    booking_for,
    for_the_model,
    format_brl,
    not_found,
    notice_passages,
    refund_was_refused,
)
from layover.citations import extract_articles
from layover.domain.models import Booking, BookingStatus
from layover.domain.policy import (
    ART_DISRUPTION,
    ART_REBOOKING,
    BOARDING_DATE_TZ,
    REFUND_DEADLINE_DAYS,
    Denial,
    RefundBasis,
    apply_refund,
    assess_refund,
    choice_article,
)
from layover.domain.refunds import RefundStatus

logger = logging.getLogger(__name__)

REQUEST_REFUND = "request_refund"
SEARCH_RULES = "search_rules"

# A model that keeps calling tools would loop (and cost) forever: one passenger message gets
# this many model calls.
MAX_MODEL_CALLS_PER_TURN = 10
# Written for the worst case: the tenth call may have been a refund that was paid, so the text must
# not say the request failed.
TURN_LIMIT_TEXT = (
    "Peço desculpas, precisei interromper o atendimento antes de terminar a resposta. "
    "Pode me escrever de novo para eu conferir a situação da sua reserva?"
)

# What the passenger reads when OpenAI says the demo's credit is over. Like `TURN_LIMIT_TEXT` it is
# written for the worst case: a refund may already have been paid in this turn (the call that found
# the credit gone can be the one that would have said so), so the text does not say that the
# request failed, and says that what was concluded stands.
QUOTA_EXHAUSTED_TEXT = (
    "O limite de uso de IA desta demonstração acabou, então não consigo continuar esta conversa. "
    "O que já foi concluído nela continua valendo. Uma nova conversa seguirá um roteiro pronto, "
    "sem IA."
)

# The key of the run's deadline in `config["configurable"]`: a datetime on the `Deps.clock` scale.
# The service sets it when it starts a run; a run without it (the demo, most tests) has no
# deadline. It is not in the checkpointed state, so each run of a conversation gets its own.
RUN_DEADLINE = "run_deadline"
# What the model reads when `search_rules` is asked after the deadline (an unanswered tool call
# breaks the next call).
DEADLINE_TOOL_TEXT = "Rule search was skipped: the time for this answer ran out."

# What the model reads, once, after a message that only announced the refund (`announces_refund`).
# The order alone does not protect a passenger who only asked about their rights: the model believed
# its own promise and refunded 10 of 10 of them (2026-12-23). `asks_for_refund` is what does.
ACT_OR_ASK_ORDER = (
    "Sua última mensagem não foi enviada ao passageiro: ela anuncia um pedido de reembolso que "
    "você não fez. Se o passageiro já pediu ou confirmou o reembolso, chame request_refund agora, "
    "sem escrever texto. Se ainda falta a confirmação dele, pergunte, sem dizer que vai fazer o "
    "pedido."
)

_SCHEMAS: dict[str, type[BaseModel]] = {
    schema.model_config["title"]: schema for schema in TOOL_SCHEMAS
}

Node = Callable[..., dict[str, Any]]


def _tool_message(content: str, call: dict) -> ToolMessage:
    return ToolMessage(content=content, tool_call_id=call["id"], name=call["name"])


def _parse_args(call: dict) -> BaseModel | str:
    """The call's arguments as its schema class, or the error text to give back to the model."""
    schema = _SCHEMAS.get(call["name"])
    if schema is None:
        return f"Unknown tool: {call['name']}. Available tools: {', '.join(sorted(_SCHEMAS))}."
    try:
        return schema.model_validate(call["args"])
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        return f"Invalid arguments for {call['name']}: {problems}."


def _broken_call_answers(reply: AIMessage) -> list[ToolMessage]:
    """An error for each tool call of a reply that has broken ones, so the model can try again.

    Every call gets an answer (an AI message's tool calls must each have a tool message before the
    next model call), and the valid ones are not run: they may depend on the broken one.
    """
    answers = [
        ToolMessage(
            content=(
                f"Invalid arguments for {call['name']}: the arguments are not valid JSON. "
                "Call the tool again with valid arguments."
            ),
            tool_call_id=call["id"] or f"broken_call_{position}",
            name=call["name"],
        )
        for position, call in enumerate(reply.invalid_tool_calls)
    ]
    answers += [
        _tool_message(
            "Not run, because another tool call in the same turn was invalid. Call it again.", call
        )
        for call in reply.tool_calls
    ]
    return answers


def _refund_sent_text(
    amount_cents: int, code: str, requested_at: datetime, now: datetime, *, already: bool
) -> str:
    """What the model reads once a refund is paid: approved and sent, with the dates of Art. 29.

    The fake airline moves no money: the refund is approved and sent for payment, and the money
    reaches the passenger within `REFUND_DEADLINE_DAYS` days of the request. The date of the
    request is named as that, never as the date of the approval (a human may have decided days
    later). When `now`, the moment of payment, is already past the due date, the text tells the
    model to apologise and promise no new date. Dates are the calendar ones in Brasília time,
    `DD/MM/YYYY`.
    """
    asked = requested_at.astimezone(BOARDING_DATE_TZ)
    due = asked + timedelta(days=REFUND_DEADLINE_DAYS)
    text = (
        f"{REFUND_EXECUTED}: {format_brl(amount_cents)} "
        f"{'was already ' if already else ''}approved and sent for payment for booking {code}. "
        f"The passenger asked for it on {asked:%d/%m/%Y}; per Art. 29 the money reaches the "
        f"passenger by {due:%d/%m/%Y}, {REFUND_DEADLINE_DAYS} days from the request, by the means "
        "of payment of the purchase. Do not say it was already received."
    )
    if now.astimezone(BOARDING_DATE_TZ).date() > due.date():
        text += (
            f" The {REFUND_DEADLINE_DAYS} days have passed: apologise for the delay and do not "
            "promise a new date."
        )
    return text


def _requested_at(deps: Deps, pending: dict[str, Any]) -> datetime:
    """When the passenger's refund request was opened.

    `check_refund` stores it in `pending_refund`, so there is no extra query. A checkpoint saved
    before that field existed falls back to the ledger, and to the payment time as a last resort.
    """
    stored = pending.get("requested_at")
    if stored is not None:
        return datetime.fromisoformat(stored)
    request = deps.ledger.get(pending["request_id"])
    return request.created_at if request is not None else deps.clock()


def _refunded(booking: Booking) -> dict[str, Any]:
    return apply_refund(booking).model_dump(mode="json")


def _real_booking(deps: Deps, thread_id: str, booking: Booking) -> Booking:
    """The booking as it really is: `REFUNDED` when this conversation already paid it.

    The state may still say `CONFIRMED` after a crash between the payment and the checkpoint;
    the ledger has not forgotten. `check_refund` and `tools` ask through here; `execute_refund`
    reads the booking too, and makes its own check against the ledger.
    """
    if booking.status == BookingStatus.CONFIRMED:
        if deps.ledger.executed_for(thread_id, booking.code) is not None:
            return apply_refund(booking)
    return booking


def _past_deadline(deps: Deps, config: RunnableConfig) -> bool:
    deadline = config["configurable"].get(RUN_DEADLINE)
    return deadline is not None and deps.clock() >= deadline


def _model_calls_this_turn(state: AgentState) -> int:
    """How many `AIMessage`s came after the passenger's last message."""
    count = 0
    for message in reversed(state["messages"]):
        if isinstance(message, HumanMessage):
            break
        count += isinstance(message, AIMessage)
    return count


# What the passenger reads when a refund waits for a human. The code writes it, not the model: the
# model rarely writes text in the message that calls a tool, so the pause came with no word (7.2).
# It also states the right and the article, taken from the policy's assessment: the evals (8.5)
# showed the approval cases scoring 0 on citation, because the notice named neither.
_APPROVAL_WAIT = (
    "Enviei seu pedido de reembolso de {amount}. Como o valor passa do limite de aprovação "
    "automática, um atendente da nossa equipe precisa aprová-lo. Você recebe a resposta aqui "
    "assim que ele decidir."
)
# The hours and days in these sentences repeat the policy's constants
# (`DELAY_RIGHT_THRESHOLD_MINUTES`, `WITHDRAWAL_WINDOW`, `WITHDRAWAL_MIN_ADVANCE_DAYS`); a test
# ties them, and another one checks that every `RefundBasis` has a sentence.
_RIGHT_BY_BASIS = {
    RefundBasis.DELAY: "Pelo {art} da Resolução 400, com atraso de mais de 4 horas você pode "
    "escolher entre reacomodação, reembolso e outra modalidade de transporte.",
    RefundBasis.CANCELLATION: "Pelo {art} da Resolução 400, com o voo cancelado você pode escolher "
    "entre reacomodação, reembolso e outra modalidade de transporte.",
    RefundBasis.WITHDRAWAL: "Pelo {art} da Resolução 400, você pode desistir sem custo em até 24 "
    "horas do recebimento do comprovante da compra, quando ela foi feita com 7 dias ou mais de "
    "antecedência do voo.",
}


def approval_notice(basis: RefundBasis, article: str, amount_cents: int) -> str:
    """The notice before the pause: the right and its article, then the wait for a human.

    `article` is the policy's own (`assess_refund(...).article`, e.g. "Art. 21, I"); the texts
    stay here and the domain keeps deciding which article applies.
    """
    right = _RIGHT_BY_BASIS[basis].format(art=article)
    return f"{right} {_APPROVAL_WAIT.format(amount=format_brl(amount_cents))}"


def _refusal_answer(state: AgentState) -> str | None:
    """What the passenger reads when a human refused the refund, or None when that is not the case.

    The code writes it, not the model, and the note goes in as the human wrote it. The model read
    `REFUND_REJECTED: <note>` as a call that failed ("Não consegui solicitar o reembolso", of a
    request that was made and refused) and dropped a note it did not take for a reason, although
    the form says the note is shown in the chat. Without a note it says nothing about a reason.
    When the flight itself gives the choice of art. 21, the rebooking is still open and is named.
    """
    last = state["messages"][-1]
    if not isinstance(last, ToolMessage) or not last.text.startswith(REFUND_REJECTED):
        return None
    note = last.text.removeprefix(f"{REFUND_REJECTED}: ")
    text = "Um atendente analisou o seu pedido e não aprovou o reembolso."
    if note != NO_REASON_GIVEN:
        text += f" Motivo informado: {note}"
    if choice_article(Booking.model_validate(state["booking"])) is not None:
        text += f"\nO {ART_DISRUPTION} da Resolução 400 também prevê a reacomodação em outro voo."
    return text


def _with_notice(reply: AIMessage, notice: str) -> AIMessage:
    """`reply` with `notice` added after its own text and before its tool call, if it has one.

    The notice goes into the message that calls the tool, not into a new message: a message
    between a tool call and its result breaks the order the provider requires. The copy keeps the
    id, so the state replaces the reply instead of adding one.
    """
    # The same rule for both shapes: a blank line between the model's own text and the notice.
    # `message.text` joins text blocks with nothing between them, so the block carries the break.
    separated = f"\n\n{notice}" if reply.text.strip() else notice
    if isinstance(reply.content, str):
        return reply.model_copy(update={"content": reply.content + separated})
    blocks = list(reply.content)

    def kind(block: Any) -> str | None:
        return "text" if isinstance(block, str) else block.get("type")

    # After the last text block; a reply without text keeps its reasoning first, then the notice.
    before = {"text"} if any(kind(b) == "text" for b in blocks) else {"reasoning"}
    position = max((i + 1 for i, b in enumerate(blocks) if kind(b) in before), default=0)
    blocks.insert(position, {"type": "text", "text": separated})
    return reply.model_copy(update={"content": blocks})


def rebooking_notice(article: str) -> str:
    """The right to a free rebooking and its article, the policy's own (`ART_REBOOKING`)."""
    return f"Pelo {article} da Resolução 400, a reacomodação é gratuita."


def choice_notice(article: str) -> str:
    """The passenger's choice when flights are offered: rebooking, refund or another transport.

    Art. 21 (`article` is the policy's own, "Art. 21, I" or "Art. 21, II") says the airline offers
    the three and the passenger chooses. The model does not say it reliably, and the rule search
    often does not even return art. 21, so the code writes it. It carries art. 28 (the free
    rebooking) too, so no second notice is needed. Another transport is not a tool of the agent,
    so the text sends it to the airport desk instead of promising it.
    """
    return (
        f"Pelo {article} da Resolução 400, a escolha é sua: posso trocar seu voo por um dos "
        f"voos disponíveis, sem custo ({ART_REBOOKING}), ou pedir o reembolso da passagem. Outro "
        "meio de transporte é combinado no nosso balcão no aeroporto."
    )


def _turn_showed(state: AgentState, turn: int, prefix: str) -> bool:
    """Whether a tool step of this turn has a result starting with `prefix`."""
    return any(
        step["kind"] == "tool" and step["turn"] == turn and step["result"].startswith(prefix)
        for step in state.get("steps", [])
    )


def _flights_shown_before(state: AgentState, turn: int) -> bool:
    """Whether a tool step of an earlier turn listed alternative flights."""
    return any(
        step["kind"] == "tool"
        and step["turn"] < turn
        and step["result"].startswith(FLIGHTS_OFFERED)
        for step in state.get("steps", [])
    )


def _choice_already_given(reply: AIMessage, state: AgentState, turn: int) -> bool:
    """Whether the passenger was already told the choice: by this reply, an earlier one, or a list.

    An earlier agent message of the conversation that states the choice counts, and so does a
    list of flights shown in an earlier turn: whoever asks for the flights again has chosen.
    """
    return (
        _states_the_choice(reply.text)
        or any(
            _states_the_choice(message.text)
            for message in state["messages"]
            if isinstance(message, AIMessage)
        )
        or _flights_shown_before(state, turn)
    )


# The refund in an answer: "reembolso", "reembolsar", "reembolsado" ... share the stem.
_REFUND_WORDS = ("reembols", "devolução", "devolucao", "dinheiro de volta")


def _states_the_choice(text: str) -> bool:
    """Whether the answer already says the passenger may choose: cites art. 21 and the refund."""
    lowered = text.lower()
    return "21" in extract_articles(text) and any(word in lowered for word in _REFUND_WORDS)


# "vou solicitar", "vou solicitá-lo", "vou já pedir": the first person, about to ask for it.
_PROMISE = re.compile(
    r"\bvou\s+(?:\w+\s+)?"
    r"(?:solicit|ped|encaminh|envi|abr|registr|faz)(?:[aei]r\b|[áêí]-l[oa]\b|i-l[oa]\b)"
)
# What makes the sentence something else: a refusal, or a promise that waits for the passenger.
_NOT_A_PROMISE = re.compile(r"\bnão\s+vou\b|\b(?:se|caso|quando|assim que)\b|\bconfirm")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


def announces_refund(text: str) -> bool:
    """Whether the message tells the passenger that a refund request is about to be made.

    A message that ends in a question waits for the passenger, so it is not one; neither is a
    sentence that refuses or that depends on a confirmation. The sentence must name the refund.
    """
    lowered = text.lower().strip()
    if lowered.endswith("?"):
        return False
    return any(
        _PROMISE.search(sentence)
        and not sentence.endswith("?")
        and not _NOT_A_PROMISE.search(sentence)
        and any(word in sentence for word in _REFUND_WORDS)
        for sentence in _SENTENCE_END.split(lowered)
    )


# The passenger's own request, in the first person: "quero o reembolso", "quero cancelar".
_REQUEST = re.compile(
    r"(?<!não )\b(?:quero|queria|gostaria de|prefiro|solicito|peço|exijo)\s+(?:\S+\s+){0,2}?"
    r"(?:reembols|dinheiro|devolução|devolucao|cancelar\b|desistir\b)"
)
# A doubt, a condition or the opposite, in the same sentence.
_NOT_A_REQUEST = re.compile(
    r"\b(?:se|caso|quando|saber|entender|pensando em|talvez|dúvida)\b|\bsem (?:cancelar|desistir)\b"
)


def asks_for_refund(text: str) -> bool:
    """Whether the passenger's message asks for the refund (or to cancel) in so many words.

    Strict on purpose: a question, a doubt or a condition is not a request. When it misses one the
    turn just ends as it always did; when it accepts too much, a ticket could be refunded that
    nobody asked to refund.
    """
    return any(
        _REQUEST.search(sentence)
        and not sentence.rstrip().endswith("?")
        and not _NOT_A_REQUEST.search(sentence)
        for sentence in _SENTENCE_END.split(text.lower().strip())
    )


def _passenger_said(state: AgentState) -> str:
    """The passenger's last message, the one this turn answers."""
    return next((m.text for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), "")


def _promise_to_keep(reply: AIMessage, state: AgentState, turn: int) -> bool:
    """Whether `reply` would end the turn on a refund it announced and never asked for.

    With reasoning off the model either writes or calls a tool, almost never both, so "vou
    solicitar agora" ended the turn and nothing happened (4 of 62 runs of the live demo's first
    line, 2026-12-23). Only when the passenger's own message asks for the refund: the extra call
    makes the model act, and a small refund is paid with no human. Not when a request was already
    checked in this turn or refused by a human in this conversation. One extra call per turn: a
    model step of this turn that asked for no tool did not end it, so it is a promise already
    dropped.
    """
    if reply.tool_calls or refund_was_refused(state):
        return False
    if not (announces_refund(reply.text) and asks_for_refund(_passenger_said(state))):
        return False
    return not any(
        step["turn"] == turn
        and (
            step["kind"] == "policy"
            or (step["kind"] == "model" and not step["limited"] and not step["tool_calls"])
        )
        for step in state.get("steps", [])
    )


def _choice_or_rebooking_notice(reply: AIMessage, state: AgentState, turn: int) -> str | None:
    """The sentence the answer that ends a turn about rebooking lacks, or None when it lacks none.

    One notice at most. When the turn showed flights and the booking is still CONFIRMED, the
    passenger has a choice (art. 21) that the model often leaves out, so the code writes it,
    unless the choice was already given: this answer cites art. 21 and the refund, or an earlier
    agent message of the conversation did, or an earlier turn already showed flights. Without
    that, the model that asks first (art. 21 in turn 1) and lists the flights in turn 2, as the
    prompt tells it not to repeat the article, would offer the refund again to a passenger who
    just chose the rebooking. That notice carries art. 28. When the choice was already given, or
    the booking was moved in the turn, only art. 28 is checked: the model may cite 21 and miss 28
    because the search did not bring it back. The same after a refund that a human refused in this
    conversation: the choice sentence offers the refund again, right after the refusal, so only
    art. 28 is written. A refunded booking, or a turn that showed nothing, gets nothing.
    """
    stored = state.get("booking")
    if stored is None:
        return None
    booking = Booking.model_validate(stored)
    offered = booking.status == BookingStatus.CONFIRMED and _turn_showed(
        state, turn, FLIGHTS_OFFERED
    )
    moved = booking.status == BookingStatus.REBOOKED and _turn_showed(state, turn, REBOOKED)
    if not (offered or moved):
        return None
    if offered and not refund_was_refused(state):
        article = choice_article(booking)
        if article is not None and not _choice_already_given(reply, state, turn):
            return choice_notice(article)
    notice = rebooking_notice(ART_REBOOKING)
    if set(extract_articles(notice)) <= set(extract_articles(reply.text)):
        return None
    return notice


def right_notice(article: str) -> str:
    """The passenger's right to the refund and its article, the policy's own ("Art. 21, I")."""
    return f"O reembolso é um direito seu pelo {article} da Resolução 400."


def _paid_article(state: AgentState, turn: int) -> str | None:
    """The article behind the refund paid in this turn, or None when the turn paid none.

    A paid refund is a `refund` step of the turn with outcome `executed` or `replayed`. The article
    is the one the policy gave when the request was opened (the last eligible `policy` step of the
    turn), so it is in the state at the end of the turn even though `execute_refund` clears
    `pending_refund`; a conversation saved before this task has the same steps.
    """
    steps = state.get("steps", [])
    if not any(
        step["kind"] == "refund"
        and step["turn"] == turn
        and step["outcome"] in ("executed", "replayed")
        for step in steps
    ):
        return None
    return next(
        (
            step["article"]
            for step in reversed(steps)
            if step["kind"] == "policy"
            and step["turn"] == turn
            and step["outcome"] in ("auto", "needs_approval")
            and step["article"]
        ),
        None,
    )


def _right_notice_needed(reply: AIMessage, state: AgentState, turn: int) -> str | None:
    """The sentence with the article of the right that a paid refund's answer lacks, or None.

    The text the model reads when a refund is paid carries the deadline and Art. 29, so the model
    sometimes cites only that one and leaves out the article that grants the refund (Art. 21 on a
    delay or a cancellation, Art. 11 on a withdrawal). The code writes it, unless an agent message
    of this turn already cites it: the final answer, or the approval notice that came before the
    pause (the resume after a human's decision is the same turn). A turn that paid no refund gets
    nothing.
    """
    article = _paid_article(state, turn)
    if article is None:
        return None
    cited: set[str] = set(extract_articles(reply.text))
    for message in reversed(state["messages"]):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, AIMessage):
            cited.update(extract_articles(message.text))
    if set(extract_articles(article)) <= cited:
        return None
    return right_notice(article)


def _last_tool_calls(state: AgentState) -> list[dict]:
    last = state["messages"][-1]
    return list(last.tool_calls) if isinstance(last, AIMessage) else []


def route_after_agent(state: AgentState) -> str:
    """No tool call ends the turn; a lone `request_refund` is checked; the rest go to `tools`.

    A last message that is a `ToolMessage` means the `agent` node answered a reply with broken
    tool calls itself: the model gets its turn again.
    """
    if isinstance(state["messages"][-1], ToolMessage):
        return "agent"
    calls = _last_tool_calls(state)
    if not calls:
        return END
    if len(calls) == 1 and calls[0]["name"] == REQUEST_REFUND:
        return "check_refund"
    return "tools"


def route_after_check(state: AgentState) -> str:
    """Denied (nothing pending) goes back to the model; above the limit waits for a human."""
    pending = state.get("pending_refund")
    if pending is None:
        return "agent"
    return "human_approval" if pending["requires_approval"] else "execute_refund"


def route_after_approval(state: AgentState) -> str:
    """Approved keeps the pending refund and goes on to execute it; rejected cleared it."""
    return "execute_refund" if state.get("pending_refund") is not None else "agent"


def make_nodes(deps: Deps) -> dict[str, Node]:
    """The graph's nodes, by name, closed over the dependencies."""
    model = deps.model.bind_tools(TOOL_SCHEMAS, parallel_tool_calls=False)

    def ask(messages: list[Any], turn: int) -> tuple[AIMessage, ModelStep]:
        """One model call and its step; `limited` when OpenAI says the credit is over."""
        started = time.perf_counter()
        try:
            reply = model.invoke(messages)
        except Exception as error:
            if not is_quota_exhausted(error):
                raise
            # An exception that left the graph would cut the run: the conversation would keep steps
            # left and every later `get` would finish it by calling the model again. So the turn
            # ends here, like the call limit, with a final answer.
            logger.warning("OpenAI says the budget is spent (429); ending the turn")
            deps.on_quota_exhausted()
            return AIMessage(content=QUOTA_EXHAUSTED_TEXT), ModelStep(
                turn=turn,
                duration_ms=elapsed_ms(started),
                input_tokens=0,
                output_tokens=0,
                tool_calls=[],
                limited=True,
            )
        duration_ms = elapsed_ms(started)
        metadata = reply.usage_metadata or {}
        asked = [call["name"] for call in reply.tool_calls]
        asked += [call["name"] or "" for call in reply.invalid_tool_calls]
        return reply, ModelStep(
            turn=turn,
            duration_ms=duration_ms,
            input_tokens=metadata.get("input_tokens", 0),
            output_tokens=metadata.get("output_tokens", 0),
            tool_calls=asked,
            limited=False,
        )

    def agent(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        # A refusal needs no model: it is said even past the deadline or with the credit gone.
        refusal = _refusal_answer(state)
        if refusal is not None:
            return {"messages": [AIMessage(content=refusal)]}
        # Past the deadline the turn ends the way it ends at the call limit: with the apology.
        turn = current_turn(state)
        if _model_calls_this_turn(state) >= MAX_MODEL_CALLS_PER_TURN or _past_deadline(
            deps, config
        ):
            limited = ModelStep(
                turn=turn,
                duration_ms=0,
                input_tokens=0,
                output_tokens=0,
                tool_calls=[],
                limited=True,
            )
            return {"messages": [AIMessage(content=TURN_LIMIT_TEXT)], "steps": dump(limited)}
        history = [
            SystemMessage(content=build_system_prompt(state["booking"]["code"])),
            *state["messages"],
        ]
        reply, model_step = ask(history, turn)
        steps: list[Any] = [model_step]
        if (
            not reply.invalid_tool_calls
            and _promise_to_keep(reply, state, turn)
            and not _past_deadline(deps, config)
        ):
            # The dropped message is not kept in the state: the passenger never reads it. Its step
            # stays, because its tokens were paid.
            promise = AIMessage(content=reply.text)
            order = SystemMessage(content=ACT_OR_ASK_ORDER)
            reply, model_step = ask([*history, promise, order], turn)
            steps.append(model_step)
        usage = {
            "input_tokens": sum(step.input_tokens for step in steps),
            "output_tokens": sum(step.output_tokens for step in steps),
            "model_ms": sum(step.duration_ms for step in steps),
        }
        if model_step.limited:
            return {"messages": [reply], "usage": usage, "steps": dump(*steps)}
        if reply.invalid_tool_calls:
            answers = _broken_call_answers(reply)
            # The node answered every call of the reply itself, so it is the node of their steps:
            # the panel lights the path from `node`, and `tools` did not run. The answers come
            # broken calls first, then the valid ones it skipped.
            broken_count = len(reply.invalid_tool_calls)
            broken = zip(reply.invalid_tool_calls, answers[:broken_count], strict=True)
            skipped = zip(reply.tool_calls, answers[broken_count:], strict=True)
            for name, args, answer in [
                *((call["name"] or "", {}, answer) for call, answer in broken),
                *((call["name"], call["args"], answer) for call, answer in skipped),
            ]:
                steps.append(
                    ToolStep(
                        turn=turn,
                        node="agent",
                        duration_ms=0,
                        tool=name,
                        args=args,
                        ok=False,
                        result=answer.text,
                    )
                )
            return {"messages": [reply, *answers], "usage": usage, "steps": dump(*steps)}
        if not reply.tool_calls:
            # At most one sentence. The two never meet: the first needs a CONFIRMED or REBOOKED
            # booking, a paid refund leaves it REFUNDED.
            notice = _choice_or_rebooking_notice(reply, state, turn) or _right_notice_needed(
                reply, state, turn
            )
            if notice is not None:
                reply = _with_notice(reply, notice)
                model_step.passages = notice_passages(deps, state, notice)
        return {"messages": [reply], "usage": usage, "steps": dump(*steps)}

    def tools(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        calls = _last_tool_calls(state)
        updates: dict[str, Any] = {}
        messages: list[ToolMessage] = []
        steps: list[BaseModel] = []
        turn = current_turn(state)

        def answer(
            call: dict,
            content: str,
            started: float,
            *,
            ok: bool,
            detail: dict | None = None,
            to_model: str | None = None,
        ) -> None:
            # `content` is what the step (the panel) records; the model reads `to_model` if set.
            messages.append(_tool_message(content if to_model is None else to_model, call))
            passages = None
            if detail is not None and "passages" in detail:
                passages = [Passage.model_validate(item) for item in detail["passages"]]
            steps.append(
                ToolStep(
                    turn=turn,
                    duration_ms=elapsed_ms(started),
                    tool=call["name"],
                    args=call["args"],
                    ok=ok,
                    result=content,
                    passages=passages,
                )
            )

        if state.get("booking") is not None:
            thread_id = config["configurable"]["thread_id"]
            stored = Booking.model_validate(state["booking"])
            real = _real_booking(deps, thread_id, stored)
            if real is not stored:
                updates["booking"] = real.model_dump(mode="json")
        for call in calls:
            started = time.perf_counter()
            if call["name"] == REQUEST_REFUND:
                text = "request_refund must be called alone, without other tools in the same turn."
                answer(call, f"{text} Call it again by itself.", started, ok=False)
                continue
            args = _parse_args(call)
            if isinstance(args, str):
                answer(call, args, started, ok=False)
                continue
            if call["name"] == SEARCH_RULES and _past_deadline(deps, config):
                # The only tool that calls OpenAI (to embed the query).
                answer(call, DEADLINE_TOOL_TEXT, started, ok=False)
                continue
            # Each handler sees what the previous one changed. The handlers are plain functions,
            # not LangChain tools, so the call is announced to the callbacks by hand: a tracer
            # (Langfuse) then shows each tool call as an observation of its own, with its input
            # and its answer.
            run = get_callback_manager_for_config(config).on_tool_start(
                {"name": call["name"]}, str(call["args"]), name=call["name"], inputs=call["args"]
            )
            try:
                outcome = HANDLERS[call["name"]]({**state, **updates}, args, deps)
            except BaseException as error:
                run.on_tool_error(error)
                raise
            run.on_tool_end(outcome.model_text)
            updates.update(outcome.update)
            answer(
                call,
                outcome.content,
                started,
                ok=True,
                detail=outcome.detail,
                to_model=outcome.for_model,
            )
        return {**updates, "messages": messages, "steps": dump(*steps)}

    def check_refund(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        started = time.perf_counter()
        turn = current_turn(state)
        call = _last_tool_calls(state)[0]

        def verdict(outcome: PolicyOutcome, **fields: Any) -> PolicyStep:
            fields = {
                "booking_code": None,
                "basis": None,
                "eligible": None,
                "denial": None,
                "amount_cents": None,
                "article": None,
                **fields,
            }
            return PolicyStep(
                turn=turn,
                duration_ms=elapsed_ms(started),
                approval_limit_cents=deps.approval_limit_cents,
                outcome=outcome,
                **fields,
            )

        def answer(content: str, step: PolicyStep, **extra: Any) -> dict[str, Any]:
            return {
                "messages": [_tool_message(content, call)],
                "pending_refund": None,
                "steps": dump(step),
                **extra,
            }

        args = _parse_args(call)
        if isinstance(args, str):
            raw_code = call["args"].get("booking_code")
            code = raw_code if isinstance(raw_code, str) else None
            return answer(args, verdict("invalid", booking_code=code))
        assert isinstance(args, RequestRefundArgs)
        booking = booking_for(state, args.booking_code)
        if booking is None:
            step = verdict("invalid", booking_code=args.booking_code, basis=args.basis)
            return answer(not_found(args.booking_code).content, step)
        thread_id = config["configurable"]["thread_id"]
        # One conversation refunds a booking at most once, whatever the state says: the state may
        # have missed the payment (a crash before the checkpoint), the ledger has not.
        real = _real_booking(deps, thread_id, booking)
        if real is not booking:
            paid = deps.ledger.executed_for(thread_id, booking.code)
            assert paid is not None
            step = verdict(
                "already_paid",
                booking_code=booking.code,
                basis=args.basis,
                amount_cents=paid.amount_cents,
            )
            text = _refund_sent_text(
                paid.amount_cents, booking.code, paid.created_at, deps.clock(), already=True
            )
            step.passages = notice_passages(deps, state, text)
            return answer(text, step, booking=real.model_dump(mode="json"))
        now = deps.clock()
        assessment = assess_refund(booking, args.basis, now, deps.approval_limit_cents)
        if not assessment.eligible:
            reason = DENIAL_TEXT.get(assessment.denial, "the booking is not eligible")
            cited = f" ({assessment.article})" if assessment.article else ""
            told = for_the_model(reason, assessment.denial)
            text = f"{REFUND_DENIED}: {told}{cited}."
            if assessment.denial == Denial.BASIS_MISMATCH:
                text += (
                    " Check the booking with get_booking and retry request_refund "
                    "with the basis that matches it."
                )
            step = verdict(
                "denied",
                booking_code=booking.code,
                basis=args.basis,
                eligible=False,
                denial=assessment.denial,
                article=assessment.article,
            )
            return answer(text, step)
        request = deps.ledger.open(
            thread_id,
            call["id"],
            booking,
            assessment,
            args.justification,
            now,
        )
        requires_approval = request.status == RefundStatus.PENDING
        step = verdict(
            "needs_approval" if requires_approval else "auto",
            booking_code=booking.code,
            basis=args.basis,
            eligible=True,
            amount_cents=request.amount_cents,
            article=assessment.article,
        )
        notice = None
        if requires_approval:
            notice = approval_notice(assessment.basis, assessment.article, request.amount_cents)
            step.passages = notice_passages(deps, state, notice)
        update: dict[str, Any] = {
            "pending_refund": {
                "request_id": request.id,
                "tool_call_id": call["id"],
                "amount_cents": request.amount_cents,
                "requires_approval": requires_approval,
                "requested_at": request.created_at.isoformat(),
            },
            "steps": dump(step),
        }
        if notice is not None:
            update["messages"] = [_with_notice(state["messages"][-1], notice)]
        return update

    def human_approval(state: AgentState) -> dict[str, Any]:
        started = time.perf_counter()
        pending = state["pending_refund"]
        # On the first run this raises and the node writes nothing, so no step exists while the
        # graph is paused. On resume the node runs again from here, and its writes (this step
        # with them) enter the state once, in the checkpoint of the node's own completion.
        answer = interrupt({"request_id": pending["request_id"]})
        approved = answer["approved"]
        note = answer.get("note")
        reason = (note or "").strip() or NO_REASON_GIVEN
        step = ApprovalStep(
            turn=current_turn(state),
            duration_ms=elapsed_ms(started),
            approved=approved,
            note=note,
            waited_seconds=answer.get("waited_seconds"),
        )
        if approved:
            return {"steps": dump(step)}
        message = ToolMessage(
            content=f"{REFUND_REJECTED}: {reason}",
            tool_call_id=pending["tool_call_id"],
            name=REQUEST_REFUND,
        )
        return {"messages": [message], "pending_refund": None, "steps": dump(step)}

    def execute_refund(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        started = time.perf_counter()
        turn = current_turn(state)
        pending = state["pending_refund"]

        def answer(
            content: str,
            amount_cents: int,
            outcome: RefundOutcome,
            passages: list[Passage] | None = None,
            **extra: Any,
        ) -> dict[str, Any]:
            message = ToolMessage(
                content=content, tool_call_id=pending["tool_call_id"], name=REQUEST_REFUND
            )
            step = RefundStep(
                turn=turn,
                duration_ms=elapsed_ms(started),
                amount_cents=amount_cents,
                outcome=outcome,
                passages=passages,
            )
            return {
                "messages": [message],
                "pending_refund": None,
                "steps": dump(step),
                **extra,
            }

        booking = Booking.model_validate(state["booking"])
        if booking.status != BookingStatus.CONFIRMED:
            return answer(
                f"{REFUND_FAILED}: the booking is {booking.status}, so it cannot be refunded.",
                pending["amount_cents"],
                "failed",
            )
        request_id = pending["request_id"]
        thread_id = config["configurable"]["thread_id"]
        moved = deps.ledger.execute(request_id, deps.clock())
        outcome: RefundOutcome = "executed"
        if moved:
            paid_cents = pending["amount_cents"]
            requested_at = _requested_at(deps, pending)
        else:
            # False is a replay when a request of this conversation for this booking was paid
            # (maybe this one, on an earlier run of this node); otherwise nobody approved it.
            paid = deps.ledger.executed_for(thread_id, booking.code)
            if paid is None:
                return answer(
                    f"{REFUND_FAILED}: the refund was not approved, so nothing was paid.",
                    pending["amount_cents"],
                    "failed",
                )
            paid_cents = paid.amount_cents
            requested_at = paid.created_at
            outcome = "replayed"
        text = _refund_sent_text(
            paid_cents, booking.code, requested_at, deps.clock(), already=False
        )
        # The text cites Art. 29, which the turn's searches often did not bring: attach the passage.
        return answer(
            text,
            paid_cents,
            outcome,
            notice_passages(deps, state, text),
            booking=_refunded(booking),
        )

    return {
        "agent": agent,
        "tools": tools,
        "check_refund": check_refund,
        "human_approval": human_approval,
        "execute_refund": execute_refund,
    }
