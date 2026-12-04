"""The PostgreSQL connection pool and the schema."""

from importlib import resources

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def check_database_url(database_url: str) -> None:
    """Fail with a fixed message when the address cannot be parsed.

    psycopg repeats the whole string in its own errors and the pool logs it, so a typo (a URL left
    inside quotes, say) would print the password. The message here never includes the address.
    """
    try:
        conninfo_to_dict(database_url)
    except psycopg.Error:
        raise ValueError(
            "DATABASE_URL is not a valid PostgreSQL address "
            "(expected postgresql://user:password@host/database, without quotes)"
        ) from None


def create_pool(database_url: str) -> ConnectionPool:
    """A pool that is safe for a database that sleeps, like Neon's free one.

    Neon suspends after 5 idle minutes and drops its connections, so the pool checks a
    connection before handing it out and replaces a dead one; `min_size=0` keeps no idle
    connection that would wake the database. `autocommit`, `prepare_threshold=0` and
    `dict_row` are what LangGraph's `PostgresSaver` needs as well.
    """
    check_database_url(database_url)
    return ConnectionPool(
        database_url,
        min_size=0,
        max_size=4,
        open=True,
        check=ConnectionPool.check_connection,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )


def init_schema(pool: ConnectionPool) -> None:
    """Create the extension and the tables if they are missing; safe to run many times."""
    sql = resources.files("layover.storage").joinpath("schema.sql").read_text(encoding="utf-8")
    with pool.connection() as conn:
        # A prepared query holds a single statement, and the pool prepares every query by default.
        conn.execute(sql, prepare=False)
