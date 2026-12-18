from typing import Protocol

from pydantic import BaseModel, ConfigDict


class RuleChunk(BaseModel):
    """A passage of the rules a retriever found; `article` is the bare number ("21", "25-A")."""

    model_config = ConfigDict(frozen=True)

    source: str
    article: str | None
    heading: str
    text: str
    score: float


class Retriever(Protocol):
    """Finds the passages most relevant to a question."""

    def search(self, query: str, k: int = 4) -> list[RuleChunk]:
        """Up to `k` chunks, best first."""
        ...

    def by_article(self, article: str) -> RuleChunk | None:
        """The first chunk of an article by stored order, or None; `article` is the bare number.

        No ranking and no embedding: the code uses it for the articles it cites itself, so the score
        is always 1.0.
        """
        ...
