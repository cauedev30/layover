import threading
from pathlib import Path

import pytest
from psycopg.errors import DataError, UndefinedTable
from psycopg_pool import ConnectionPool

from layover.rag.chunking import SourceChunk, split_articles
from layover.rag.embeddings import EMBEDDING_DIMENSIONS, HashingEmbedder
from layover.rag.ingest import embedding_text, ingest, main
from layover.rag.store import RuleStore
from layover.storage.db import init_schema

DATA = Path(__file__).parents[2] / "data" / "anac"
ARTICLE_COUNT = 49


def _chunk(article: str | None, text: str, heading: str = "Heading") -> SourceChunk:
    return SourceChunk(source="Resolução 400", article=article, heading=heading, text=text)


def _unit(position: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[position] = 1.0
    return vector


class _PoolThatMustNotBeUsed:
    def connection(self):
        raise AssertionError("the database was touched")


# --- no database needed ------------------------------------------------------------------------


def test_replace_all_rejects_mismatched_lengths_before_touching_the_database() -> None:
    store = RuleStore(_PoolThatMustNotBeUsed())  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="2 chunks but 1 vectors"):
        store.replace_all([_chunk("1", "a"), _chunk("2", "b")], [_unit(0)], "fake")


def test_an_ingest_that_finds_no_articles_stops_before_embedding_or_touching_the_database(
    tmp_path: Path,
) -> None:
    (tmp_path / "resolucao-400.md").write_text("# Title\n\nNo articles here.\n", encoding="utf-8")

    class MustNotEmbed:
        name = "must-not-embed"
        dimensions = EMBEDDING_DIMENSIONS

        def embed(self, texts: list[str]) -> list[list[float]]:
            raise AssertionError("the embedder was called")

    with pytest.raises(ValueError, match="no articles"):
        ingest(_PoolThatMustNotBeUsed(), MustNotEmbed(), tmp_path)  # type: ignore[arg-type]


def test_embedder_name_is_none_when_the_table_was_never_created() -> None:
    class NoTable:
        """Answers like a database where the ingest never ran."""

        def connection(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *exc_info) -> None:
            return None

        def execute(self, *args, **kwargs):
            raise UndefinedTable('relation "rule_chunks" does not exist')

    assert RuleStore(NoTable()).embedder_name() is None  # type: ignore[arg-type]


def test_embedding_text_puts_the_heading_before_the_text() -> None:
    assert embedding_text(_chunk("3", "body", heading="Title")) == "Title\nbody"


def test_embedding_text_is_only_the_text_when_there_is_no_heading() -> None:
    assert embedding_text(_chunk("3", "body", heading="")) == "body"


@pytest.mark.parametrize("value", [None, ""])
def test_the_command_without_database_url_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("LAYOVER_DATABASE_URL", raising=False)
    if value is not None:
        monkeypatch.setenv("DATABASE_URL", value)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as stopped:
        main()

    assert "DATABASE_URL" in str(stopped.value)


# --- needs PostgreSQL ------------------------------------------------------------------------


@pytest.mark.integration
def test_ingesting_twice_gives_the_same_count(pool: ConnectionPool) -> None:
    store = RuleStore(pool)

    first = ingest(pool, HashingEmbedder(), DATA)
    second = ingest(pool, HashingEmbedder(), DATA)

    assert first == second == ARTICLE_COUNT
    assert store.count() == ARTICLE_COUNT


@pytest.mark.integration
def test_search_brings_the_article_best_score_first_and_at_most_k(pool: ConnectionPool) -> None:
    embedder = HashingEmbedder()
    ingest(pool, embedder, DATA)
    article_29 = next(
        c
        for c in split_articles((DATA / "resolucao-400.md").read_text("utf-8"))
        if c.article == "29"
    )

    found = RuleStore(pool).search(embedder.embed([embedding_text(article_29)])[0], k=3)

    assert len(found) == 3
    assert found[0].article == "29"
    assert found[0].text == article_29.text
    assert found[0].score == pytest.approx(1.0)
    scores = [chunk.score for chunk in found]
    assert scores == sorted(scores, reverse=True)


@pytest.mark.integration
def test_search_with_a_vector_of_zeros_finds_nothing(pool: ConnectionPool) -> None:
    ingest(pool, HashingEmbedder(), DATA)

    assert RuleStore(pool).search([0.0] * EMBEDDING_DIMENSIONS, k=4) == []


@pytest.mark.integration
def test_ties_are_broken_by_insertion_order(pool: ConnectionPool) -> None:
    store = RuleStore(pool)
    store.replace_all([_chunk("1", "a"), _chunk("2", "b")], [_unit(0), _unit(0)], "fake")

    found = store.search(_unit(0), k=2)

    assert [chunk.article for chunk in found] == ["1", "2"]


@pytest.mark.integration
def test_an_article_may_be_null(pool: ConnectionPool) -> None:
    store = RuleStore(pool)
    store.replace_all([_chunk(None, "page text")], [_unit(5)], "fake")

    assert store.search(_unit(5), k=1)[0].article is None


@pytest.mark.integration
def test_init_schema_can_run_twice(pool: ConnectionPool) -> None:
    init_schema(pool)
    init_schema(pool)

    assert RuleStore(pool).count() == 0


@pytest.mark.integration
def test_a_replace_that_fails_halfway_keeps_the_old_rows(pool: ConnectionPool) -> None:
    store = RuleStore(pool)
    store.replace_all([_chunk("1", "old")], [_unit(0)], "old-embedder")
    too_short = [1.0, 2.0, 3.0]  # the column holds exactly 1536 numbers

    with pytest.raises(DataError):
        store.replace_all([_chunk("2", "new"), _chunk("3", "new")], [_unit(1), too_short], "new")

    assert store.count() == 1
    assert store.search(_unit(0), k=1)[0].text == "old"
    assert store.embedder_name() == "old-embedder"


@pytest.mark.integration
def test_a_failing_embedder_keeps_the_old_rows(pool: ConnectionPool) -> None:
    class Broken:
        name = "broken"
        dimensions = EMBEDDING_DIMENSIONS

        def embed(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("no network")

    ingest(pool, HashingEmbedder(), DATA)

    with pytest.raises(RuntimeError):
        ingest(pool, Broken(), DATA)

    assert RuleStore(pool).count() == ARTICLE_COUNT


@pytest.mark.integration
def test_embedder_name_is_none_before_ingesting_and_set_after(pool: ConnectionPool) -> None:
    store = RuleStore(pool)
    assert store.embedder_name() is None

    ingest(pool, HashingEmbedder(), DATA)

    assert store.embedder_name() == "hashing-v1"


@pytest.mark.integration
def test_two_replaces_at_the_same_time_leave_one_set_of_rows(pool: ConnectionPool) -> None:
    store = RuleStore(pool)
    chunks = [_chunk(str(n), f"text {n}") for n in range(ARTICLE_COUNT)]
    vectors = [_unit(n) for n in range(ARTICLE_COUNT)]
    failures: list[BaseException] = []

    def replace(start: threading.Barrier) -> None:
        try:
            start.wait()
            store.replace_all(chunks, vectors, "fake")
        except BaseException as error:  # noqa: BLE001 - reported by the test thread
            failures.append(error)

    # Without the lock, both transactions delete nothing (or only the old rows) and both insert,
    # so a round can end with twice the rows. Several rounds make the race show up every time.
    for _ in range(5):
        start = threading.Barrier(2)
        threads = [threading.Thread(target=replace, args=(start,)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert not failures
        assert store.count() == ARTICLE_COUNT


@pytest.mark.integration
def test_by_article_gives_the_first_chunk_of_the_article_without_an_embedder(
    pool: ConnectionPool,
) -> None:
    store = RuleStore(pool)
    store.replace_all(
        [_chunk("21", "primeiro", "Art. 21"), _chunk("21", "segundo"), _chunk("28", "outro")],
        [_unit(0), _unit(1), _unit(2)],
        "fake",
    )

    found = store.by_article("21")

    assert found is not None
    assert (found.article, found.heading, found.text, found.score) == (
        "21",
        "Art. 21",
        "primeiro",
        1.0,
    )
    assert store.by_article("99") is None
