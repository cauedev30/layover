from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

AIRLINE_NAME = "Layover Linhas Aéreas"


class FlightStatus(StrEnum):
    """Operational state of a flight."""

    ON_TIME = "ON_TIME"
    DELAYED = "DELAYED"
    CANCELLED = "CANCELLED"


class BookingStatus(StrEnum):
    """Where a booking stands: still valid, moved to another flight, or paid back."""

    CONFIRMED = "CONFIRMED"
    REBOOKED = "REBOOKED"
    REFUNDED = "REFUNDED"


class Flight(BaseModel):
    """A flight; `delay_minutes` is counted against the contracted `departure`."""

    model_config = ConfigDict(frozen=True)

    number: str
    origin: str
    destination: str
    departure: AwareDatetime
    status: FlightStatus
    delay_minutes: int = Field(ge=0)


class Booking(BaseModel):
    """A passenger's reservation on a flight; money is in integer cents."""

    model_config = ConfigDict(frozen=True)

    code: str
    passenger_name: str
    flight: Flight
    fare_cents: int = Field(ge=0)
    purchased_at: AwareDatetime
    status: BookingStatus
