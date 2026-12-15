import re
from datetime import UTC, datetime, timedelta

import pytest

from layover.domain.models import BookingStatus, FlightStatus
from layover.domain.scenarios import (
    Scenario,
    alternative_flights,
    build_booking,
    list_scenarios,
    make_booking,
)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def test_list_scenarios_in_table_order():
    scenarios = list_scenarios()

    assert [s.id for s in scenarios] == [
        "delay-5h",
        "cancelled",
        "withdrawal-24h",
        "delay-40min",
    ]
    assert [s.booking_code for s in scenarios] == ["LAY001", "LAY002", "LAY003", "LAY004"]


def test_scenarios_have_portuguese_texts_and_two_passenger_lines():
    for scenario in list_scenarios():
        assert isinstance(scenario, Scenario)
        assert scenario.title
        assert scenario.description
        assert isinstance(scenario.suggested_messages, tuple)
        assert len(scenario.suggested_messages) == 2


@pytest.mark.parametrize(
    ("scenario_id", "lines"),
    [
        (
            "delay-5h",
            (
                "Meu voo atrasou 5 horas, quero meu dinheiro de volta.",
                "Em quanto tempo recebo o dinheiro de volta?",
            ),
        ),
        (
            "cancelled",
            ("Cancelaram meu voo, preciso chegar a Porto Alegre.", "Pode ser o primeiro voo."),
        ),
        (
            "withdrawal-24h",
            (
                "Comprei a passagem ontem e me arrependi, quero cancelar.",
                "Em quanto tempo recebo o dinheiro de volta?",
            ),
        ),
        (
            "delay-40min",
            (
                "Meu voo atrasou 40 minutos, quero reembolso.",
                "Tenho direito a alguma coisa por esse atraso?",
            ),
        ),
    ],
)
def test_the_suggested_lines_follow_what_the_real_model_does(scenario_id, lines):
    # With the real model the refund cases are solved on the first line, so their second line is
    # the question that comes after the refund.
    scenario = next(s for s in list_scenarios() if s.id == scenario_id)

    assert scenario.suggested_messages == lines


@pytest.mark.parametrize(
    ("scenario_id", "description"),
    [
        (
            "delay-5h",
            "Peça o dinheiro de volta. O agente para e espera uma pessoa aprovar: você.",
        ),
        ("cancelled", "O agente encontra outro voo e troca a passagem sozinho."),
        (
            "withdrawal-24h",
            "Valor baixo e direito claro: o agente devolve o dinheiro sem chamar ninguém.",
        ),
        (
            "delay-40min",
            "Aqui não há direito a reembolso. Veja o agente dizer não e citar a regra.",
        ),
    ],
)
def test_descriptions_tell_the_visitor_what_the_agent_will_do(scenario_id, description):
    scenario = next(s for s in list_scenarios() if s.id == scenario_id)

    assert scenario.description == description


@pytest.mark.parametrize(
    ("scenario_id", "code", "flight_status", "delay", "fare_cents", "departs_in", "purchased_ago"),
    [
        (
            "delay-5h",
            "LAY001",
            FlightStatus.DELAYED,
            300,
            124_000,
            timedelta(hours=1),
            timedelta(days=30),
        ),
        (
            "cancelled",
            "LAY002",
            FlightStatus.CANCELLED,
            0,
            89_000,
            timedelta(hours=1),
            timedelta(days=30),
        ),
        (
            "withdrawal-24h",
            "LAY003",
            FlightStatus.ON_TIME,
            0,
            38_000,
            timedelta(days=15),
            timedelta(hours=20),
        ),
        (
            "delay-40min",
            "LAY004",
            FlightStatus.DELAYED,
            40,
            64_000,
            timedelta(minutes=30),
            timedelta(days=30),
        ),
    ],
)
def test_scenario_matches_table(
    scenario_id, code, flight_status, delay, fare_cents, departs_in, purchased_ago
):
    booking = build_booking(scenario_id, NOW)

    assert booking.code == code
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.fare_cents == fare_cents
    assert booking.flight.status == flight_status
    assert booking.flight.delay_minutes == delay
    assert booking.flight.departure == NOW + departs_in
    assert booking.purchased_at == NOW - purchased_ago


def test_scenario_booking_code_matches_built_booking():
    for scenario in list_scenarios():
        assert build_booking(scenario.id, NOW).code == scenario.booking_code


def test_scenarios_use_distinct_routes_and_flight_numbers():
    flights = [build_booking(s.id, NOW).flight for s in list_scenarios()]

    assert len({f.number for f in flights}) == 4
    assert len({(f.origin, f.destination) for f in flights}) == 4
    assert all(re.fullmatch(r"VOO\d{4}", f.number) for f in flights)


def test_unknown_scenario_raises_key_error():
    with pytest.raises(KeyError):
        build_booking("does-not-exist", NOW)


def test_dates_follow_the_clock_passed_in():
    later = NOW + timedelta(days=400)

    booking = build_booking("delay-5h", later)

    assert booking.flight.departure == later + timedelta(hours=1)


def test_make_booking_on_time_by_default():
    booking = make_booking(NOW, fare_cents=50_000, purchased_hours_ago=2, departs_in_days=3)

    assert booking.code == "LAY999"
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.fare_cents == 50_000
    assert booking.flight.status == FlightStatus.ON_TIME
    assert booking.flight.delay_minutes == 0
    assert booking.purchased_at == NOW - timedelta(hours=2)
    assert booking.flight.departure == NOW + timedelta(days=3)


def test_make_booking_with_delay_is_delayed():
    booking = make_booking(
        NOW, delay_minutes=90, fare_cents=1, purchased_hours_ago=1.5, departs_in_days=0.5
    )

    assert booking.flight.status == FlightStatus.DELAYED
    assert booking.flight.delay_minutes == 90
    assert booking.purchased_at == NOW - timedelta(hours=1.5)
    assert booking.flight.departure == NOW + timedelta(hours=12)


def test_make_booking_cancelled():
    booking = make_booking(
        NOW, cancelled=True, fare_cents=1, purchased_hours_ago=1, departs_in_days=1
    )

    assert booking.flight.status == FlightStatus.CANCELLED
    assert booking.flight.delay_minutes == 0


def test_make_booking_cancelled_with_delay_is_rejected():
    with pytest.raises(ValueError):
        make_booking(
            NOW,
            delay_minutes=30,
            cancelled=True,
            fare_cents=1,
            purchased_hours_ago=1,
            departs_in_days=1,
        )


@pytest.mark.parametrize("scenario_id", [s.id for s in list_scenarios()])
def test_alternative_flights_same_route_after_now(scenario_id):
    booking = build_booking(scenario_id, NOW)

    flights = alternative_flights(booking, NOW)

    assert len(flights) == 3
    assert [f.departure for f in flights] == [
        NOW + timedelta(hours=2),
        NOW + timedelta(hours=5),
        NOW + timedelta(days=1),
    ]
    for flight in flights:
        assert (flight.origin, flight.destination) == (
            booking.flight.origin,
            booking.flight.destination,
        )
        assert flight.departure > NOW
        assert flight.status == FlightStatus.ON_TIME
        assert flight.delay_minutes == 0
    numbers = [f.number for f in flights]
    assert len(set(numbers)) == 3
    assert booking.flight.number not in numbers


def test_every_alternative_for_the_cancelled_flight_leaves_after_it():
    booking = build_booking("cancelled", NOW)

    flights = alternative_flights(booking, NOW)

    assert all(flight.departure > booking.flight.departure for flight in flights)


def test_scenario_route_is_the_route_of_its_flight():
    for scenario in list_scenarios():
        flight = build_booking(scenario.id, NOW).flight
        assert (scenario.origin, scenario.destination) == (flight.origin, flight.destination)
