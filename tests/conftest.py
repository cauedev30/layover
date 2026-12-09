import os
import secrets
from collections.abc import Callable, Iterator

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool

from layover.bootstrap import bootstrap
from layover.config import Mode, Settings, get_settings
from layover.domain.refunds import InMemoryRefundLedger, RefundLedger
from layover.service import ConversationService, build_service
from layover.storage.db import check_database_url, create_pool, init_schema
from layover.storage.refunds import PostgresRefundLedger

# The contract tests in `tests/domain/test_refunds.py` run against each kind; the PostgreSQL one
# skips when `DATABASE_URL` is not set.
LEDGER_KINDS = ["memory", pytest.param("postgres", marks=pytest.mark.integration)]


@pytest.fixture(autouse=True)
def tracing_off_unless_live(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the test suite out of Langfuse.

    `scripts/com_chaves.py` puts the Langfuse keys into the environment of every command it runs,
    pytest included, and `Settings` would turn tracing on from them. So every test that is not
    marked `live` starts without any `LANGFUSE_*` variable, and its services trace nothing.
    """
    if request.node.get_closest_marker("live"):
        return
    for name in [name for name in os.environ if name.upper().startswith("LANGFUSE_")]:
        monkeypatch.delenv(name)


@pytest.fixture(params=LEDGER_KINDS)
def ledger(request: pytest.FixtureRequest) -> RefundLedger:
    """A fresh, empty refund ledger of each kind."""
    if request.param == "memory":
        return InMemoryRefundLedger()
    if request.param == "postgres":
        return PostgresRefundLedger(request.getfixturevalue("pool"))
    raise ValueError(f"unknown ledger kind: {request.param}")


@pytest.fixture
def database_url() -> Iterator[str]:
    """The address of a throwaway schema of `DATABASE_URL`'s PostgreSQL; skips when it is not set.

    Each test gets its own `test_<hex>` schema, made before the test and dropped after it (also
    when the test fails), and `search_path` points there first. So a test never reads or writes
    `public.rule_chunks`, and it cannot touch the schema of another test. The schema is empty:
    `pool` creates the tables, and a service built from `Settings` does it on its own.
    """
    configured = get_settings().database_url
    if not configured:
        pytest.skip("DATABASE_URL is not set")
    url = configured.get_secret_value()
    check_database_url(url)
    schema = f"test_{secrets.token_hex(8)}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    try:
        yield make_conninfo(url, options=f"-c search_path={schema},public")
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def pool(database_url: str) -> Iterator[ConnectionPool]:
    """A pool on the throwaway schema of `database_url`, with the tables made."""
    schema = conninfo_to_dict(database_url)["options"].split("search_path=")[1].split(",")[0]
    test_pool = create_pool(database_url)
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


@pytest.fixture
def settings(database_url: str, pool: ConnectionPool) -> Settings:
    """Scripted settings on the throwaway schema, which `pool` has already given its tables."""
    settings = Settings(_env_file=None, database_url=database_url, mode=Mode.SCRIPTED)
    bootstrap(pool, settings)
    return settings


@pytest.fixture
def make_service(settings: Settings) -> Iterator[Callable[[], ConversationService]]:
    """Builds services on the test schema; every one is closed when the test ends."""
    built: list[ConversationService] = []

    def make() -> ConversationService:
        service = build_service(settings)
        built.append(service)
        return service

    yield make
    for service in built:
        service.close()


@pytest.fixture
def service(make_service: Callable[[], ConversationService]) -> ConversationService:
    return make_service()
