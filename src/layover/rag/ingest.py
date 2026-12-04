"""Loads the rules into PostgreSQL: `python -m layover.rag.ingest`.

Only the 49 articles of the Resolution are stored. The passenger-rights pages are left out: with
them, fewer of the test questions found the right article.
"""

from pathlib import Path

from psycopg_pool import ConnectionPool

from layover.config import get_settings
from layover.rag.chunking import SourceChunk, split_articles
from layover.rag.embeddings import Embedder, build_embedder
from layover.rag.store import RuleStore
from layover.storage.db import create_pool, init_schema

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "anac"


def embedding_text(chunk: SourceChunk) -> str:
    """What the embedder reads: the heading and the text. `content` in the database is the text."""
    return f"{chunk.heading}\n{chunk.text}" if chunk.heading else chunk.text


def ingest(pool: ConnectionPool, embedder: Embedder, data_dir: Path) -> int:
    """Replace the stored rules with the articles in `data_dir`. Returns how many were stored.

    Raises `ValueError` when the file has no articles, before anything is embedded or stored.
    The embeddings are made before the database is touched, so a failing embedder (no network,
    a bad key) leaves the old rows alone and holds no transaction open while it waits.
    """
    text = (data_dir / "resolucao-400.md").read_text(encoding="utf-8")
    chunks = split_articles(text)
    if not chunks:
        # Replacing the stored rules with nothing would empty the table.
        raise ValueError(
            f"no articles found in {data_dir / 'resolucao-400.md'}; nothing was changed"
        )
    vectors = embedder.embed([embedding_text(chunk) for chunk in chunks])
    init_schema(pool)
    return RuleStore(pool).replace_all(chunks, vectors, embedder.name)


def main() -> None:
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set: point it at a PostgreSQL with pgvector.")
    embedder = build_embedder(settings)
    pool = create_pool(settings.database_url.get_secret_value())
    try:
        count = ingest(pool, embedder, DEFAULT_DATA_DIR)
    finally:
        pool.close()
    print(f"Stored {count} chunks, embedded with {embedder.name}.")


if __name__ == "__main__":
    main()
