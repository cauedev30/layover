from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict

from layover.domain.models import Booking, BookingStatus, Flight, FlightStatus


class Scenario(BaseModel):
    """A demo case the web UI offers; texts are in Portuguese.

    `suggested_messages` is the passenger's side of the conversation, in order: the opening line,
    then the line that follows. The real model solves the two refund cases on the opening line
    ("quero meu dinheiro de volta" is already the choice), so there the second line is the question
    that comes after the refund, and the scripts do the same.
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
    passenger_name: str
    flight_number: str
    flight_status: FlightStatus
    delay_minutes: int
    fare_cents: int
    departs_in: timedelta
    purchased_ago: timedelta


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
                "Em quanto tempo recebo o dinheiro de volta?",
            ),
        ),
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
            description="O agente encontra outro voo e troca a passagem sozinho.",
            booking_code="LAY002",
            origin="CNF",
            destination="POA",
            suggested_messages=(
                "Cancelaram meu voo, preciso chegar a Porto Alegre.",
                "Pode ser o primeiro voo.",
            ),
        ),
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
                "Em quanto tempo recebo o dinheiro de volta?",
            ),
        ),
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
_ALTERNATIVE_OFFSETS = (timedelta(hours=2), timedelta(hours=5), timedelta(days=1))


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
) -> Booking:
    flight = Flight(
        number=flight_number,
        origin=origin,
        destination=destination,
        departure=now + departs_in,
        status=flight_status,
        delay_minutes=delay_minutes,
    )
    return Booking(
        code=code,
        passenger_name=passenger_name,
        flight=flight,
        fare_cents=fare_cents,
        purchased_at=now - purchased_ago,
        status=BookingStatus.CONFIRMED,
    )


def list_scenarios() -> list[Scenario]:
    """The four demo scenarios, in display order."""
    return [spec.scenario for spec in _SPECS]


def build_booking(scenario_id: str, now: datetime) -> Booking:
    """The scenario's booking with every date relative to `now`; `KeyError` if unknown."""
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
    """Three on-time flights on the booking's route, departing after `now`."""
    return [
        Flight(
            number=number,
            origin=booking.flight.origin,
            destination=booking.flight.destination,
            departure=now + offset,
            status=FlightStatus.ON_TIME,
            delay_minutes=0,
        )
        for number, offset in zip(_ALTERNATIVE_NUMBERS, _ALTERNATIVE_OFFSETS, strict=True)
    ]
