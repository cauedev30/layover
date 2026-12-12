"""The demo's limits: the mode of a new conversation, and the turn that is one too many."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from layover.config import Mode, Settings
from layover.limits import DemoLimits, LimitGuard, TurnLimitReached, hash_ip

NOON = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = NOON) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeConversations:
    """The two counting methods of `ConversationStore`, over a list of (created_at, mode, hash)."""

    def __init__(self) -> None:
        self.rows: list[tuple[datetime, Mode, str | None]] = []
        self.queries = 0

    def add(self, created_at: datetime, mode: Mode, ip_hash: str | None = None, times: int = 1):
        self.rows += [(created_at, mode, ip_hash)] * times

    def count_since(self, since: datetime, mode: Mode | None = None) -> int:
        self.queries += 1
        return sum(at >= since and (mode is None or m is mode) for at, m, _ in self.rows)

    def count_by_ip_since(self, ip_hash: str, since: datetime) -> int:
        self.queries += 1
        return sum(at >= since and h == ip_hash for at, _, h in self.rows)


def _guard(store: FakeConversations, clock: Clock, *, daily=30, per_ip=15, turns=12) -> LimitGuard:
    limits = DemoLimits(daily_cap=daily, per_ip_cap=per_ip, max_turns=turns)
    return LimitGuard(store, limits, clock)  # type: ignore[arg-type]


def test_limits_are_frozen_and_read_from_the_settings():
    limits = DemoLimits.from_settings(
        Settings(_env_file=None, daily_conversation_cap=4, per_ip_conversation_cap=3, max_turns=2)
    )

    assert limits == DemoLimits(daily_cap=4, per_ip_cap=3, max_turns=2)
    with pytest.raises(AttributeError):
        limits.daily_cap = 1  # type: ignore[misc]


def test_a_new_conversation_is_live_while_under_both_caps():
    store, clock = FakeConversations(), Clock()
    store.add(NOON, Mode.LIVE, "me", times=14)

    assert _guard(store, clock).mode_for_new_conversation("me") is Mode.LIVE


def test_the_31st_live_conversation_of_the_day_is_born_scripted():
    store, clock = FakeConversations(), Clock()
    store.add(NOON - timedelta(hours=1), Mode.LIVE, times=29)
    guard = _guard(store, clock)

    assert guard.mode_for_new_conversation(None) is Mode.LIVE  # the 30th
    store.add(NOON, Mode.LIVE)
    assert guard.mode_for_new_conversation(None) is Mode.SCRIPTED  # the 31st


def test_scripted_conversations_do_not_count_for_the_daily_cap():
    store, clock = FakeConversations(), Clock()
    store.add(NOON, Mode.SCRIPTED, times=500)

    assert _guard(store, clock).mode_for_new_conversation(None) is Mode.LIVE


def test_the_16th_conversation_of_one_visitor_is_born_scripted():
    store, clock = FakeConversations(), Clock()
    # Past ones of the visitor count whatever their mode: a scripted one was still asked for.
    store.add(NOON, Mode.LIVE, "me", times=10)
    store.add(NOON, Mode.SCRIPTED, "me", times=5)
    store.add(NOON, Mode.LIVE, "someone-else", times=3)

    guard = _guard(store, clock)

    assert guard.mode_for_new_conversation("me") is Mode.SCRIPTED
    assert guard.mode_for_new_conversation("someone-else") is Mode.LIVE


def test_without_a_visitor_hash_the_per_visitor_cap_is_off_and_not_queried():
    store, clock = FakeConversations(), Clock()
    store.add(NOON, Mode.LIVE, None, times=20)

    assert _guard(store, clock).mode_for_new_conversation(None) is Mode.LIVE
    assert store.queries == 1  # only the daily count


def test_the_next_utc_day_the_counters_are_zero():
    store, clock = FakeConversations(), Clock(datetime(2026, 12, 12, 23, 59, 59, tzinfo=UTC))
    store.add(clock.now, Mode.LIVE, "me", times=30)
    guard = _guard(store, clock)
    assert guard.mode_for_new_conversation("me") is Mode.SCRIPTED

    clock.now = datetime(2026, 12, 13, 0, 0, 0, tzinfo=UTC)

    assert guard.mode_for_new_conversation("me") is Mode.LIVE


def test_the_day_is_the_utc_day_whatever_the_zone_of_the_clock():
    store = FakeConversations()
    store.add(datetime(2026, 12, 13, 0, 30, tzinfo=UTC), Mode.LIVE, times=30)
    # 22:30 on the 12th in Brasília (UTC-3) is 01:30 on the 13th in UTC: the 30 above are today's.
    brasilia = datetime(2026, 12, 12, 22, 30, tzinfo=timezone(timedelta(hours=-3)))

    assert _guard(store, Clock(brasilia)).mode_for_new_conversation(None) is Mode.SCRIPTED


def test_caps_of_zero_close_the_live_mode():
    store, clock = FakeConversations(), Clock()

    assert _guard(store, clock, daily=0).mode_for_new_conversation(None) is Mode.SCRIPTED
    assert _guard(store, clock, per_ip=0).mode_for_new_conversation("me") is Mode.SCRIPTED
    assert _guard(store, clock, per_ip=0).mode_for_new_conversation(None) is Mode.LIVE


def test_an_exhausted_credit_makes_new_conversations_scripted_until_the_next_utc_day():
    store, clock = FakeConversations(), Clock(datetime(2026, 12, 12, 23, 0, tzinfo=UTC))
    guard = _guard(store, clock)
    assert guard.mode_for_new_conversation(None) is Mode.LIVE

    guard.live_exhausted()

    assert guard.mode_for_new_conversation(None) is Mode.SCRIPTED
    queries = store.queries
    assert guard.mode_for_new_conversation("me") is Mode.SCRIPTED
    assert store.queries == queries  # no need to count what is already closed
    clock.now = datetime(2026, 12, 13, 0, 0, tzinfo=UTC)
    assert guard.mode_for_new_conversation(None) is Mode.LIVE


def test_a_guard_of_another_process_does_not_know_about_the_exhaustion():
    # In memory on purpose: a restarted process finds out again with one call.
    store, clock = FakeConversations(), Clock()
    _guard(store, clock).live_exhausted()

    assert _guard(store, clock).mode_for_new_conversation(None) is Mode.LIVE


def test_check_turn_lets_the_12_first_turns_pass_and_stops_the_13th():
    guard = _guard(FakeConversations(), Clock(), turns=12)

    guard.check_turn(0)
    guard.check_turn(11)  # the 12th message is sent
    with pytest.raises(TurnLimitReached):
        guard.check_turn(12)  # the 13th is not
    with pytest.raises(TurnLimitReached):
        guard.check_turn(40)


def test_hash_ip_is_a_keyed_hash_of_the_address():
    first = hash_ip("203.0.113.7", "salt-a")

    assert first == hash_ip("203.0.113.7", "salt-a")
    assert first != hash_ip("203.0.113.8", "salt-a")
    assert first != hash_ip("203.0.113.7", "salt-b")
    assert len(first) == 64 and int(first, 16) >= 0
    assert "203.0.113.7" not in first
