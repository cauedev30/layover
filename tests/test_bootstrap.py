import pytest
from psycopg_pool import ConnectionPool

from layover import bootstrap as bootstrap_module
from layover import service as service_module
from layover.bootstrap import bootstrap
from layover.config import Mode, Settings
from layover.rag.chunking import SourceChunk
from layover.rag.embeddings import EMBEDDING_DIMENSIONS, HashingEmbedder
from layover.rag.store import RuleStore
from layover.service import build_service


@pytest.fixture
def no_database_url(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """No `DATABASE_URL` in the environment and no stray `.env` in reach."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("LAYOVER_MODE", raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.mark.integration
def test_running_twice_ingests_the_rules_once(
    pool: ConnectionPool, database_url: str, monkeypatch: pytest.MonkeyPatch
):
    settings = Settings(_env_file=None, database_url=database_url, mode=Mode.SCRIPTED)
    real_ingest = bootstrap_module.ingest
    calls: list[int] = []

    def counting_ingest(*args, **kwargs) -> int:
        calls.append(1)
        return real_ingest(*args, **kwargs)

    monkeypatch.setattr(bootstrap_module, "ingest", counting_ingest)

    bootstrap(pool, settings)
    bootstrap(pool, settings)

    store = RuleStore(pool)
    assert (store.count(), store.embedder_name()) == (49, HashingEmbedder().name)
    assert len(calls) == 1


@pytest.mark.integration
def test_the_command_says_whether_it_ingested_the_rules(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("LAYOVER_MODE", "scripted")

    bootstrap_module.main()
    bootstrap_module.main()

    first, second = capsys.readouterr().out.splitlines()
    assert "49" in first
    assert "already" in second
    assert database_url not in first + second


@pytest.mark.integration
def test_it_creates_the_checkpoint_tables(pool: ConnectionPool, database_url: str):
    bootstrap(pool, Settings(_env_file=None, database_url=database_url, mode=Mode.SCRIPTED))

    with pool.connection() as conn:
        names = {
            row["tablename"]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
            ).fetchall()
        }
    assert {"checkpoints", "checkpoint_writes", "checkpoint_blobs"} <= names


def test_the_command_without_a_database_url_exits_naming_the_variable(no_database_url: None):
    with pytest.raises(SystemExit) as exit_info:
        bootstrap_module.main()

    assert "DATABASE_URL" in str(exit_info.value)


def test_build_service_refuses_live_mode_without_a_key(
    no_database_url: None, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(
        _env_file=None, database_url="postgresql://u:p@localhost/db", mode=Mode.LIVE
    )

    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_service(settings)


def test_a_refused_live_start_builds_no_langfuse_client(
    no_database_url: None, monkeypatch: pytest.MonkeyPatch
):
    built: list[Settings] = []
    monkeypatch.setattr(service_module, "build_tracing", lambda settings: built.append(settings))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(
        _env_file=None, database_url="postgresql://u:p@localhost/db", mode=Mode.LIVE
    )

    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_service(settings)

    assert built == []  # a client built before the refusal would be left unflushed


def test_build_service_without_a_database_url_names_the_variable(no_database_url: None):
    with pytest.raises(ValueError, match="DATABASE_URL"):
        build_service(Settings(_env_file=None))


def _live_settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None, database_url=database_url, mode=Mode.LIVE, openai_api_key="sk-test"
    )


@pytest.mark.integration
def test_build_service_refuses_live_mode_on_rules_made_by_another_embedder(
    pool: ConnectionPool, database_url: str
):
    bootstrap(pool, Settings(_env_file=None, database_url=database_url, mode=Mode.SCRIPTED))

    with pytest.raises(ValueError) as refused:
        build_service(_live_settings(database_url))

    message = str(refused.value)
    assert HashingEmbedder().name in message
    assert "openai:text-embedding-3-small" in message
    assert "python -m layover.bootstrap" in message
    assert "LAYOVER_MODE=live" in message
    # Nothing was re-indexed behind the visitor's back (it would cost money).
    assert RuleStore(pool).embedder_name() == HashingEmbedder().name


@pytest.mark.integration
def test_build_service_refuses_live_mode_when_no_rules_are_stored(
    pool: ConnectionPool, database_url: str
):
    with pytest.raises(ValueError, match="are not stored") as refused:
        build_service(_live_settings(database_url))

    assert "python -m layover.bootstrap" in str(refused.value)
    assert RuleStore(pool).count() == 0


@pytest.mark.integration
def test_build_service_starts_in_live_mode_on_rules_made_by_the_live_embedder(
    pool: ConnectionPool, database_url: str
):
    settings = _live_settings(database_url)
    chunk = SourceChunk(source="res-400", article="1", heading="Do objeto", text="Texto.")
    RuleStore(pool).replace_all(
        [chunk], [[1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)], "openai:text-embedding-3-small"
    )

    service = build_service(settings)

    service.close()
