"""Turning text into vectors: OpenAI's embeddings for real, a hashing fake for tests and demos.

Every vector in the project has `EMBEDDING_DIMENSIONS` numbers, so the database has one column.
Each embedder has a `name`; the vector store keeps it next to the chunks and compares it with the
one that embeds the question, because vectors from different embedders cannot be compared.
"""

import hashlib
import math
import re
import unicodedata
from collections import Counter
from typing import Any, Protocol

from layover.config import OPENAI_MAX_RETRIES, OPENAI_TIMEOUT_SECONDS, Mode, Settings

EMBEDDING_DIMENSIONS = 1536

_WORD = re.compile(r"[a-z]{3,}")
_STEM_LENGTH = 5


class Embedder(Protocol):
    """Anything that turns a list of texts into one vector per text, in the same order."""

    name: str
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _stems(text: str) -> list[str]:
    """Lower-case words of 3+ letters, accents removed, cut to their first five letters."""
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return [word[:_STEM_LENGTH] for word in _WORD.findall(plain)]


def _position(stem: str) -> int:
    # hashlib, never the builtin hash(): that one changes on every Python run, and the vectors
    # stored in the database would stop matching the questions.
    digest = hashlib.sha256(stem.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % EMBEDDING_DIMENSIONS


class HashingEmbedder:
    """Deterministic fake: each word stem adds weight to one position. Needs no network or key."""

    name = "hashing-v1"
    dimensions = EMBEDDING_DIMENSIONS

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIMENSIONS
        for stem, count in Counter(_stems(text)).items():
            vector[_position(stem)] += 1 + math.log(count)
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            return vector
        return [value / norm for value in vector]


class OpenAIEmbedder:
    """Embeddings from OpenAI, one request per `embed` call."""

    dimensions = EMBEDDING_DIMENSIONS

    def __init__(
        self,
        model: str,
        api_key: str,
        client: Any = None,
        timeout: float = OPENAI_TIMEOUT_SECONDS,
        max_retries: int = OPENAI_MAX_RETRIES,
    ) -> None:
        self.name = f"openai:{model}"
        self._model = model
        if client is None:
            from openai import OpenAI

            # The client's own defaults (about 10 minutes, 2 retries) would outlast a run's lease.
            client = OpenAI(api_key=api_key, timeout=timeout, max_retries=max_retries)
        self._client = client

    def __repr__(self) -> str:
        return f"OpenAIEmbedder(name={self.name!r})"

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        response = self._client.embeddings.create(
            model=self._model, input=texts, dimensions=EMBEDDING_DIMENSIONS
        )
        return [list(item.embedding) for item in sorted(response.data, key=lambda i: i.index)]


def build_embedder(settings: Settings) -> Embedder:
    """The fake in `scripted` mode, OpenAI's in `live` mode (which needs OPENAI_API_KEY)."""
    if settings.mode is Mode.SCRIPTED:
        return HashingEmbedder()
    key = settings.openai_api_key.get_secret_value().strip() if settings.openai_api_key else ""
    if not key:
        raise ValueError("live mode needs the OPENAI_API_KEY environment variable")
    return OpenAIEmbedder(
        settings.embedding_model,
        key,
        timeout=settings.openai_timeout_seconds,
        max_retries=settings.openai_max_retries,
    )
