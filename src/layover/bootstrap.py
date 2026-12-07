"""Prepares an empty PostgreSQL for the service: `python -m layover.bootstrap`.

Creates the tables (the app's and the checkpointer's) and loads the rules. The service itself
creates nothing, so the command runs before the service starts (it is safe to run on every start).
"""

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool

from layover.config import Settings, get_settings
from layover.rag.embeddings import build_embedder
from layover.rag.ingest import DEFAULT_DATA_DIR, ingest
from layover.rag.store import RuleStore
from layover.storage.db import create_pool, init_schema


def bootstrap(pool: ConnectionPool, settings: Settings) -> None:
    """Make the tables and load the rules unless they are already loaded; safe to run many times.

    The rules are loaded again when they were made by another embedder than `settings` asks for,
    because vectors of two embedders cannot be compared.
    """
    init_schema(pool)
    PostgresSaver(pool).setup()
    embedder = build_embedder(settings)
    if RuleStore(pool).embedder_name() != embedder.name:
        ingest(pool, embedder, DEFAULT_DATA_DIR)


def main() -> None:
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set: point it at a PostgreSQL with pgvector.")
    embedder_name = build_embedder(settings).name
    pool = create_pool(settings.database_url.get_secret_value())
    try:
        store = RuleStore(pool)
        already_there = store.embedder_name() == embedder_name
        bootstrap(pool, settings)
        count = store.count()
    finally:
        pool.close()
    if already_there:
        print(f"Database ready: {count} rule chunks were already there ({embedder_name}).")
    else:
        print(f"Database ready: stored {count} rule chunks, embedded with {embedder_name}.")


if __name__ == "__main__":
    main()
