"""The PostgreSQL connection pool and the schema."""

from importlib import resources

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def create_pool(database_url: str) -> ConnectionPool:
    """A pool that is safe for a database that sleeps, like Neon's free one.

    Neon suspends after 5 idle minutes and drops its connections, so the pool checks a
    connection before handing it out and replaces a dead one; `min_size=0` keeps no idle
    connection that would wake the database. `autocommit`, `prepare_threshold=0` and
    `dict_row` are what LangGraph's `PostgresSaver` needs as well.
    """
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
