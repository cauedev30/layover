from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from psycopg_pool import ConnectionPool

from layover.agent.demo import play
from layover.config import get_settings
from layover.rag.chunking import split_articles
from layover.rag.embeddings import HashingEmbedder, OpenAIEmbedder
from layover.rag.ingest import ingest
from layover.rag.retriever import EmbedderMismatchError, VectorRetriever, main
from layover.rag.store import RuleStore
from layover.rag.types import RuleChunk

DATA = Path(__file__).parents[2] / "data" / "anac"
CASES = yaml.safe_load((Path(__file__).parent / "retrieval_cases.yaml").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
LIMIT_CENTS = 50_000


class _FakeStore:
    """A store that remembers what it was asked and answers from a fixed list."""

    def __init__(self, stored_name: str | None, chunks: list[RuleChunk] | None = None) -> None:
        self._stored_name = stored_name
        self._chunks = chunks or []
        self.searched_with: list[tuple[list[float], int]] = []

    def embedder_name(self) -> str | None:
        return self._stored_name

    def search(self, vector: list[float], k: int) -> list[RuleChunk]:
        self.searched_with.append((vector, k))
        return self._chunks[:k]

    def by_article(self, article: str) -> RuleChunk | None:
        return next((chunk for chunk in self._chunks if chunk.article == article), None)


class _CountingEmbedder:
    name = "counting-v1"
    dimensions = 3

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(texts)
        return [[1.0, 0.0, 0.0] for _ in texts]


def _chunk(article: str) -> RuleChunk:
    return RuleChunk(source="Resolução 400", article=article, heading="H", text="t", score=0.5)


def _ingested(pool: ConnectionPool, embedder) -> VectorRetriever:
    ingest(pool, embedder, DATA)
    return VectorRetriever(RuleStore(pool), embedder)


def _misses(retriever: VectorRetriever, cases: list[dict]) -> list[str]:
    """One line for each question whose article is not among the first four results."""
    return [
        f"{case['question']} (expected art. {case['article']}, got {found})"
        for case in cases
        if case["article"] not in (found := [c.article for c in retriever.search(case["question"])])
    ]


# --- no database needed ------------------------------------------------------------------------


def test_the_cases_file_has_ten_questions_and_every_article_exists_in_the_norm() -> None:
    articles = {
        chunk.article for chunk in split_articles((DATA / "resolucao-400.md").read_text("utf-8"))
    }

    assert len(CASES) == 10
    assert {case["article"] for case in CASES} <= articles
    assert all(isinstance(case["article"], str) for case in CASES)
    assert sum(case["shares_words"] for case in CASES) == 8


def test_a_store_with_other_vectors_raises_before_the_question_is_embedded() -> None:
    embedder = _CountingEmbedder()
    retriever = VectorRetriever(_FakeStore("openai:text-embedding-3-small"), embedder)  # type: ignore[arg-type]

    with pytest.raises(EmbedderMismatchError) as error:
        retriever.search("qualquer pergunta")

    message = str(error.value)
    assert "openai:text-embedding-3-small" in message
    assert "counting-v1" in message
    assert "python -m layover.rag.ingest" in message
    assert embedder.calls == []


def test_an_empty_table_raises_instead_of_looking_like_no_rule_found() -> None:
    embedder = _CountingEmbedder()
    retriever = VectorRetriever(_FakeStore(None), embedder)  # type: ignore[arg-type]

    with pytest.raises(EmbedderMismatchError, match="python -m layover.rag.ingest"):
        retriever.search("qualquer pergunta")

    assert embedder.calls == []


def test_a_matching_store_gets_the_embedded_question_and_k() -> None:
    embedder = _CountingEmbedder()
    store = _FakeStore("counting-v1", [_chunk("1"), _chunk("2"), _chunk("3")])
    retriever = VectorRetriever(store, embedder)  # type: ignore[arg-type]

    found = retriever.search("a pergunta", k=2)

    assert [chunk.article for chunk in found] == ["1", "2"]
    assert embedder.calls == [["a pergunta"]]
    assert store.searched_with == [([1.0, 0.0, 0.0], 2)]


def test_by_article_asks_the_store_without_embedding_or_checking_the_embedder() -> None:
    embedder = _CountingEmbedder()
    store = _FakeStore("openai:text-embedding-3-small", [_chunk("1"), _chunk("2")])
    retriever = VectorRetriever(store, embedder)  # type: ignore[arg-type]

    found = retriever.by_article("2")

    assert found is not None and found.article == "2"
    assert retriever.by_article("9") is None
    assert embedder.calls == []
    assert store.searched_with == []


def test_the_default_k_is_four() -> None:
    store = _FakeStore("counting-v1", [_chunk(str(n)) for n in range(10)])

    found = VectorRetriever(store, _CountingEmbedder()).search("q")  # type: ignore[arg-type]

    assert len(found) == 4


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
        main(["Posso desistir da passagem?"])

    assert "DATABASE_URL" in str(stopped.value)


# --- needs PostgreSQL --------------------------------------------------------------------------


@pytest.mark.integration
def test_the_fake_embedder_finds_the_article_among_the_first_four(pool: ConnectionPool) -> None:
    cases = [case for case in CASES if case["shares_words"]]

    misses = _misses(_ingested(pool, HashingEmbedder()), cases)

    assert not misses, "\n".join(misses)


@pytest.mark.integration
def test_another_embedder_raises_and_does_not_embed_the_question(pool: ConnectionPool) -> None:
    ingest(pool, HashingEmbedder(), DATA)
    other = _CountingEmbedder()

    with pytest.raises(EmbedderMismatchError, match="hashing-v1"):
        VectorRetriever(RuleStore(pool), other).search("pergunta")  # type: ignore[arg-type]

    assert other.calls == []


@pytest.mark.integration
def test_an_empty_table_raises_with_the_real_store(pool: ConnectionPool) -> None:
    with pytest.raises(EmbedderMismatchError, match="python -m layover.rag.ingest"):
        VectorRetriever(RuleStore(pool), HashingEmbedder()).search("pergunta")


class _Spy:
    """Wraps a retriever and keeps what each search returned."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.results: list[list[RuleChunk]] = []

    def search(self, query: str, k: int = 4) -> list[RuleChunk]:
        found = self._inner.search(query, k)
        self.results.append(found)
        return found

    def by_article(self, article: str) -> RuleChunk | None:
        return self._inner.by_article(article)


@pytest.mark.integration
def test_the_demo_reaches_the_same_end_with_the_database_retriever(pool: ConnectionPool) -> None:
    spy = _Spy(_ingested(pool, HashingEmbedder()))

    def run(retriever) -> object:
        return play(
            "delay-5h",
            decision="approve",
            now=NOW,
            emit=lambda line: None,
            approval_limit_cents=LIMIT_CENTS,
            retriever=retriever,
        )

    static = run(None)
    database = run(spy)

    assert database.paused == static.paused
    assert database.state["booking"]["status"] == static.state["booking"]["status"]
    assert [r.status for r in database.ledger.list()] == [r.status for r in static.ledger.list()]
    assert spy.results and spy.results[0]
    # The text the model got from search_rules is the text the database returned.
    tool_texts = [m.text for m in database.state["messages"] if m.type == "tool"]
    assert spy.results[0][0].text in "\n".join(tool_texts)


@pytest.mark.live
def test_the_openai_embedder_finds_the_article_for_every_question(pool: ConnectionPool) -> None:
    settings = get_settings()
    key = settings.openai_api_key.get_secret_value().strip() if settings.openai_api_key else ""
    if not key:
        pytest.skip("OPENAI_API_KEY is not set")
    retriever = _ingested(pool, OpenAIEmbedder(settings.embedding_model, key))

    misses = _misses(retriever, CASES)

    assert not misses, f"{len(misses)} of {len(CASES)} questions missed:\n" + "\n".join(misses)
