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


# --- the run lease ----------------------------------------------------------------------------

LEASE = timedelta(minutes=2)


def test_acquire_run_on_a_free_conversation_succeeds_and_a_second_owner_is_refused(
    pool: ConnectionPool,
):
    store = ConversationStore(pool)
    store.create(_conversation("c1"))

    assert store.acquire_run("c1", "first", LEASE) is True
    assert store.acquire_run("c1", "second", LEASE) is False
    assert store.acquire_run("c1", "first", LEASE) is False  # not re-entrant


def test_acquire_run_on_an_unknown_conversation_is_refused(pool: ConnectionPool):
    assert ConversationStore(pool).acquire_run("nope", "first", LEASE) is False


def test_only_the_owner_releases_the_lease(pool: ConnectionPool):
    store = ConversationStore(pool)
    store.create(_conversation("c1"))
    store.acquire_run("c1", "first", LEASE)

    store.release_run("c1", "someone-else")
    assert store.acquire_run("c1", "second", LEASE) is False

    store.release_run("c1", "first")
    assert store.acquire_run("c1", "second", LEASE) is True


def test_an_expired_lease_is_taken_over_and_the_old_owner_cannot_release_the_new_one(
    pool: ConnectionPool,
):
    store = ConversationStore(pool)
    store.create(_conversation("c1"))
    assert store.acquire_run("c1", "dead", timedelta(0)) is True

    assert store.acquire_run("c1", "alive", LEASE) is True

    store.release_run("c1", "dead")
    assert store.acquire_run("c1", "third", LEASE) is False  # "alive" still holds it


def test_the_lease_is_not_part_of_the_conversation(pool: ConnectionPool):
    store = ConversationStore(pool)
    conversation = _conversation("c1")
    store.create(conversation)
    store.acquire_run("c1", "first", LEASE)

    assert store.get("c1") == conversation
