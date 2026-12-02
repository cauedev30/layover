from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from layover.domain.models import (
    AIRLINE_NAME,
    Booking,
    BookingStatus,
    Flight,
    FlightStatus,
)


def _flight(**overrides) -> Flight:
    data = {
        "number": "LV1001",
        "origin": "GRU",
        "destination": "SDU",
        "departure": datetime(2026, 12, 10, 14, 30, tzinfo=UTC),
        "status": FlightStatus.DELAYED,
        "delay_minutes": 95,
    }
    return Flight(**{**data, **overrides})


def _booking(**overrides) -> Booking:
    data = {
        "code": "ABC123",
        "passenger_name": "Maria Souza",
        "flight": _flight(),
        "fare_cents": 45_000,
        "purchased_at": datetime(2026, 11, 1, 9, 0, tzinfo=UTC),
        "status": BookingStatus.CONFIRMED,
    }
    return Booking(**{**data, **overrides})


def test_airline_name():
    assert AIRLINE_NAME == "Layover Linhas Aéreas"


def test_enum_values_equal_member_names():
    assert [s.value for s in FlightStatus] == ["ON_TIME", "DELAYED", "CANCELLED"]
    assert [s.value for s in BookingStatus] == ["CONFIRMED", "REBOOKED", "REFUNDED"]


def test_booking_round_trips_through_json_unchanged():
    booking = _booking()

    payload = booking.model_dump(mode="json")
    restored = Booking.model_validate(payload)

    assert restored == booking
    assert payload["status"] == "CONFIRMED"
    assert payload["flight"]["status"] == "DELAYED"


def test_naive_departure_is_rejected():
    with pytest.raises(ValidationError):
        _flight(departure=datetime(2026, 12, 10, 14, 30))


def test_naive_purchased_at_is_rejected():
    with pytest.raises(ValidationError):
        _booking(purchased_at=datetime(2026, 11, 1, 9, 0))


def test_models_are_immutable():
    booking = _booking()
    with pytest.raises(ValidationError):
        booking.status = BookingStatus.REFUNDED
    with pytest.raises(ValidationError):
        booking.flight.delay_minutes = 0


def test_negative_delay_is_rejected():
    with pytest.raises(ValidationError):
        _flight(delay_minutes=-1)


def test_negative_fare_is_rejected():
    with pytest.raises(ValidationError):
        _booking(fare_cents=-1)
