"""The rules in PostgreSQL: one row per chunk, searched by cosine distance with pgvector."""

from psycopg.errors import UndefinedTable
from psycopg_pool import ConnectionPool

from layover.rag.chunking import SourceChunk
from layover.rag.types import RuleChunk


def _as_vector_text(vector: list[float]) -> str:
    """pgvector reads a vector from text like '[0.1,0.2]', so no extra Python package is needed."""
    return "[" + ",".join(repr(value) for value in vector) + "]"


class RuleStore:
    """Saves embedded chunks and finds the ones closest to a question vector.

    There is no index: with a few dozen rows, an exact scan is fast and always right.
    """

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def replace_all(
        self, chunks: list[SourceChunk], vectors: list[list[float]], embedder_name: str
    ) -> int:
        """Swap every stored chunk for these, all or nothing. Returns how many were saved."""
        if len(chunks) != len(vectors):
            raise ValueError(f"{len(chunks)} chunks but {len(vectors)} vectors")
        rows = [
            (c.source, c.article, c.heading, c.text, _as_vector_text(v), embedder_name)
            for c, v in zip(chunks, vectors, strict=True)
        ]
        with self._pool.connection() as conn, conn.transaction():
            # Two ingests at once would both delete (the other's new rows are invisible to them) and
            # both insert. This lock makes the second wait; plain searches are not blocked by it.
            conn.execute("LOCK TABLE rule_chunks IN SHARE ROW EXCLUSIVE MODE")
            conn.execute("DELETE FROM rule_chunks")
            with conn.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO rule_chunks"
                    " (source, article, heading, content, embedding, embedder_name)"
                    " VALUES (%s, %s, %s, %s, %s::vector, %s)",
                    rows,
                )
        return len(rows)

    def search(self, vector: list[float], k: int) -> list[RuleChunk]:
        """Up to `k` chunks, closest first; the score is 1 minus the cosine distance."""
        if k <= 0 or not any(vector):
            # A vector of zeros (a question with no words) has no direction: its cosine
            # distance is NaN, so there is nothing meaningful to rank.
            return []
        with self._pool.connection() as conn:
            rows = conn.execute(
                "SELECT source, article, heading, content,"
                " 1 - (embedding <=> %(v)s::vector) AS score"
                " FROM rule_chunks ORDER BY embedding <=> %(v)s::vector, id LIMIT %(k)s",
                {"v": _as_vector_text(vector), "k": k},
            ).fetchall()
        return [
            RuleChunk(
                source=row["source"],
                article=row["article"],
                heading=row["heading"],
                text=row["content"],
                score=row["score"],
            )
            for row in rows
        ]

    def by_article(self, article: str) -> RuleChunk | None:
        """The first stored chunk of `article` (a bare number) by insertion order, or None.

        A plain lookup: no vector and no embedder, so it costs nothing and cannot fail for a
        mismatched embedder. The score is 1.0.
        """
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT source, article, heading, content FROM rule_chunks"
                " WHERE article = %s ORDER BY id LIMIT 1",
                (article,),
            ).fetchone()
        if row is None:
            return None
        return RuleChunk(
            source=row["source"],
            article=row["article"],
            heading=row["heading"],
            text=row["content"],
            score=1.0,
        )

    def embedder_name(self) -> str | None:
        """Which embedder made the stored vectors, or None when nothing was ingested yet.

        That covers an empty table and a database where the table does not exist.
        """
        try:
            with self._pool.connection() as conn:
                row = conn.execute("SELECT embedder_name FROM rule_chunks LIMIT 1").fetchone()
        except UndefinedTable:
            return None
        return row["embedder_name"] if row else None

    def count(self) -> int:
        with self._pool.connection() as conn:
            row = conn.execute("SELECT count(*) AS n FROM rule_chunks").fetchone()
        return row["n"]


def require_rules_of(store: RuleStore, embedder_name: str) -> None:
    """Refuse to start on rules the live embedder did not make.

    Every rule search would fail, and the agent would answer that it cannot look the rule up: the
    headline feature, silently gone. Re-indexing here would spend money and hide the cause, so the
    refusal only names the command that fixes it.
    """
    stored = store.embedder_name()
    if stored == embedder_name:
        return
    found = f"were embedded with {stored!r}" if stored is not None else "are not stored at all"
    raise ValueError(
        f"LAYOVER_MODE=live needs the rules embedded with {embedder_name!r}, but they {found}. "
        "Run `python -m layover.bootstrap` with LAYOVER_MODE=live (it re-indexes them, which "
        "calls the embedding API) and start the service again."
    )
