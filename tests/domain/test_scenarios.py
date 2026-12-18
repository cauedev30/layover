import re
from datetime import UTC, datetime, timedelta

import pytest

from layover.domain.models import BookingStatus, FlightStatus
from layover.domain.policy import RefundBasis, assess_rebooking, assess_refund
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


ROUNDING_NOWS = [
    datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC),
    datetime(2026, 12, 2, 10, 7, 31, tzinfo=UTC),
    datetime(2026, 12, 2, 10, 14, 59, 900_000, tzinfo=UTC),
    datetime(2026, 12, 2, 10, 15, 0, tzinfo=UTC),
    datetime(2026, 12, 2, 23, 58, 12, 345_678, tzinfo=UTC),
    datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC),
]


@pytest.mark.parametrize("now", ROUNDING_NOWS)
@pytest.mark.parametrize("scenario_id", [s.id for s in list_scenarios()])
def test_scenario_times_are_round_like_a_real_schedule(scenario_id, now):
    booking = build_booking(scenario_id, now)

    departure, purchase = booking.flight.departure, booking.purchased_at
    assert departure.minute in {0, 15, 30, 45}
    assert purchase.minute % 5 == 0
    assert departure.second == departure.microsecond == 0
    assert purchase.second == purchase.microsecond == 0
    assert departure.tzinfo is not None and purchase.tzinfo is not None
    assert build_booking(scenario_id, now) == booking


@pytest.mark.parametrize("now", ROUNDING_NOWS)
def test_departure_rounds_up_by_less_than_one_step(now):
    spec_departs_in = {
        "delay-5h": timedelta(hours=1),
        "cancelled": timedelta(hours=1),
        "withdrawal-24h": timedelta(days=15),
        "delay-40min": timedelta(minutes=30),
    }
    for scenario_id, departs_in in spec_departs_in.items():
        departure = build_booking(scenario_id, now).flight.departure
        assert timedelta(0) <= departure - (now + departs_in) < timedelta(minutes=15)


@pytest.mark.parametrize("now", ROUNDING_NOWS)
def test_purchase_rounds_down_by_less_than_one_step(now):
    purchased = build_booking("withdrawal-24h", now).purchased_at

    assert timedelta(0) <= (now - timedelta(hours=20)) - purchased < timedelta(minutes=5)


def test_a_time_already_on_the_step_stays():
    now = datetime(2026, 12, 2, 10, 15, 0, tzinfo=UTC)

    assert build_booking("delay-5h", now).flight.departure == datetime(
        2026, 12, 2, 11, 15, tzinfo=UTC
    )
    assert build_booking("delay-5h", now).purchased_at == datetime(2026, 11, 2, 10, 15, tzinfo=UTC)


def test_rounding_crosses_midnight_forward():
    now = datetime(2026, 12, 2, 23, 58, tzinfo=UTC)

    assert build_booking("delay-40min", now).flight.departure == datetime(
        2026, 12, 3, 0, 30, tzinfo=UTC
    )


@pytest.mark.parametrize("now", ROUNDING_NOWS)
def test_rounding_keeps_each_scenario_on_its_side_of_the_rule(now):
    delay = build_booking("delay-5h", now)
    assert delay.flight.delay_minutes == 300
    assert assess_refund(delay, RefundBasis.DELAY, now, 50_000).eligible
    assert assess_rebooking(delay, now).eligible

    cancelled = build_booking("cancelled", now)
    assert assess_rebooking(cancelled, now).eligible

    withdrawal = build_booking("withdrawal-24h", now)
    assessment = assess_refund(withdrawal, RefundBasis.WITHDRAWAL, now, 50_000)
    assert assessment.eligible
    assert assessment.denial is None
    assert withdrawal.flight.departure - withdrawal.purchased_at >= timedelta(days=7)

    short = build_booking("delay-40min", now)
    assert short.flight.delay_minutes == 40
    assert not assess_rebooking(short, now).eligible
    assert not assess_refund(short, RefundBasis.DELAY, now, 50_000).eligible


@pytest.mark.parametrize("now", ROUNDING_NOWS)
def test_alternative_flights_leave_on_round_minutes_after_now_in_order(now):
    booking = build_booking("cancelled", now)

    flights = alternative_flights(booking, now)

    departures = [f.departure for f in flights]
    assert all(d.minute in {0, 15, 30, 45} for d in departures)
    assert all(d.second == d.microsecond == 0 for d in departures)
    assert all(d > now for d in departures)
    assert departures == sorted(departures)
    assert len(set(departures)) == 3
    for departure, offset in zip(
        departures, (timedelta(hours=2), timedelta(hours=5), timedelta(days=1)), strict=True
    ):
        assert timedelta(0) <= departure - (now + offset) < timedelta(minutes=15)


def test_make_booking_does_not_round():
    now = datetime(2026, 12, 2, 10, 7, 31, tzinfo=UTC)

    booking = make_booking(now, fare_cents=1, purchased_hours_ago=24, departs_in_days=7)

    assert booking.purchased_at == now - timedelta(hours=24)
    assert booking.flight.departure == now + timedelta(days=7)
