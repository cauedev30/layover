from datetime import UTC, datetime, timedelta

import pytest
from psycopg_pool import ConnectionPool

from layover.config import Mode
from layover.storage.conversations import Conversation, ConversationStore

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _conversation(
    conversation_id: str,
    *,
    created_at: datetime = NOW,
    mode: Mode = Mode.SCRIPTED,
    ip_hash: str | None = None,
) -> Conversation:
    return Conversation(
        id=conversation_id,
        scenario_id="delay-5h",
        mode=mode,
        ip_hash=ip_hash,
        created_at=created_at,
    )


def test_create_then_get_gives_back_an_equal_conversation(pool: ConnectionPool):
    store = ConversationStore(pool)
    conversation = _conversation("c1", mode=Mode.LIVE, ip_hash="abc")

    store.create(conversation)

    assert store.get("c1") == conversation
    assert ConversationStore(pool).get("c1") == conversation


def test_get_an_unknown_id_gives_none(pool: ConnectionPool):
    assert ConversationStore(pool).get("nope") is None


def test_create_keeps_a_missing_ip_hash_as_none(pool: ConnectionPool):
    store = ConversationStore(pool)
    store.create(_conversation("c1", ip_hash=None))

    stored = store.get("c1")
    assert stored is not None
    assert stored.ip_hash is None


def test_count_since_includes_the_boundary_and_leaves_older_rows_out(pool: ConnectionPool):
    store = ConversationStore(pool)
    store.create(_conversation("old", created_at=NOW - timedelta(seconds=1)))
    store.create(_conversation("edge", created_at=NOW))
    store.create(_conversation("new", created_at=NOW + timedelta(hours=1)))

    assert store.count_since(NOW) == 2
    assert store.count_since(NOW - timedelta(days=1)) == 3
    assert store.count_since(NOW + timedelta(hours=2)) == 0


def test_count_since_filters_by_mode(pool: ConnectionPool):
    store = ConversationStore(pool)
    store.create(_conversation("a", mode=Mode.LIVE))
    store.create(_conversation("b", mode=Mode.LIVE))
    store.create(_conversation("c", mode=Mode.SCRIPTED))

    assert store.count_since(NOW) == 3
    assert store.count_since(NOW, Mode.LIVE) == 2
    assert store.count_since(NOW, Mode.SCRIPTED) == 1


def test_count_by_ip_since_respects_the_date_and_ignores_other_ips(pool: ConnectionPool):
    store = ConversationStore(pool)
    store.create(_conversation("old", created_at=NOW - timedelta(seconds=1), ip_hash="mine"))
    store.create(_conversation("edge", created_at=NOW, ip_hash="mine"))
    store.create(_conversation("new", created_at=NOW + timedelta(hours=1), ip_hash="mine"))
    store.create(_conversation("other", created_at=NOW, ip_hash="theirs"))
    store.create(_conversation("unknown", created_at=NOW, ip_hash=None))

    assert store.count_by_ip_since("mine", NOW) == 2
    assert store.count_by_ip_since("theirs", NOW) == 1
    assert store.count_by_ip_since("nobody", NOW) == 0
