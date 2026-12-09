import math
from types import SimpleNamespace

import pytest

from layover.config import Mode, Settings
from layover.rag.embeddings import (
    EMBEDDING_DIMENSIONS,
    HashingEmbedder,
    OpenAIEmbedder,
    build_embedder,
)


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _nonzero_positions(vector: list[float]) -> list[int]:
    return [position for position, value in enumerate(vector) if value != 0.0]


# --- HashingEmbedder -------------------------------------------------------------------------


def test_same_text_gives_the_same_vector() -> None:
    embedder = HashingEmbedder()

    first, second = embedder.embed(["voo atrasado quatro horas", "voo atrasado quatro horas"])

    assert first == second


def test_a_fixed_word_lands_on_a_fixed_position() -> None:
    # Literal on purpose: the builtin hash() changes on every Python run and would fail this.
    vector = HashingEmbedder().embed(["atraso"])[0]

    assert _nonzero_positions(vector) == [1424]


def test_vector_has_the_project_length_and_norm_one() -> None:
    vector = HashingEmbedder().embed(["assistência material em caso de atraso do voo"])[0]

    assert len(vector) == EMBEDDING_DIMENSIONS == 1536
    assert math.isclose(math.sqrt(_dot(vector, vector)), 1.0)


def test_texts_with_words_in_common_are_closer_than_texts_with_none() -> None:
    embedder = HashingEmbedder()
    delay, delay_again, baggage = embedder.embed(
        ["assistência material em caso de atraso", "atraso superior a quatro horas", "bagagem"]
    )

    assert _dot(delay, delay_again) > _dot(delay, baggage)
    assert _dot(delay, baggage) == pytest.approx(0.0)


def test_inflected_forms_meet_through_the_first_five_letters() -> None:
    first, second = HashingEmbedder().embed(["atrasou", "atraso"])

    assert first == second


def test_accents_and_case_do_not_matter() -> None:
    first, second = HashingEmbedder().embed(["ASSISTÊNCIA", "assistencia"])

    assert first == second


def test_words_shorter_than_three_letters_are_ignored() -> None:
    vector = HashingEmbedder().embed(["de em o atraso"])[0]

    assert _nonzero_positions(vector) == [1424]


def test_repeating_a_word_adds_one_plus_log_of_its_count() -> None:
    embedder = HashingEmbedder()
    # "atraso" x3 weighs 1 + ln(3); "bagagem" x1 weighs 1.
    vector = embedder.embed(["atraso atraso atraso bagagem"])[0]

    heavy, light = vector[1424], vector[380]
    assert heavy / light == pytest.approx(1 + math.log(3))


def test_text_with_no_words_gives_a_vector_of_zeros() -> None:
    vector = HashingEmbedder().embed(["12 de 3 ??"])[0]

    assert len(vector) == EMBEDDING_DIMENSIONS
    assert not any(vector)


def test_embed_keeps_the_order_and_accepts_an_empty_list() -> None:
    embedder = HashingEmbedder()

    assert embedder.embed([]) == []
    atraso, bagagem = embedder.embed(["atraso", "bagagem"])
    assert embedder.embed(["bagagem", "atraso"]) == [bagagem, atraso]


def test_hashing_embedder_identifies_itself() -> None:
    embedder = HashingEmbedder()

    assert embedder.name == "hashing-v1"
    assert embedder.dimensions == EMBEDDING_DIMENSIONS


# --- OpenAIEmbedder (with a fake client, no network) -----------------------------------------


class FakeEmbeddingsApi:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        texts = kwargs["input"]
        # Answer out of order on purpose: the embedder must sort by `index`.
        items = [
            SimpleNamespace(index=index, embedding=[float(index)] * 3)
            for index in range(len(texts))
        ]
        return SimpleNamespace(data=list(reversed(items)))


class FakeClient:
    def __init__(self) -> None:
        self.embeddings = FakeEmbeddingsApi()


def test_openai_embedder_keeps_the_order_by_index_and_sends_dimensions() -> None:
    client = FakeClient()
    embedder = OpenAIEmbedder("text-embedding-3-large", "sk-test", client=client)

    vectors = embedder.embed(["a", "b", "c"])

    assert vectors == [[0.0] * 3, [1.0] * 3, [2.0] * 3]
    assert len(client.embeddings.calls) == 1
    assert client.embeddings.calls[0] == {
        "model": "text-embedding-3-large",
        "input": ["a", "b", "c"],
        "dimensions": EMBEDDING_DIMENSIONS,
    }


def test_openai_embedder_makes_no_request_for_an_empty_list() -> None:
    client = FakeClient()

    assert OpenAIEmbedder("m", "sk-test", client=client).embed([]) == []
    assert client.embeddings.calls == []


def test_openai_embedder_identifies_itself() -> None:
    embedder = OpenAIEmbedder("text-embedding-3-small", "sk-test", client=FakeClient())

    assert embedder.name == "openai:text-embedding-3-small"
    assert embedder.dimensions == EMBEDDING_DIMENSIONS


def test_openai_embedder_does_not_leak_the_key_in_its_repr() -> None:
    embedder = OpenAIEmbedder("m", "sk-very-secret")

    assert "sk-very-secret" not in repr(embedder)


# --- build_embedder --------------------------------------------------------------------------


def test_scripted_mode_builds_the_hashing_embedder() -> None:
    embedder = build_embedder(Settings(mode=Mode.SCRIPTED))

    assert isinstance(embedder, HashingEmbedder)


def test_live_mode_builds_the_openai_embedder_with_the_configured_model() -> None:
    settings = Settings(mode=Mode.LIVE, openai_api_key="sk-test", embedding_model="m-1")

    embedder = build_embedder(settings)

    assert isinstance(embedder, OpenAIEmbedder)
    assert embedder.name == "openai:m-1"


def test_the_openai_client_has_a_short_timeout_and_few_retries() -> None:
    settings = Settings(
        mode=Mode.LIVE, openai_api_key="sk-test", openai_timeout_seconds=7, openai_max_retries=1
    )

    embedder = build_embedder(settings)

    assert isinstance(embedder, OpenAIEmbedder)
    assert embedder._client.timeout == 7
    assert embedder._client.max_retries == 1


@pytest.mark.parametrize("key", [None, "", "   "])
def test_live_mode_without_a_key_names_the_variable(key: str | None) -> None:
    settings = Settings(mode=Mode.LIVE, openai_api_key=key)

    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_embedder(settings)


# --- live ------------------------------------------------------------------------------------


@pytest.mark.live
def test_real_api_returns_vectors_of_the_project_length() -> None:
    settings = Settings(mode=Mode.LIVE)
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        pytest.skip("OPENAI_API_KEY is not set")

    vectors = build_embedder(settings).embed(["atraso de voo"])

    assert len(vectors) == 1
    assert len(vectors[0]) == EMBEDDING_DIMENSIONS
