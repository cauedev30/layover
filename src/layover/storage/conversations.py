"""The conversations started through the API, in PostgreSQL."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import datetime, timedelta
from typing import Any, Protocol

from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime, BaseModel, ConfigDict

from layover.config import Mode

# The key of the lock that `ConversationStore.exclusive` takes: any number, the same everywhere.
_CREATE_LOCK = 20_261_214
# How long a create waits for that lock. The waiting ones hold connections of a small pool, so if
# the holder stalls they must give up (the API answers 503) before they starve every other request.
CREATE_LOCK_TIMEOUT = "5s"


class _Connections(Protocol):
    """The one thing the store asks of a pool."""

    def connection(self) -> AbstractContextManager[Any]: ...


class _HeldConnection:
    """Looks like a pool, but always hands out the same open connection and never closes it."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def connection(self) -> AbstractContextManager[Any]:
        return nullcontext(self._conn)


class Conversation(BaseModel):
    """A conversation: which scenario and mode it runs, and a hash of who started it."""

    model_config = ConfigDict(frozen=True)

    id: str
    scenario_id: str
    mode: Mode
    ip_hash: str | None
    created_at: AwareDatetime


class ConversationStore:
    """Saves conversations and counts them, for the daily and per-visitor limits."""

    def __init__(self, pool: ConnectionPool | _Connections) -> None:
        self._pool = pool

    @contextmanager
    def exclusive(self) -> Iterator["ConversationStore"]:
        """A store for one transaction that no other `exclusive` block, in any process, overlaps.

        For "count, then create". The lock belongs to the transaction (`pg_advisory_xact_lock`), so
        the end of the block frees it, and so does a process that dies inside. Use only the yielded
        store inside the block: it runs on the connection that holds the lock, while a second one
        could wait for a pool whose connections are all waiting for this lock.
        """
        with self._pool.connection() as conn, conn.transaction():
            conn.execute("SELECT set_config('lock_timeout', %s, true)", (CREATE_LOCK_TIMEOUT,))
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_CREATE_LOCK,))
            yield ConversationStore(_HeldConnection(conn))

    def create(self, conversation: Conversation) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                "INSERT INTO conversations (id, scenario_id, mode, ip_hash, created_at)"
                " VALUES (%s, %s, %s, %s, %s)",
                (
                    conversation.id,
                    conversation.scenario_id,
                    conversation.mode.value,
                    conversation.ip_hash,
                    conversation.created_at,
                ),
            )

    def get(self, conversation_id: str) -> Conversation | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT id, scenario_id, mode, ip_hash, created_at FROM conversations"
                " WHERE id = %s",
                (conversation_id,),
            ).fetchone()
        return None if row is None else Conversation.model_validate(row)

    def acquire_run(self, conversation_id: str, owner: str, ttl: timedelta) -> bool:
        """Take the right to run the graph for this conversation; False if someone holds it.

        The database decides, with its own clock (`now()`), because several processes share the
        row. A lease nobody released runs out after `ttl`, so a dead process does not block the
        conversation for good.
        """
        with self._pool.connection() as conn:
            row = conn.execute(
                "UPDATE conversations SET run_owner = %s, run_lease_until = now() + %s"
                " WHERE id = %s AND (run_lease_until IS NULL OR run_lease_until < now())"
                " RETURNING id",
                (owner, ttl, conversation_id),
            ).fetchone()
        return row is not None

    def release_run(self, conversation_id: str, owner: str) -> None:
        """Give the lease back. Only the owner can: a lease someone else took over stays theirs."""
        with self._pool.connection() as conn:
            conn.execute(
                "UPDATE conversations SET run_owner = NULL, run_lease_until = NULL"
                " WHERE id = %s AND run_owner = %s",
                (conversation_id, owner),
            )

    def count_since(self, since: datetime, mode: Mode | None = None) -> int:
        """Conversations created at or after `since`, optionally only those of `mode`."""
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT count(*) AS total FROM conversations"
                " WHERE created_at >= %(since)s AND (%(mode)s::text IS NULL OR mode = %(mode)s)",
                {"since": since, "mode": None if mode is None else mode.value},
            ).fetchone()
        return row["total"]

    def count_by_ip_since(self, ip_hash: str, since: datetime) -> int:
        """Conversations from this visitor created at or after `since`."""
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT count(*) AS total FROM conversations"
                " WHERE ip_hash = %s AND created_at >= %s",
                (ip_hash, since),
            ).fetchone()
        return row["total"]
