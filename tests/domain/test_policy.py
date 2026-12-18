from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import pytest

from layover.domain.models import Booking, BookingStatus, FlightStatus
from layover.domain.policy import (
    ART_CANCELLATION,
    ART_DELAY,
    ART_DISRUPTION,
    ART_REBOOKING,
    ART_WITHDRAWAL,
    ART_WITHDRAWAL_ADVANCE,
    WITHDRAWAL_WINDOW,
    Denial,
    RebookingAssessment,
    RefundAssessment,
    RefundBasis,
    apply_rebooking,
    apply_refund,
    assess_rebooking,
    assess_refund,
    choice_article,
)
from layover.domain.scenarios import alternative_flights, build_booking, make_booking

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
# Brasília is UTC-3 all year (no daylight saving since 2019); an explicit offset keeps the
# tests independent of the tz database.
BRT = timezone(timedelta(hours=-3))
# Midnight in Brasília (03:00 UTC), so a purchase one hour earlier falls late on the previous
# local day.
NOW_MIDNIGHT = datetime(2026, 12, 2, 0, 0, tzinfo=BRT)
# The same instant written in UTC: a booking built from it keeps UTC datetimes, so only the
# conversion inside the policy (not the stored offset) can produce Brasília dates.
NOW_MIDNIGHT_UTC = NOW_MIDNIGHT.astimezone(UTC)
LIMIT = 50_000


@dataclass(frozen=True)
class RefundCase:
    id: str
    basis: RefundBasis
    booking: Booking
    eligible: bool
    article: str | None
    amount_cents: int = 0
    requires_approval: bool = False
    denial: Denial | None = None
    now: datetime = NOW


def _delay(minutes: int, fare_cents: int = 124_000) -> Booking:
    return make_booking(
        NOW,
        delay_minutes=minutes,
        fare_cents=fare_cents,
        purchased_hours_ago=720,
        departs_in_days=1,
    )


def _cancelled() -> Booking:
    return make_booking(
        NOW, cancelled=True, fare_cents=89_000, purchased_hours_ago=720, departs_in_days=1
    )


def _withdrawal(purchased_hours_ago: float, departs_in_days: float = 15) -> Booking:
    return make_booking(
        NOW,
        fare_cents=38_000,
        purchased_hours_ago=purchased_hours_ago,
        departs_in_days=departs_in_days,
    )


def _calendar_booking(departs_in_hours: float) -> Booking:
    """Bought 23:00 Brasília on 1 Dec (one hour before `NOW_MIDNIGHT`), inside the 24 h window."""
    return make_booking(
        NOW_MIDNIGHT,
        fare_cents=38_000,
        purchased_hours_ago=1,
        departs_in_days=departs_in_hours / 24,
    )


def _with_status(booking: Booking, status: BookingStatus) -> Booking:
    return booking.model_copy(update={"status": status})


# Departure 8 Dec 00:30 Brasília: 7 local days after the 1 Dec purchase, yet only 145.5 h later.
# A 168-hour rule would deny this row, so it proves calendar dates are compared.
_SEVEN_CALENDAR_DAYS = _calendar_booking(departs_in_hours=144.5)
# Departure 7 Dec 23:30 Brasília: 6 local days after the purchase.
_SIX_CALENDAR_DAYS = _calendar_booking(departs_in_hours=143.5)
# Bought 1 Dec 22:00 Brasília (2 Dec 01:00 UTC), departs 8 Dec 10:00 Brasília (13:00 UTC): 7
# local days, but only 6 UTC dates apart. Eligible only if dates are read in Brasília time.
_SEVEN_LOCAL_DAYS_SIX_UTC_DAYS = make_booking(
    NOW_MIDNIGHT,
    fare_cents=38_000,
    purchased_hours_ago=2,
    departs_in_days=154 / 24,
)
# The same instants stored in UTC (2 Dec 01:00 and 8 Dec 13:00). Without the conversion to
# Brasília time, `.date()` would read 2 Dec and 8 Dec: 6 days, a wrong denial.
_SEVEN_LOCAL_DAYS_SIX_UTC_DAYS_STORED_IN_UTC = make_booking(
    NOW_MIDNIGHT_UTC,
    fare_cents=38_000,
    purchased_hours_ago=2,
    departs_in_days=154 / 24,
)

REFUND_CASES = [
    RefundCase(
        "delay-300-min-needs-approval",
        RefundBasis.DELAY,
        _delay(300),
        eligible=True,
        article=ART_DELAY,
        amount_cents=124_000,
        requires_approval=True,
    ),
    RefundCase(
        "delay-exactly-240-min-denied",
        RefundBasis.DELAY,
        _delay(240),
        eligible=False,
        denial=Denial.DELAY_NOT_OVER_4H,
        article=ART_DELAY,
    ),
    RefundCase(
        "delay-241-min-eligible",
        RefundBasis.DELAY,
        _delay(241),
        eligible=True,
        article=ART_DELAY,
        amount_cents=124_000,
        requires_approval=True,
    ),
    RefundCase(
        "delay-40-min-denied",
        RefundBasis.DELAY,
        _delay(40, fare_cents=64_000),
        eligible=False,
        denial=Denial.DELAY_NOT_OVER_4H,
        article=ART_DELAY,
    ),
    RefundCase(
        "cancelled-flight-eligible",
        RefundBasis.CANCELLATION,
        _cancelled(),
        eligible=True,
        article=ART_CANCELLATION,
        amount_cents=89_000,
        requires_approval=True,
    ),
    RefundCase(
        "withdrawal-20h-small-fare-no-approval",
        RefundBasis.WITHDRAWAL,
        _withdrawal(20),
        eligible=True,
        article=ART_WITHDRAWAL,
        amount_cents=38_000,
    ),
    RefundCase(
        "withdrawal-exactly-24h-eligible",
        RefundBasis.WITHDRAWAL,
        _withdrawal(24),
        eligible=True,
        article=ART_WITHDRAWAL,
        amount_cents=38_000,
    ),
    RefundCase(
        "withdrawal-24h-1min-denied",
        RefundBasis.WITHDRAWAL,
        _withdrawal(24 + 1 / 60),
        eligible=False,
        denial=Denial.WITHDRAWAL_WINDOW_EXPIRED,
        article=ART_WITHDRAWAL,
    ),
    RefundCase(
        "withdrawal-25h-denied",
        RefundBasis.WITHDRAWAL,
        _withdrawal(25),
        eligible=False,
        denial=Denial.WITHDRAWAL_WINDOW_EXPIRED,
        article=ART_WITHDRAWAL,
    ),
    RefundCase(
        "withdrawal-7-calendar-days-eligible",
        RefundBasis.WITHDRAWAL,
        _SEVEN_CALENDAR_DAYS,
        eligible=True,
        article=ART_WITHDRAWAL,
        amount_cents=38_000,
        now=NOW_MIDNIGHT,
    ),
    RefundCase(
        "withdrawal-7-local-days-but-6-utc-days-eligible",
        RefundBasis.WITHDRAWAL,
        _SEVEN_LOCAL_DAYS_SIX_UTC_DAYS,
        eligible=True,
        article=ART_WITHDRAWAL,
        amount_cents=38_000,
        now=NOW_MIDNIGHT,
    ),
    RefundCase(
        "withdrawal-7-local-days-stored-in-utc-eligible",
        RefundBasis.WITHDRAWAL,
        _SEVEN_LOCAL_DAYS_SIX_UTC_DAYS_STORED_IN_UTC,
        eligible=True,
        article=ART_WITHDRAWAL,
        amount_cents=38_000,
        now=NOW_MIDNIGHT_UTC,
    ),
    RefundCase(
        "withdrawal-6-calendar-days-denied",
        RefundBasis.WITHDRAWAL,
        _SIX_CALENDAR_DAYS,
        eligible=False,
        denial=Denial.WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE,
        article=ART_WITHDRAWAL_ADVANCE,
        now=NOW_MIDNIGHT,
    ),
    RefundCase(
        "amount-exactly-at-limit-no-approval",
        RefundBasis.DELAY,
        _delay(300, fare_cents=LIMIT),
        eligible=True,
        article=ART_DELAY,
        amount_cents=LIMIT,
    ),
    RefundCase(
        "amount-one-cent-over-limit-needs-approval",
        RefundBasis.DELAY,
        _delay(300, fare_cents=LIMIT + 1),
        eligible=True,
        article=ART_DELAY,
        amount_cents=LIMIT + 1,
        requires_approval=True,
    ),
    RefundCase(
        "delay-claimed-on-time-flight-denied",
        RefundBasis.DELAY,
        _delay(0),
        eligible=False,
        denial=Denial.FLIGHT_NOT_DISRUPTED,
        article=ART_DELAY,
    ),
    RefundCase(
        "delay-claimed-on-cancelled-flight-denied",
        RefundBasis.DELAY,
        _cancelled(),
        eligible=False,
        denial=Denial.BASIS_MISMATCH,
        article=ART_DELAY,
    ),
    RefundCase(
        "cancellation-claimed-on-delayed-flight-denied",
        RefundBasis.CANCELLATION,
        _delay(300),
        eligible=False,
        denial=Denial.BASIS_MISMATCH,
        article=ART_CANCELLATION,
    ),
    RefundCase(
        "cancellation-claimed-on-short-delay-denied",
        RefundBasis.CANCELLATION,
        _delay(40, fare_cents=64_000),
        eligible=False,
        denial=Denial.BASIS_MISMATCH,
        article=ART_CANCELLATION,
    ),
    RefundCase(
        "cancellation-claimed-on-time-flight-denied",
        RefundBasis.CANCELLATION,
        _delay(0),
        eligible=False,
        denial=Denial.FLIGHT_NOT_DISRUPTED,
        article=ART_CANCELLATION,
    ),
    RefundCase(
        "already-refunded-denied",
        RefundBasis.DELAY,
        _with_status(_delay(300), BookingStatus.REFUNDED),
        eligible=False,
        denial=Denial.ALREADY_REFUNDED,
        article=None,
    ),
    RefundCase(
        "already-rebooked-denied",
        RefundBasis.CANCELLATION,
        _with_status(_cancelled(), BookingStatus.REBOOKED),
        eligible=False,
        denial=Denial.ALREADY_REBOOKED,
        article=None,
    ),
    RefundCase(
        "already-refunded-wins-over-expired-window",
        RefundBasis.WITHDRAWAL,
        _with_status(_withdrawal(25), BookingStatus.REFUNDED),
        eligible=False,
        denial=Denial.ALREADY_REFUNDED,
        article=None,
    ),
]


@pytest.mark.parametrize("case", REFUND_CASES, ids=lambda case: case.id)
def test_assess_refund(case: RefundCase):
    result = assess_refund(case.booking, case.basis, case.now, LIMIT)

    assert result == RefundAssessment(
        eligible=case.eligible,
        basis=case.basis,
        denial=case.denial,
        amount_cents=case.amount_cents,
        article=case.article,
        requires_approval=case.requires_approval,
    )


@pytest.mark.parametrize(
    ("scenario_id", "basis"),
    [
        ("delay-5h", RefundBasis.DELAY),
        ("cancelled", RefundBasis.CANCELLATION),
        ("withdrawal-24h", RefundBasis.WITHDRAWAL),
    ],
)
def test_a_plain_string_basis_gives_the_same_assessment_as_the_enum(
    scenario_id: str, basis: RefundBasis
):
    booking = build_booking(scenario_id, NOW)

    from_string = assess_refund(booking, basis.value, NOW, LIMIT)

    assert from_string == assess_refund(booking, basis, NOW, LIMIT)
    assert from_string.eligible
    assert from_string.basis is basis


def test_an_unknown_basis_string_raises():
    with pytest.raises(ValueError, match="WEATHER"):
        assess_refund(build_booking("delay-5h", NOW), "WEATHER", NOW, LIMIT)


def test_delay_and_cancellation_do_not_depend_on_the_clock():
    far_future = datetime(2030, 1, 1, tzinfo=UTC)

    assert assess_refund(_delay(300), RefundBasis.DELAY, far_future, LIMIT).eligible
    assert assess_refund(_cancelled(), RefundBasis.CANCELLATION, far_future, LIMIT).eligible


def test_article_constants_follow_the_rules_map():
    assert ART_DELAY == "Art. 21, I"
    assert ART_CANCELLATION == "Art. 21, II"
    assert ART_DISRUPTION == "Art. 21"
    assert ART_WITHDRAWAL == "Art. 11"
    assert ART_WITHDRAWAL_ADVANCE == "Art. 11, parágrafo único"
    assert ART_REBOOKING == "Art. 28"


def _local_date(moment: datetime):
    return moment.astimezone(BRT).date()


def test_calendar_rows_really_disagree_with_a_168_hour_rule():
    purchased_at = _SEVEN_CALENDAR_DAYS.purchased_at
    departure = _SEVEN_CALENDAR_DAYS.flight.departure

    assert _local_date(departure) - _local_date(purchased_at) == timedelta(days=7)
    assert departure - purchased_at < timedelta(days=7)
    six_departure = _SIX_CALENDAR_DAYS.flight.departure
    assert _local_date(six_departure) - _local_date(purchased_at) == timedelta(days=6)


@pytest.mark.parametrize(
    ("booking", "now"),
    [
        (_SEVEN_LOCAL_DAYS_SIX_UTC_DAYS, NOW_MIDNIGHT),
        (_SEVEN_LOCAL_DAYS_SIX_UTC_DAYS_STORED_IN_UTC, NOW_MIDNIGHT_UTC),
    ],
    ids=["stored-in-brt", "stored-in-utc"],
)
def test_timezone_rows_really_disagree_between_brasilia_and_utc_dates(booking: Booking, now):
    purchased_at = booking.purchased_at
    departure = booking.flight.departure

    assert _local_date(departure) - _local_date(purchased_at) == timedelta(days=7)
    assert departure.astimezone(UTC).date() - purchased_at.astimezone(UTC).date() == timedelta(
        days=6
    )
    assert now - purchased_at < WITHDRAWAL_WINDOW


def test_the_utc_timezone_row_keeps_utc_datetimes():
    booking = _SEVEN_LOCAL_DAYS_SIX_UTC_DAYS_STORED_IN_UTC

    assert booking.purchased_at.utcoffset() == timedelta(0)
    assert booking.flight.departure.utcoffset() == timedelta(0)
    assert booking.purchased_at == datetime(2026, 12, 2, 1, 0, tzinfo=UTC)
    assert booking.flight.departure == datetime(2026, 12, 8, 13, 0, tzinfo=UTC)


@dataclass(frozen=True)
class RebookingCase:
    id: str
    booking: Booking
    eligible: bool
    article: str | None
    denial: Denial | None = None


REBOOKING_CASES = [
    RebookingCase(
        "delay-40-min-denied",
        _delay(40, fare_cents=64_000),
        eligible=False,
        denial=Denial.DELAY_NOT_OVER_4H,
        article=ART_DELAY,
    ),
    RebookingCase(
        "delay-exactly-240-min-denied",
        _delay(240),
        eligible=False,
        denial=Denial.DELAY_NOT_OVER_4H,
        article=ART_DELAY,
    ),
    RebookingCase("delay-241-min-eligible", _delay(241), eligible=True, article=ART_REBOOKING),
    RebookingCase("delay-300-min-eligible", _delay(300), eligible=True, article=ART_REBOOKING),
    RebookingCase("cancelled-eligible", _cancelled(), eligible=True, article=ART_REBOOKING),
    RebookingCase(
        "on-time-flight-denied",
        _delay(0),
        eligible=False,
        denial=Denial.FLIGHT_NOT_DISRUPTED,
        article=ART_DISRUPTION,
    ),
    RebookingCase(
        "already-refunded-denied",
        _with_status(_cancelled(), BookingStatus.REFUNDED),
        eligible=False,
        denial=Denial.ALREADY_REFUNDED,
        article=None,
    ),
    RebookingCase(
        "already-rebooked-denied",
        _with_status(_cancelled(), BookingStatus.REBOOKED),
        eligible=False,
        denial=Denial.ALREADY_REBOOKED,
        article=None,
    ),
]


@pytest.mark.parametrize("case", REBOOKING_CASES, ids=lambda case: case.id)
def test_assess_rebooking(case: RebookingCase):
    result = assess_rebooking(case.booking, NOW)

    assert result == RebookingAssessment(
        eligible=case.eligible, denial=case.denial, article=case.article
    )


def test_a_status_denial_is_the_airlines_rule_and_carries_no_article():
    # "Once rebooked, no refund" is the airline's own rule: citing Art. 21 (which gives the right
    # to choose a refund) for it would tell the passenger the opposite of the Resolution.
    refund_after_rebooking = assess_refund(
        _with_status(_cancelled(), BookingStatus.REBOOKED), RefundBasis.CANCELLATION, NOW, LIMIT
    )
    refund_after_refund = assess_refund(
        _with_status(_delay(300), BookingStatus.REFUNDED), RefundBasis.DELAY, NOW, LIMIT
    )
    rebooking_after_refund = assess_rebooking(
        _with_status(_cancelled(), BookingStatus.REFUNDED), NOW
    )
    rebooking_after_rebooking = assess_rebooking(
        _with_status(_cancelled(), BookingStatus.REBOOKED), NOW
    )

    assert refund_after_rebooking.denial == Denial.ALREADY_REBOOKED
    assert refund_after_rebooking.article is None
    assert refund_after_refund.denial == Denial.ALREADY_REFUNDED
    assert refund_after_refund.article is None
    assert rebooking_after_refund.denial == Denial.ALREADY_REFUNDED
    assert rebooking_after_refund.article is None
    assert rebooking_after_rebooking.denial == Denial.ALREADY_REBOOKED
    assert rebooking_after_rebooking.article is None


def test_the_other_denials_and_the_eligible_verdicts_keep_their_article():
    delay_240 = assess_refund(_delay(240), RefundBasis.DELAY, NOW, LIMIT)
    eligible = assess_refund(_delay(300), RefundBasis.DELAY, NOW, LIMIT)
    rebooking_denied = assess_rebooking(_delay(40, fare_cents=64_000), NOW)
    rebooking_ok = assess_rebooking(_cancelled(), NOW)

    assert delay_240.denial == Denial.DELAY_NOT_OVER_4H
    assert delay_240.article == ART_DELAY
    assert eligible.article == ART_DELAY
    assert rebooking_denied.article == ART_DELAY
    assert rebooking_ok.article == ART_REBOOKING


def test_apply_rebooking_returns_a_rebooked_copy_on_the_new_flight():
    booking = _cancelled()
    new_flight = alternative_flights(booking, NOW)[0]

    rebooked = apply_rebooking(booking, new_flight)

    assert rebooked.status == BookingStatus.REBOOKED
    assert rebooked.flight == new_flight
    assert rebooked.code == booking.code
    assert rebooked.fare_cents == booking.fare_cents
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.flight.status == FlightStatus.CANCELLED


def test_apply_refund_returns_a_refunded_copy():
    booking = _delay(300)

    refunded = apply_refund(booking)

    assert refunded.status == BookingStatus.REFUNDED
    assert refunded.flight == booking.flight
    assert booking.status == BookingStatus.CONFIRMED


@pytest.mark.parametrize("status", [BookingStatus.REBOOKED, BookingStatus.REFUNDED])
def test_apply_functions_refuse_a_booking_that_is_not_confirmed(status: BookingStatus):
    booking = _with_status(_cancelled(), status)
    new_flight = alternative_flights(booking, NOW)[0]

    with pytest.raises(ValueError, match="CONFIRMED"):
        apply_refund(booking)
    with pytest.raises(ValueError, match="CONFIRMED"):
        apply_rebooking(booking, new_flight)


@pytest.mark.parametrize(
    ("booking", "article"),
    [
        (_cancelled(), ART_CANCELLATION),
        (_delay(241), ART_DELAY),
        (_delay(300), ART_DELAY),
        (_delay(240), None),
        (_delay(180), None),
        (_delay(0), None),
    ],
    ids=["cancelled", "delay-241", "delay-300", "delay-240-limit", "delay-180", "on-time"],
)
def test_choice_article_is_the_article_that_gives_the_passenger_the_choice(
    booking: Booking, article: str | None
):
    assert choice_article(booking) == article
