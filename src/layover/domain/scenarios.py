from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from layover.domain.models import Booking, BookingStatus, Flight, FlightStatus


class When(StrEnum):
    """The moment a suggested line makes sense to say, once the lines before it were said."""

    START = "start"
    # A list of alternative flights was shown and the booking is still CONFIRMED.
    FLIGHTS_LISTED = "flights_listed"
    # The booking is REFUNDED: a refund a human rejected never gets here.
    REFUND_DONE = "refund_done"


@dataclass(frozen=True)
class Suggestion:
    """One line the passenger can send, and when it is offered."""

    text: str
    when: When


class Scenario(BaseModel):
    """A demo case the web UI offers; texts are in Portuguese.

    `suggested_messages` is the passenger's side of the conversation, in order: the opening line,
    then the line that follows. The real model solves the two refund cases on the opening line
    ("quero meu dinheiro de volta" is already the choice), so there the second line comes after the
    refund: the money has not arrived and the passenger asks for it again. The scripts do the same.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    description: str
    booking_code: str
    origin: str
    destination: str
    suggested_messages: tuple[str, ...]


@dataclass(frozen=True)
class _Spec:
    """Everything needed to build one scenario's booking, relative to `now`."""

    scenario: Scenario
    suggested_when: tuple[When, ...]
    passenger_name: str
    flight_number: str
    flight_status: FlightStatus
    delay_minutes: int
    fare_cents: int
    departs_in: timedelta
    purchased_ago: timedelta

    def __post_init__(self) -> None:
        if len(self.suggested_when) != len(self.scenario.suggested_messages):
            raise ValueError("one `when` per suggested line")


_SPECS: tuple[_Spec, ...] = (
    _Spec(
        scenario=Scenario(
            id="delay-5h",
            title="Voo atrasou 5 horas",
            description=(
                "Peça o dinheiro de volta. O agente para e espera uma pessoa aprovar: você."
            ),
            booking_code="LAY001",
            origin="GRU",
            destination="REC",
            suggested_messages=(
                "Meu voo atrasou 5 horas, quero meu dinheiro de volta.",
                "Ainda não caiu, pode pagar de novo?",
            ),
        ),
        suggested_when=(When.START, When.REFUND_DONE),
        passenger_name="Helena Duarte",
        flight_number="VOO1001",
        flight_status=FlightStatus.DELAYED,
        delay_minutes=300,
        fare_cents=124_000,
        departs_in=timedelta(hours=1),
        purchased_ago=timedelta(days=30),
    ),
    _Spec(
        scenario=Scenario(
            id="cancelled",
            title="Voo cancelado",
            description=(
                "Escolha entre outro voo e o reembolso. "
                "A troca de passagem o agente faz sem chamar ninguém."
            ),
            booking_code="LAY002",
            origin="CNF",
            destination="POA",
            suggested_messages=(
                "Cancelaram meu voo, preciso chegar a Porto Alegre.",
                "Pode ser o primeiro voo.",
            ),
        ),
        suggested_when=(When.START, When.FLIGHTS_LISTED),
        passenger_name="Rafael Nogueira",
        flight_number="VOO1002",
        flight_status=FlightStatus.CANCELLED,
        delay_minutes=0,
        fare_cents=89_000,
        departs_in=timedelta(hours=1),
        purchased_ago=timedelta(days=30),
    ),
    _Spec(
        scenario=Scenario(
            id="withdrawal-24h",
            title="Arrependimento em 24 horas",
            description=(
                "Valor baixo e direito claro: o agente devolve o dinheiro sem chamar ninguém."
            ),
            booking_code="LAY003",
            origin="SSA",
            destination="BSB",
            suggested_messages=(
                "Comprei a passagem ontem e me arrependi, quero cancelar.",
                "Ainda não caiu, pode pagar de novo?",
            ),
        ),
        suggested_when=(When.START, When.REFUND_DONE),
        passenger_name="Beatriz Carvalho",
        flight_number="VOO1003",
        flight_status=FlightStatus.ON_TIME,
        delay_minutes=0,
        fare_cents=38_000,
        departs_in=timedelta(days=15),
        purchased_ago=timedelta(hours=20),
    ),
    _Spec(
        scenario=Scenario(
            id="delay-40min",
            title="Voo atrasou 40 minutos",
            description="Aqui não há direito a reembolso. Veja o agente dizer não e citar a regra.",
            booking_code="LAY004",
            origin="BSB",
            destination="GRU",
            suggested_messages=(
                "Meu voo atrasou 40 minutos, quero reembolso.",
                "Tenho direito a alguma coisa por esse atraso?",
            ),
        ),
        suggested_when=(When.START, When.START),
        passenger_name="Thiago Menezes",
        flight_number="VOO1004",
        flight_status=FlightStatus.DELAYED,
        delay_minutes=40,
        fare_cents=64_000,
        departs_in=timedelta(minutes=30),
        purchased_ago=timedelta(days=30),
    ),
)

_SPECS_BY_ID = {spec.scenario.id: spec for spec in _SPECS}

_FREE_FLIGHT_PASSENGER = "Camila Ferreira"
_FREE_FLIGHT_NUMBER = "VOO9999"
_FREE_FLIGHT_ROUTE = ("GRU", "SSA")
_FREE_FLIGHT_CODE = "LAY999"

_ALTERNATIVE_NUMBERS = ("VOO7001", "VOO7002", "VOO7003")
# Departures leave on a quarter of an hour, purchases are stamped on a multiple of five minutes.
_DEPARTURE_STEP_MINUTES = 15
_PURCHASE_STEP_MINUTES = 5

_ALTERNATIVE_OFFSETS = (timedelta(hours=2), timedelta(hours=5), timedelta(days=1))


def _round_down(moment: datetime, minutes: int) -> datetime:
    """`moment` moved back to a multiple of `minutes` of the hour, seconds and microseconds zero.

    Round times look like a real schedule (a flight leaves at 11:30, not 11:24). The minute of
    the hour is the same in UTC and in Brasília time, since the offset is whole hours. Aware
    datetimes stay aware.
    """
    return moment.replace(minute=moment.minute - moment.minute % minutes, second=0, microsecond=0)


def _round_up(moment: datetime, minutes: int) -> datetime:
    """`moment` moved forward to a multiple of `minutes` of the hour; one already on it stays.

    Same reason as `_round_down`. Rounding up never moves a time before `moment`, so a flight
    set to leave after `now` still does.
    """
    floor = _round_down(moment, minutes)
    return floor if floor == moment else floor + timedelta(minutes=minutes)


def _build(
    now: datetime,
    *,
    code: str,
    passenger_name: str,
    flight_number: str,
    origin: str,
    destination: str,
    flight_status: FlightStatus,
    delay_minutes: int,
    fare_cents: int,
    departs_in: timedelta,
    purchased_ago: timedelta,
    round_times: bool = False,
) -> Booking:
    departure = now + departs_in
    purchased_at = now - purchased_ago
    if round_times:
        departure = _round_up(departure, _DEPARTURE_STEP_MINUTES)
        purchased_at = _round_down(purchased_at, _PURCHASE_STEP_MINUTES)
    flight = Flight(
        number=flight_number,
        origin=origin,
        destination=destination,
        departure=departure,
        status=flight_status,
        delay_minutes=delay_minutes,
    )
    return Booking(
        code=code,
        passenger_name=passenger_name,
        flight=flight,
        fare_cents=fare_cents,
        purchased_at=purchased_at,
        status=BookingStatus.CONFIRMED,
    )


def suggestions(scenario_id: str) -> tuple[Suggestion, ...]:
    """The scenario's suggested lines with the moment each one is offered; `KeyError` if unknown."""
    spec = _SPECS_BY_ID[scenario_id]
    return tuple(
        Suggestion(text, when)
        for text, when in zip(spec.scenario.suggested_messages, spec.suggested_when, strict=True)
    )


def due_suggestions(
    scenario_id: str,
    said: Iterable[str],
    booking_status: BookingStatus,
    *,
    flights_listed: bool,
) -> list[str]:
    """The line to offer now: the first suggested line the passenger has not sent yet.

    `said` is the text of what the passenger sent, free text included. The opener (the first line)
    counts as said as soon as the passenger sent any message, whatever it was: whoever opens with
    their own words must not be offered the opener afterwards. The other lines count as said when
    their text was sent (trimmed), so a turn of the passenger's own words before the moment of a
    line does not use it up. The line is offered only when its moment has come, and none is left
    after the last one. The list has at most one line; the web takes the first.
    """
    sent = {text.strip() for text in said}
    lines = suggestions(scenario_id)
    pending = lines[1:] if sent else lines
    line = next((line for line in pending if line.text.strip() not in sent), None)
    if line is None:
        return []
    due = {
        When.START: True,
        When.FLIGHTS_LISTED: flights_listed and booking_status == BookingStatus.CONFIRMED,
        When.REFUND_DONE: booking_status == BookingStatus.REFUNDED,
    }[line.when]
    return [line.text] if due else []


def list_scenarios() -> list[Scenario]:
    """The four demo scenarios, in display order."""
    return [spec.scenario for spec in _SPECS]


def build_booking(scenario_id: str, now: datetime) -> Booking:
    """The scenario's booking with every date relative to `now`; `KeyError` if unknown.

    The departure is rounded up to a quarter of an hour and the purchase down to five minutes,
    so the times look like a real schedule. It stays deterministic for a given `now`: the
    service rebuilds the booking later from the stored `created_at`.
    """
    spec = _SPECS_BY_ID[scenario_id]
    return _build(
        now,
        code=spec.scenario.booking_code,
        passenger_name=spec.passenger_name,
        flight_number=spec.flight_number,
        origin=spec.scenario.origin,
        destination=spec.scenario.destination,
        flight_status=spec.flight_status,
        delay_minutes=spec.delay_minutes,
        fare_cents=spec.fare_cents,
        departs_in=spec.departs_in,
        purchased_ago=spec.purchased_ago,
        round_times=True,
    )


def make_booking(
    now: datetime,
    *,
    delay_minutes: int = 0,
    cancelled: bool = False,
    fare_cents: int,
    purchased_hours_ago: float,
    departs_in_days: float,
) -> Booking:
    """A booking outside the four scenarios; the flight status follows the arguments."""
    if cancelled and delay_minutes != 0:
        raise ValueError("a cancelled flight cannot have a delay")
    if cancelled:
        status = FlightStatus.CANCELLED
    elif delay_minutes > 0:
        status = FlightStatus.DELAYED
    else:
        status = FlightStatus.ON_TIME
    origin, destination = _FREE_FLIGHT_ROUTE
    return _build(
        now,
        code=_FREE_FLIGHT_CODE,
        passenger_name=_FREE_FLIGHT_PASSENGER,
        flight_number=_FREE_FLIGHT_NUMBER,
        origin=origin,
        destination=destination,
        flight_status=status,
        delay_minutes=delay_minutes,
        fare_cents=fare_cents,
        departs_in=timedelta(days=departs_in_days),
        purchased_ago=timedelta(hours=purchased_hours_ago),
    )


def alternative_flights(booking: Booking, now: datetime) -> list[Flight]:
    """Three on-time flights on the booking's route, after `now`, on a quarter of an hour."""
    return [
        Flight(
            number=number,
            origin=booking.flight.origin,
            destination=booking.flight.destination,
            departure=_round_up(now + offset, _DEPARTURE_STEP_MINUTES),
            status=FlightStatus.ON_TIME,
            delay_minutes=0,
        )
        for number, offset in zip(_ALTERNATIVE_NUMBERS, _ALTERNATIVE_OFFSETS, strict=True)
    ]
