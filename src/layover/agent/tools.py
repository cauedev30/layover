"""The tools the model may call, and the handlers that run them against the state.

The model proposes, the code checks: every handler reads the booking from the state, asks
`layover.domain.policy` and answers with short English facts. `request_refund` has no handler here;
the refund nodes of the graph treat it, because it needs the ledger and the human approval.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from layover.agent.deps import Deps
from layover.agent.state import AgentState
from layover.agent.steps import Passage
from layover.citations import extract_articles
from layover.domain.models import Booking, BookingStatus, Flight, FlightStatus
from layover.domain.policy import (
    ART_ASSISTANCE,
    ART_DELAY,
    BOARDING_DATE_TZ,
    DELAY_RIGHT_THRESHOLD_MINUTES,
    FOOD_THRESHOLD_MINUTES,
    LODGING_THRESHOLD_MINUTES,
    Denial,
    RefundBasis,
    apply_rebooking,
    assess_rebooking,
    choice_article,
)
from layover.rag.types import RuleChunk

logger = logging.getLogger(__name__)

# What the model reads when the rule search fails (an unanswered tool call breaks the next call).
SEARCH_UNAVAILABLE = "Rule search is unavailable right now; no passages were retrieved."

# The word that opens each refund tool result, as in "REFUND_REJECTED: <note>".
REFUND_EXECUTED = "REFUND_EXECUTED"
REFUND_REJECTED = "REFUND_REJECTED"
REFUND_DENIED = "REFUND_DENIED"
REFUND_FAILED = "REFUND_FAILED"
# The words that open the result of a rebooking tool that worked; a refusal opens with others.
FLIGHTS_OFFERED = "Alternative flights at no cost"
REBOOKED = "REBOOKED"
# What `get_booking` says when a human refused the refund in this conversation (no article).
REFUND_REFUSED_SENTENCE = (
    "A refund for this booking was refused by our team in this conversation: do not offer it "
    "again. Rebooking is still possible."
)
# What only the model reads when the delay gives no right yet (`_nothing_due_yet`): it used to open
# the answer with "Sim" and then say there was none.
NOTHING_DUE_ORDER = (
    'If the passenger asks whether they have a right to anything, open with "Ainda não", never '
    'with "Sim", and name what is not due yet: food, lodging and refund.'
)
# What follows `REFUND_REJECTED: ` when the human wrote no note.
NO_REASON_GIVEN = "no reason given"

DENIAL_TEXT: dict[Denial, str] = {
    Denial.DELAY_NOT_OVER_4H: "the delay is not over 4 hours",
    Denial.FLIGHT_NOT_DISRUPTED: "the flight is on time",
    Denial.BASIS_MISMATCH: "the flight was disrupted, but not in the way claimed",
    Denial.WITHDRAWAL_WINDOW_EXPIRED: "the 24-hour withdrawal window has passed",
    Denial.WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE: (
        "the purchase was made less than 7 days before departure"
    ),
    # The two status denials are the airline's rule, not ANAC's. Only the reason lives here, because
    # the panel and the demo CLI show it; the instruction to the model is `for_the_model`.
    Denial.ALREADY_REFUNDED: (
        "the booking was already refunded; this is our airline's rule, not Resolution 400"
    ),
    Denial.ALREADY_REBOOKED: (
        "the booking was already rebooked; this is our airline's rule, not Resolution 400"
    ),
}

# The two denials that are the airline's own rule: no article of Resolution 400 backs them.
_STATUS_DENIALS = frozenset({Denial.ALREADY_REFUNDED, Denial.ALREADY_REBOOKED})
CITE_NO_ARTICLE = "so cite no article for it"


def for_the_model(reason: str, denial: Denial | None) -> str:
    """The reason as the model reads it: a status denial adds the order not to cite an article.

    The instruction is for the model only. The step record, the panel and the demo CLI show
    `reason` alone.
    """
    return f"{reason}, {CITE_NO_ARTICLE}" if denial in _STATUS_DENIALS else reason


class GetBookingArgs(BaseModel):
    """Look up the passenger's booking: flight, departure time, status and fare."""

    model_config = ConfigDict(title="get_booking")

    booking_code: str = Field(description="The booking code, for example LAY001.")


class SearchRulesArgs(BaseModel):
    """Search the passenger rules (ANAC Resolution 400) for passages that answer a question."""

    model_config = ConfigDict(title="search_rules")

    query: str = Field(
        description="What to look for, in Portuguese, for example 'prazo do reembolso'."
    )


class ListRebookingOptionsArgs(BaseModel):
    """List the alternative flights the booking may be moved to at no cost, if it is entitled."""

    model_config = ConfigDict(title="list_rebooking_options")

    booking_code: str = Field(description="The booking code, for example LAY001.")


class RebookArgs(BaseModel):
    """Move the booking to one of the flights returned by list_rebooking_options."""

    model_config = ConfigDict(title="rebook")

    booking_code: str = Field(description="The booking code, for example LAY001.")
    flight_number: str = Field(
        description="The number of the chosen flight, as listed by list_rebooking_options."
    )


class RequestRefundArgs(BaseModel):
    """Ask for a full refund of the booking. The system checks the claim before paying, and a
    human on our team may have to approve it first. Call it alone."""

    model_config = ConfigDict(title="request_refund")

    booking_code: str = Field(description="The booking code, for example LAY001.")
    basis: RefundBasis = Field(description="The reason the passenger gives for the refund.")
    justification: str = Field(
        description="One or two sentences on why the passenger is entitled, in Portuguese."
    )


TOOL_SCHEMAS: list[type[BaseModel]] = [
    GetBookingArgs,
    SearchRulesArgs,
    ListRebookingOptionsArgs,
    RebookArgs,
    RequestRefundArgs,
]


@dataclass(frozen=True)
class ToolOutcome:
    """What a handler returns: the text for the model and the state keys to change.

    `detail` is structured data for the steps record (the panel), never for the model:
    `search_rules` puts the passages it found there. `content` is what the panel shows as the
    result; `for_model` is the text the model reads when it differs (an instruction the panel
    should not show), and `None` when the model reads `content`.
    """

    content: str
    update: dict[str, Any] = field(default_factory=dict)
    detail: dict[str, Any] | None = None
    for_model: str | None = None

    @property
    def model_text(self) -> str:
        """What goes to the model in the tool message."""
        return self.content if self.for_model is None else self.for_model


def format_brl(cents: int) -> str:
    """Integer cents as Brazilian reais: `124000` gives `R$ 1.240,00`."""
    sign = "-" if cents < 0 else ""
    reais, centavos = divmod(abs(cents), 100)
    return f"{sign}R$ {reais:,}".replace(",", ".") + f",{centavos:02d}"


def _normalize(code: str) -> str:
    return "".join(code.upper().split())


def _local_time(moment: datetime) -> str:
    return moment.astimezone(BOARDING_DATE_TZ).strftime("%Y-%m-%d %H:%M")


def _describe_flight(flight: Flight) -> str:
    route = f"{flight.origin}-{flight.destination}"
    text = f"{flight.number} {route}"
    if flight.status == FlightStatus.DELAYED:
        expected = flight.departure + timedelta(minutes=flight.delay_minutes)
        return (
            f"{text}, scheduled departure {_local_time(flight.departure)}, "
            f"DELAYED by {flight.delay_minutes} minutes, expected departure {_local_time(expected)}"
        )
    return f"{text}, departs {_local_time(flight.departure)}, {flight.status}"


def booking_for(state: AgentState, code: str) -> Booking | None:
    """The state's booking when `code` is its code; the state holds one booking only."""
    data = state.get("booking")
    if data is None:
        return None
    booking = Booking.model_validate(data)
    return booking if _normalize(code) == _normalize(booking.code) else None


def not_found(code: str) -> ToolOutcome:
    return ToolOutcome(f"Booking not found: {code}.")


def _rebooking_denial(booking: Booking, now: datetime) -> ToolOutcome | None:
    assessment = assess_rebooking(booking, now)
    if assessment.eligible:
        return None
    reason = DENIAL_TEXT.get(assessment.denial, "the booking is not eligible")
    cited = f" ({assessment.article})" if assessment.article else ""
    told = for_the_model(reason, assessment.denial)
    return ToolOutcome(
        f"Rebooking is not allowed: {reason}{cited}.",
        for_model=f"Rebooking is not allowed: {told}{cited}.",
    )


def notice_passages(deps: Deps, state: AgentState, notice: str) -> list[Passage] | None:
    """The passage of each article of a sentence the code wrote, fetched by its number.

    The model did not search for these articles, so no search step carries their text and the
    article badge under the answer would open nothing. An article whose passage an earlier step of
    the conversation already carries is skipped, so is one the store does not have. A lookup that
    fails is logged and skipped: a missing passage must never break the turn.
    """
    have = {
        passage["article"]
        for step in state.get("steps", [])
        for passage in step.get("passages") or []
    }
    found: list[Passage] = []
    for article in extract_articles(notice):
        if article in have:
            continue
        try:
            chunk = deps.retriever.by_article(article)
        except Exception:
            logger.exception(
                "looking up art. %s for a notice failed; the step has no passage", article
            )
            continue
        if chunk is not None:
            found.append(Passage(article=chunk.article, heading=chunk.heading, text=chunk.text))
    return found or None


def refund_was_refused(state: AgentState) -> bool:
    """Whether a human refused a refund in this conversation, in any turn."""
    return any(
        step["kind"] == "approval" and not step["approved"] for step in state.get("steps", [])
    )


def _choice_sentence(booking: Booking, state: AgentState) -> str | None:
    """The art. 21 choice of a booking that has not used it yet, written from the policy.

    A cancelled flight or a delay over 4 hours gives the passenger the choice between rebooking, a
    refund and another means of transport. A shorter delay gives none, and the sentence says so,
    because the model tends to promise a choice there. A rebooked or refunded booking has already
    used its choice, and a flight on time never had one: nothing to say. A human who refused the
    refund in this conversation closed that door: the sentence says so and does not state the
    choice again, or the model would offer the refund a second time.
    """
    if booking.status != BookingStatus.CONFIRMED:
        return None
    article = choice_article(booking)
    if article is not None:
        if refund_was_refused(state):
            return REFUND_REFUSED_SENTENCE
        return (
            f"Under {article} of Resolution 400 the passenger chooses between rebooking, "
            "a refund and another means of transport."
        )
    if booking.flight.status == FlightStatus.DELAYED:
        hours = DELAY_RIGHT_THRESHOLD_MINUTES // 60
        return (
            f"A delay of up to {hours} hours gives no choice under {ART_DELAY} "
            f"(it requires more than {hours} hours)."
        )
    return None


def _nothing_due_yet(booking: Booking) -> bool:
    """Whether the flight is delayed so little that not even the first right (food) exists.

    Said here, for these bookings only, and not in the system prompt: as a rule of the prompt it
    was read in every conversation and the citations of unrelated cases got worse.
    """
    return (
        booking.status == BookingStatus.CONFIRMED
        and booking.flight.status == FlightStatus.DELAYED
        and booking.flight.delay_minutes <= FOOD_THRESHOLD_MINUTES
    )


def get_booking(state: AgentState, args: GetBookingArgs, deps: Deps) -> ToolOutcome:
    booking = booking_for(state, args.booking_code)
    if booking is None:
        return not_found(args.booking_code)
    notice = _choice_sentence(booking, state)
    nothing_due = _nothing_due_yet(booking)
    if nothing_due:
        notice = (
            f"{notice} Nothing is due yet under {ART_ASSISTANCE} either: food requires a wait of "
            f"more than {FOOD_THRESHOLD_MINUTES // 60} hours, and lodging more than "
            f"{LODGING_THRESHOLD_MINUTES // 60} hours with an overnight stay."
        )
    passages = None if notice is None else notice_passages(deps, state, notice)
    content = (
        f"Booking {booking.code}, passenger {booking.passenger_name}, status {booking.status}. "
        f"Flight {_describe_flight(booking.flight)}. "
        + (f"{notice} " if notice else "")
        + f"Fare {format_brl(booking.fare_cents)}, purchased {_local_time(booking.purchased_at)}. "
        f"Current time: {_local_time(deps.clock())}. Times are Brasília time."
    )
    return ToolOutcome(
        content,
        for_model=f"{content} {NOTHING_DUE_ORDER}" if nothing_due else None,
        detail=None if passages is None else {"passages": [p.model_dump() for p in passages]},
    )


def _excerpt(chunk: RuleChunk) -> str:
    """The chunk's text, opened by `Art. N` (or the heading when it has no article)."""
    if chunk.article:
        # "Art. 2" must not match the text of art. 21, hence the closing "º" or ".".
        own_opening = re.match(rf"Art\. {re.escape(chunk.article)}[º.]", chunk.text)
        return chunk.text if own_opening else f"Art. {chunk.article}: {chunk.text}"
    return (
        chunk.text
        if chunk.text.startswith(f"{chunk.heading}.")
        else f"{chunk.heading}: {chunk.text}"
    )


def search_rules(state: AgentState, args: SearchRulesArgs, deps: Deps) -> ToolOutcome:
    try:
        chunks = deps.retriever.search(args.query)
    except Exception:  # a failing search must still leave the tool call answered
        logger.exception("rule search failed")
        return ToolOutcome(SEARCH_UNAVAILABLE)
    if not chunks:
        return ToolOutcome("No rule passages found for this query.", detail={"passages": []})
    passages = [
        {"article": chunk.article, "heading": chunk.heading, "text": chunk.text} for chunk in chunks
    ]
    content = "\n\n".join(_excerpt(chunk) for chunk in chunks)
    return ToolOutcome(content, detail={"passages": passages})


def list_rebooking_options(
    state: AgentState, args: ListRebookingOptionsArgs, deps: Deps
) -> ToolOutcome:
    booking = booking_for(state, args.booking_code)
    if booking is None:
        return not_found(args.booking_code)
    now = deps.clock()
    denial = _rebooking_denial(booking, now)
    if denial is not None:
        return denial
    flights = deps.flights(booking, now)
    if not flights:
        return ToolOutcome("There are no alternative flights available right now.")
    lines = [f"- {_describe_flight(flight)}" for flight in flights]
    return ToolOutcome(
        f"{FLIGHTS_OFFERED} (Brasília time):\n" + "\n".join(lines),
        {"rebooking_options": [flight.model_dump(mode="json") for flight in flights]},
    )


_LIST_AGAIN = "Call list_rebooking_options again to get the current flights."


def rebook(state: AgentState, args: RebookArgs, deps: Deps) -> ToolOutcome:
    booking = booking_for(state, args.booking_code)
    if booking is None:
        return not_found(args.booking_code)
    now = deps.clock()
    denial = _rebooking_denial(booking, now)
    if denial is not None:
        return denial
    # Only a flight that was offered is accepted: recomputing the list would change departure times.
    offered = [Flight.model_validate(data) for data in state.get("rebooking_options", [])]
    wanted = _normalize(args.flight_number)
    chosen = next((flight for flight in offered if _normalize(flight.number) == wanted), None)
    if chosen is None:
        return ToolOutcome(f"Flight {args.flight_number} was not offered. {_LIST_AGAIN}")
    if chosen.departure <= now:
        return ToolOutcome(f"Flight {chosen.number} has already departed. {_LIST_AGAIN}")
    moved = apply_rebooking(booking, chosen)
    return ToolOutcome(
        f"{REBOOKED}: booking {moved.code} moved to {_describe_flight(chosen)}. "
        "Times are Brasília time.",
        {"booking": moved.model_dump(mode="json"), "rebooking_options": []},
    )


HANDLERS: dict[str, Callable[[AgentState, Any, Deps], ToolOutcome]] = {
    "get_booking": get_booking,
    "search_rules": search_rules,
    "list_rebooking_options": list_rebooking_options,
    "rebook": rebook,
}
