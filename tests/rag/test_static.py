from pathlib import Path

import pytest

from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.types import RuleChunk

RESOLUTION = Path(__file__).parents[2] / "data" / "anac" / "resolucao-400.md"


def _chunk(heading: str, text: str, article: str | None = None) -> RuleChunk:
    return RuleChunk(source="test", article=article, heading=heading, text=text, score=0.0)


def test_chunks_are_ranked_by_distinct_query_words_found():
    retriever = StaticRetriever(
        [
            _chunk("one", "reembolso do bilhete"),
            _chunk("two", "reembolso e reacomodação gratuita"),
            _chunk("three", "assistência material"),
        ]
    )

    found = retriever.search("reembolso ou reacomodação")

    assert [chunk.heading for chunk in found] == ["two", "one"]
    assert [chunk.score for chunk in found] == [2.0, 1.0]


def test_a_repeated_query_word_counts_once_and_case_is_ignored():
    retriever = StaticRetriever([_chunk("one", "Reembolso")])

    found = retriever.search("REEMBOLSO reembolso Reembolso")

    assert [chunk.score for chunk in found] == [1.0]


def test_short_words_do_not_count():
    retriever = StaticRetriever([_chunk("one", "voo de ida e a volta")])

    assert retriever.search("o voo de ida") == []


def test_chunks_with_no_match_are_dropped_and_k_limits_the_result():
    retriever = StaticRetriever([_chunk(str(n), "reembolso") for n in range(5)])

    assert len(retriever.search("reembolso", k=2)) == 2
    assert retriever.search("hospedagem") == []


def test_sample_rules_cover_the_six_articles():
    assert {chunk.article for chunk in SAMPLE_RULES} == {"11", "20", "21", "27", "28", "29"}


@pytest.mark.parametrize("chunk", SAMPLE_RULES, ids=lambda chunk: f"art-{chunk.article}")
def test_every_quoted_paragraph_exists_in_the_resolution_file(chunk):
    lines = {line.strip() for line in RESOLUTION.read_text(encoding="utf-8").splitlines()}

    paragraphs = chunk.text.split("\n\n")

    assert paragraphs[0].startswith(f"Art. {chunk.article}.")
    for paragraph in paragraphs:
        assert paragraph in lines


def test_the_sample_rules_answer_a_refund_question():
    found = StaticRetriever(SAMPLE_RULES).search("reembolso prazo sete dias")

    assert found[0].article == "29"


def test_by_article_gives_the_first_chunk_of_that_article_with_score_one():
    retriever = StaticRetriever(
        [_chunk("a", "um", article="21"), _chunk("b", "dois", article="21"), _chunk("c", "x", "28")]
    )

    found = retriever.by_article("21")

    assert found is not None
    assert (found.heading, found.article, found.score) == ("a", "21", 1.0)


def test_by_article_is_none_for_an_article_that_is_not_there_and_matches_exactly():
    retriever = StaticRetriever([_chunk("a", "um", article="25-A"), _chunk("b", "dois")])

    assert retriever.by_article("25") is None
    assert retriever.by_article("99") is None
    assert retriever.by_article("25-A") is not None


def test_by_article_reads_the_sample_rules():
    found = StaticRetriever(SAMPLE_RULES).by_article("28")

    assert found is not None
    assert found.text.startswith("Art. 28.")
