"""Refund and rebooking policy: the code decides, the model only proposes.

Pure functions over `Booking`; no model, no database, no clock (`now` is a parameter).
Article numbers come from `docs/rules-map.md` (ANAC Resolution 400).
"""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import assert_never
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from layover.domain.models import Booking, BookingStatus, Flight, FlightStatus

ART_DELAY = "Art. 21, I"
ART_CANCELLATION = "Art. 21, II"
ART_DISRUPTION = "Art. 21"
ART_WITHDRAWAL = "Art. 11"
ART_WITHDRAWAL_ADVANCE = "Art. 11, parágrafo único"
ART_ASSISTANCE = "Art. 27"
ART_REBOOKING = "Art. 28"

# Art. 21, I: "mais de quatro horas", so exactly 240 minutes gives no right.
DELAY_RIGHT_THRESHOLD_MINUTES = 240
# Art. 27, II and III: "espera superior a 2 (duas) horas" (food) and "a 4 (quatro) horas" (lodging,
# and only with an overnight stay), so exactly 120 and 240 minutes give none.
FOOD_THRESHOLD_MINUTES = 120
LODGING_THRESHOLD_MINUTES = 240
# Art. 11: "até 24 horas", so exactly 24 h is still inside the window.
WITHDRAWAL_WINDOW = timedelta(hours=24)
# Art. 11, parágrafo único: "antecedência igual ou superior a 7 dias".
WITHDRAWAL_MIN_ADVANCE_DAYS = 7
# Art. 29: "prazo para o reembolso será de 7 (sete) dias, a contar da data da solicitação".
REFUND_DEADLINE_DAYS = 7
# Art. 11 says "data de embarque": the passenger's date is the local one. Every scenario
# airport is UTC-3, so the project reads it as the calendar date in Brasília time.
BOARDING_DATE_TZ = ZoneInfo("America/Sao_Paulo")


class RefundBasis(StrEnum):
    """The reason the passenger (or the model) claims for a refund."""

    DELAY = "DELAY"
    CANCELLATION = "CANCELLATION"
    WITHDRAWAL = "WITHDRAWAL"


class Denial(StrEnum):
    """Why a refund or rebooking was refused.

    `FLIGHT_NOT_DISRUPTED`: the flight ran on time. `BASIS_MISMATCH`: the flight was
    disrupted, but not in the way the passenger claimed (a delay claimed on a cancelled
    flight, or a cancellation claimed on a delayed one).
    """

    DELAY_NOT_OVER_4H = "DELAY_NOT_OVER_4H"
    FLIGHT_NOT_DISRUPTED = "FLIGHT_NOT_DISRUPTED"
    BASIS_MISMATCH = "BASIS_MISMATCH"
    WITHDRAWAL_WINDOW_EXPIRED = "WITHDRAWAL_WINDOW_EXPIRED"
    WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE = "WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE"
    ALREADY_REFUNDED = "ALREADY_REFUNDED"
    ALREADY_REBOOKED = "ALREADY_REBOOKED"


class RefundAssessment(BaseModel):
    """The verdict on a refund request; `amount_cents` is 0 when denied.

    `article` is the article behind the verdict. It is None for `ALREADY_REFUNDED` and
    `ALREADY_REBOOKED`: "a booking changes once" is the airline's own rule, and the article of
    the claim (Art. 21, II gives the right to choose a refund) would be read as its reason.
    """

    model_config = ConfigDict(frozen=True)

    eligible: bool
    basis: RefundBasis
    denial: Denial | None
    amount_cents: int
    article: str | None
    requires_approval: bool


class RebookingAssessment(BaseModel):
    """The verdict on a rebooking request.

    `article` is None for `ALREADY_REFUNDED` and `ALREADY_REBOOKED`: the airline's own rule,
    not an article of the Resolution (see `RefundAssessment`).
    """

    model_config = ConfigDict(frozen=True)

    eligible: bool
    denial: Denial | None
    article: str | None


_BASIS_ARTICLE = {
    RefundBasis.DELAY: ART_DELAY,
    RefundBasis.CANCELLATION: ART_CANCELLATION,
    RefundBasis.WITHDRAWAL: ART_WITHDRAWAL,
}


def _status_denial(booking: Booking) -> Denial | None:
    """The denial for a booking already refunded or rebooked; None when it is CONFIRMED.

    These two denials are the airline's rule (a booking changes once), not ANAC's, so the
    assessments that carry them have no article.
    """
    if booking.status == BookingStatus.REFUNDED:
        return Denial.ALREADY_REFUNDED
    if booking.status == BookingStatus.REBOOKED:
        return Denial.ALREADY_REBOOKED
    return None


def _refund_denied(basis: RefundBasis, denial: Denial, article: str | None) -> RefundAssessment:
    return RefundAssessment(
        eligible=False,
        basis=basis,
        denial=denial,
        amount_cents=0,
        article=article,
        requires_approval=False,
    )


def _refund_denial(
    booking: Booking, basis: RefundBasis, now: datetime
) -> tuple[Denial, str] | None:
    """The first check that fails, with the article behind it; None when the claim holds."""
    flight = booking.flight
    if basis == RefundBasis.DELAY:
        if flight.status == FlightStatus.ON_TIME:
            return Denial.FLIGHT_NOT_DISRUPTED, ART_DELAY
        if flight.status == FlightStatus.CANCELLED:
            return Denial.BASIS_MISMATCH, ART_DELAY
        if flight.delay_minutes <= DELAY_RIGHT_THRESHOLD_MINUTES:
            return Denial.DELAY_NOT_OVER_4H, ART_DELAY
    elif basis == RefundBasis.CANCELLATION:
        if flight.status == FlightStatus.ON_TIME:
            return Denial.FLIGHT_NOT_DISRUPTED, ART_CANCELLATION
        if flight.status == FlightStatus.DELAYED:
            return Denial.BASIS_MISMATCH, ART_CANCELLATION
    elif basis == RefundBasis.WITHDRAWAL:
        # Art. 11 counts from the passenger receiving the receipt. The fictional airline
        # issues it at purchase, so `purchased_at` stands in for it.
        if now - booking.purchased_at > WITHDRAWAL_WINDOW:
            return Denial.WITHDRAWAL_WINDOW_EXPIRED, ART_WITHDRAWAL
        # Art. 11, parágrafo único says "data de embarque". The project reads "7 dias" as
        # calendar days in Brasília time (all scenario airports are UTC-3): the local date of
        # departure minus the local date of purchase. Stored datetimes stay as they are; only
        # this comparison converts. Why Brasília time: the passenger's "data de embarque" is
        # the local date. See boundary 3 in `docs/rules-map.md`.
        advance = (
            flight.departure.astimezone(BOARDING_DATE_TZ).date()
            - booking.purchased_at.astimezone(BOARDING_DATE_TZ).date()
        )
        if advance.days < WITHDRAWAL_MIN_ADVANCE_DAYS:
            return Denial.WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE, ART_WITHDRAWAL_ADVANCE
    else:
        assert_never(basis)
    return None


def assess_refund(
    booking: Booking, basis: RefundBasis | str, now: datetime, approval_limit_cents: int
) -> RefundAssessment:
    """Decide whether the claimed `basis` entitles the booking to a refund, and how much.

    The refund is always the full fare: the scenarios are single-leg, so the proportional
    refund of art. 30 is not modelled. Needing human approval is a project rule (above
    `approval_limit_cents`), not an ANAC rule. `basis` may be the plain string the model
    sends as a tool argument; an unknown one raises `ValueError`.
    """
    basis = RefundBasis(basis)
    article = _BASIS_ARTICLE[basis]
    status_denial = _status_denial(booking)
    if status_denial is not None:
        return _refund_denied(basis, status_denial, None)

    failure = _refund_denial(booking, basis, now)
    if failure is not None:
        denial, denial_article = failure
        return _refund_denied(basis, denial, denial_article)

    amount_cents = booking.fare_cents
    return RefundAssessment(
        eligible=True,
        basis=basis,
        denial=None,
        amount_cents=amount_cents,
        article=article,
        requires_approval=amount_cents > approval_limit_cents,
    )


def choice_article(booking: Booking) -> str | None:
    """The article that gives the passenger the choice (rebooking, refund, other transport).

    Art. 21 says the airline must offer the three and the passenger chooses: a cancelled flight
    (II) or a delay over 4 hours (I). None when the flight gives no such right. Pure: it looks at
    the flight only, so the caller decides what the booking's status means.
    """
    flight = booking.flight
    if flight.status == FlightStatus.CANCELLED:
        return ART_CANCELLATION
    if (
        flight.status == FlightStatus.DELAYED
        and flight.delay_minutes > DELAY_RIGHT_THRESHOLD_MINUTES
    ):
        return ART_DELAY
    return None


def assess_rebooking(booking: Booking, now: datetime) -> RebookingAssessment:
    """Decide whether the booking may be moved to another flight at no cost (art. 28).

    Same trigger as the refund: a cancellation, or a delay over 4 hours (art. 21).
    `now` is accepted for symmetry with `assess_refund` and is not used.
    """
    status_denial = _status_denial(booking)
    if status_denial is not None:
        return RebookingAssessment(eligible=False, denial=status_denial, article=None)

    flight = booking.flight
    if flight.status == FlightStatus.CANCELLED:
        return RebookingAssessment(eligible=True, denial=None, article=ART_REBOOKING)
    if flight.status == FlightStatus.DELAYED:
        if flight.delay_minutes > DELAY_RIGHT_THRESHOLD_MINUTES:
            return RebookingAssessment(eligible=True, denial=None, article=ART_REBOOKING)
        return RebookingAssessment(
            eligible=False, denial=Denial.DELAY_NOT_OVER_4H, article=ART_DELAY
        )
    return RebookingAssessment(
        eligible=False, denial=Denial.FLIGHT_NOT_DISRUPTED, article=ART_DISRUPTION
    )


def _require_confirmed(booking: Booking) -> None:
    if booking.status != BookingStatus.CONFIRMED:
        raise ValueError(f"booking {booking.code} is {booking.status}, expected CONFIRMED")


def apply_rebooking(booking: Booking, new_flight: Flight) -> Booking:
    """A copy of the booking moved to `new_flight`; raises if it is not CONFIRMED."""
    _require_confirmed(booking)
    return booking.model_copy(update={"flight": new_flight, "status": BookingStatus.REBOOKED})


def apply_refund(booking: Booking) -> Booking:
    """A copy of the booking marked REFUNDED; raises if it is not CONFIRMED."""
    _require_confirmed(booking)
    return booking.model_copy(update={"status": BookingStatus.REFUNDED})
