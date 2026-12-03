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
    # `prepare_threshold=0` makes psycopg send each query on its own, so run one statement at a
    # time. That is why schema.sql must not use a semicolon anywhere but at the end of a statement.
    statements = [statement for statement in sql.split(";") if statement.strip()]
    with pool.connection() as conn:
        for statement in statements:
            conn.execute(statement)
