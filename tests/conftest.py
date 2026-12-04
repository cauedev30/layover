import secrets
from collections.abc import Iterator

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

from layover.config import get_settings
from layover.domain.refunds import InMemoryRefundLedger, RefundLedger
from layover.storage.db import check_database_url, create_pool, init_schema

# Stage 5 adds a PostgreSQL value here; the contract tests then run against both.
LEDGER_KINDS = ["memory"]


@pytest.fixture(params=LEDGER_KINDS)
def ledger(request: pytest.FixtureRequest) -> RefundLedger:
    """A fresh, empty refund ledger of each kind."""
    if request.param == "memory":
        return InMemoryRefundLedger()
    raise ValueError(f"unknown ledger kind: {request.param}")


@pytest.fixture
def pool() -> Iterator[ConnectionPool]:
    """A pool on a throwaway schema of the PostgreSQL in DATABASE_URL; skips when it is not set.

    Each test gets its own `test_<hex>` schema, made before the test and dropped after it (also
    when the test fails), and `search_path` points there first. So a test never reads or writes
    `public.rule_chunks`, and it cannot touch the schema of another test.
    """
    database_url = get_settings().database_url
    if not database_url:
        pytest.skip("DATABASE_URL is not set")
    url = database_url.get_secret_value()
    check_database_url(url)
    schema = f"test_{secrets.token_hex(8)}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    try:
        scoped = make_conninfo(url, options=f"-c search_path={schema},public")
        test_pool = create_pool(scoped)
        try:
            # A pooler may ignore `options`; the tests would then run on, and delete from, `public`.
            with test_pool.connection() as conn:
                current = conn.execute("SELECT current_schema() AS name").fetchone()["name"]
            if current != schema:
                pytest.fail(f"the test pool is on schema {current!r}, not {schema!r}; not isolated")
            init_schema(test_pool)
            yield test_pool
        finally:
            test_pool.close()
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")
