"""The limits that let the public demo call a paid model: how many `live` conversations a day, how
many conversations one visitor may start, and how long a conversation may go on.

Past a limit a visitor is never blocked from the demo. The one thing that changes is the mode of the
**new** conversation: it is born `scripted`, which costs nothing. A conversation born `live` stays
`live` (its `mode` is a column), so the daily cap never cuts a conversation in the middle. The only
hard stop is the turn limit, which ends a conversation that goes on for too long.

The day turns at 00:00 UTC, and the counts are queries on the `conversations` table, so every
process of the API sees the same numbers.
"""

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Protocol

from layover.config import Mode, Settings


class TurnLimitReached(Exception):
    """The conversation already has the most passenger messages the demo takes."""


class _Counts(Protocol):
    """What the guard needs from `ConversationStore`: the two counting queries."""

    def count_since(self, since: datetime, mode: Mode | None = None) -> int: ...

    def count_by_ip_since(self, ip_hash: str, since: datetime) -> int: ...


@dataclass(frozen=True)
class DemoLimits:
    """The three numbers of the demo, from `Settings`."""

    daily_cap: int
    per_ip_cap: int
    max_turns: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "DemoLimits":
        return cls(
            daily_cap=settings.daily_conversation_cap,
            per_ip_cap=settings.per_ip_conversation_cap,
            max_turns=settings.max_turns,
        )


def hash_ip(ip: str, salt: str) -> str:
    """The visitor's IP as a keyed hash (HMAC-SHA256, hex).

    The plain address is never stored or logged: only this value is written with the conversation,
    and the salt keeps anyone from reversing it by trying every address.
    """
    return hmac.new(salt.encode(), ip.encode(), sha256).hexdigest()


class LimitGuard:
    """Decides the mode of a new conversation and whether a conversation may take one more turn."""

    def __init__(
        self, conversations: _Counts, limits: DemoLimits, clock: Callable[[], datetime]
    ) -> None:
        self._conversations = conversations
        self._limits = limits
        self._clock = clock
        # The one thing kept in Python between calls (`service.py` keeps nothing else): the UTC day
        # on which OpenAI said the credit was over. On purpose in memory: a restarted process (the
        # container sleeps and wakes) finds out again with a single failed call, and a table for
        # it would be one more thing to keep right.
        self._exhausted_on: date | None = None

    def mode_for_new_conversation(
        self, ip_hash: str | None, conversations: _Counts | None = None
    ) -> Mode:
        """`LIVE` while under both caps and the credit is not exhausted; otherwise `SCRIPTED`.

        The daily cap counts today's `LIVE` conversations; the per-visitor cap counts all the
        conversations of this hash today, whatever their mode. Without a hash (`ip_hash` is None)
        there is no per-visitor cap.

        Counting and then creating are two steps, so requests at the same moment could all read the
        count from before any of them. Who creates passes the store of an
        `ConversationStore.exclusive()` block as `conversations`, and creates inside that block.
        """
        conversations = conversations or self._conversations
        now = self._clock().astimezone(UTC)
        if self._exhausted_on == now.date():
            return Mode.SCRIPTED
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if conversations.count_since(day_start, Mode.LIVE) >= self._limits.daily_cap:
            return Mode.SCRIPTED
        if (
            ip_hash is not None
            and conversations.count_by_ip_since(ip_hash, day_start) >= self._limits.per_ip_cap
        ):
            return Mode.SCRIPTED
        return Mode.LIVE

    def check_turn(self, turns_so_far: int) -> None:
        """Raises `TurnLimitReached` when the conversation already has `max_turns` messages."""
        if turns_so_far >= self._limits.max_turns:
            raise TurnLimitReached(turns_so_far)

    def live_exhausted(self) -> None:
        """OpenAI says the credit is over: new conversations are `SCRIPTED` until 00:00 UTC."""
        self._exhausted_on = self._clock().astimezone(UTC).date()
