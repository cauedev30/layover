"""The conversations started through the API, in PostgreSQL."""

from datetime import datetime

from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime, BaseModel, ConfigDict

from layover.config import Mode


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

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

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
