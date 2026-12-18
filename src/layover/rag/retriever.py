"""Searches the rules stored in PostgreSQL: `python -m layover.rag.retriever "question"`."""

import argparse
import io
import sys
from collections.abc import Sequence

from layover.config import get_settings
from layover.rag.embeddings import Embedder, build_embedder
from layover.rag.store import RuleStore
from layover.rag.types import RuleChunk
from layover.storage.db import create_pool

_INGEST_COMMAND = "python -m layover.rag.ingest"
_COMMAND_RESULTS = 4


class EmbedderMismatchError(RuntimeError):
    """The stored vectors were not made by the embedder that would embed the question."""


class VectorRetriever:
    """Embeds the question and asks the store for the closest chunks."""

    def __init__(self, store: RuleStore, embedder: Embedder) -> None:
        self._store = store
        self._embedder = embedder

    def search(self, query: str, k: int = 4) -> list[RuleChunk]:
        # Checked before embedding: a live embedding costs money, and a mismatch makes it useless.
        stored = self._store.embedder_name()
        if stored is None:
            raise EmbedderMismatchError(
                f"No rules are stored, so nothing can be found with {self._embedder.name!r}. "
                f"Run `{_INGEST_COMMAND}` first."
            )
        if stored != self._embedder.name:
            raise EmbedderMismatchError(
                f"The stored rules were embedded with {stored!r}, but this search uses "
                f"{self._embedder.name!r}; their vectors cannot be compared. "
                f"Run `{_INGEST_COMMAND}` with the same settings as the search."
            )
        (vector,) = self._embedder.embed([query])
        return self._store.search(vector, k)

    def by_article(self, article: str) -> RuleChunk | None:
        # No embedder check: nothing is embedded, so any stored rules answer.
        return self._store.by_article(article)


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m layover.rag.retriever",
        description="Prints the articles of Resolution 400 closest to a question.",
    )
    parser.add_argument("question", help="what the passenger asks, in Portuguese")
    args = parser.parse_args(argv)
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set: point it at a PostgreSQL with pgvector.")
    # Accents break on a Windows console or pipe otherwise.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    embedder = build_embedder(settings)
    pool = create_pool(settings.database_url.get_secret_value())
    try:
        chunks = VectorRetriever(RuleStore(pool), embedder).search(args.question, _COMMAND_RESULTS)
    except EmbedderMismatchError as error:
        raise SystemExit(str(error)) from error
    finally:
        pool.close()
    if not chunks:
        print("No passages found for this question.")
    for chunk in chunks:
        label = f"Art. {chunk.article}" if chunk.article else chunk.heading
        print(f"{chunk.score:.3f}  {label} - {chunk.heading}")
        print(f"       {_first_line(chunk.text)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
