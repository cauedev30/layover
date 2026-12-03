from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from layover.agent.deps import Deps
from layover.agent.scripted import ScriptedChatModel
from layover.agent.tools import SearchRulesArgs, search_rules
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights
from layover.rag.chunking import SourceChunk, split_articles, split_sections
from layover.rag.static import SOURCE, StaticRetriever
from layover.rag.types import RuleChunk

DATA = Path(__file__).parents[2] / "data" / "anac"
EXCERPT = Path(__file__).parent / "fixtures" / "excerpt.md"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _by_article(chunks: list[SourceChunk]) -> dict[str | None, SourceChunk]:
    return {chunk.article: chunk for chunk in chunks}


# --- the excerpt -------------------------------------------------------------------------------


def test_each_article_of_the_excerpt_gives_one_chunk_with_its_bare_number():
    chunks = split_articles(_read(EXCERPT))

    assert [chunk.article for chunk in chunks] == ["1", "2", "10", "25-A", "26", "32"]
    assert {chunk.source for chunk in chunks} == {SOURCE}


def test_the_text_starts_at_the_article_and_leaves_out_the_markdown_title():
    chunks = _by_article(split_articles(_read(EXCERPT)))

    assert chunks["2"].text == "Art. 2º Opens with an ordinal."
    assert chunks["10"].text.startswith("Art. 10. Opens with a dot.")
    assert not any("## " in chunk.text for chunk in chunks.values())


def test_a_paragraph_and_the_items_stay_in_their_article():
    chunks = _by_article(split_articles(_read(EXCERPT)))

    assert chunks["1"].text == (
        "Art. 1º First article, before any chapter.\n\nParágrafo único. Its only paragraph."
    )
    assert chunks["10"].text == (
        "Art. 10. Opens with a dot.\n\n§ 1º A paragraph.\n\nI - first item;\n\nII - second item."
    )


def test_the_heading_is_the_innermost_title_without_its_label():
    chunks = _by_article(split_articles(_read(EXCERPT)))

    assert chunks["1"].heading == ""
    assert chunks["2"].heading == "Da Oferta"
    assert chunks["25-A"].heading == "Da Oferta"
    assert chunks["26"].heading == "Do Atraso"


def test_a_chapter_without_sections_gives_its_own_title_as_heading():
    chunks = _by_article(split_articles(_read(EXCERPT)))

    assert chunks["32"].heading == "DAS DISPOSIÇÕES FINAIS"


def test_the_preamble_and_the_annex_give_no_chunk_and_the_signature_stays():
    chunks = _by_article(split_articles(_read(EXCERPT)))
    joined = "\n".join(chunk.text for chunk in chunks.values())

    assert "Preamble" not in joined
    assert "Valores de multas" not in joined
    assert chunks["32"].text.endswith("FULANO DE TAL\n\nDiretor-Presidente")


def test_chunks_are_frozen():
    chunk = split_articles(_read(EXCERPT))[0]

    with pytest.raises(ValidationError, match="frozen"):
        chunk.text = "changed"


# --- the real Resolution -----------------------------------------------------------------------


def test_the_resolution_gives_49_distinct_articles_with_text():
    chunks = split_articles(_read(DATA / "resolucao-400.md"))
    numbers = [chunk.article for chunk in chunks]

    assert len(chunks) == 49
    assert len(set(numbers)) == 49
    assert numbers[:2] == ["1", "2"]
    assert {"25-A", "25-B", "27-A", "27-B", "45"} <= set(numbers)
    assert all(chunk.text.strip() for chunk in chunks)


def test_no_article_of_the_resolution_contains_a_markdown_title_line():
    chunks = split_articles(_read(DATA / "resolucao-400.md"))

    for chunk in chunks:
        assert not any(line.startswith("#") for line in chunk.text.splitlines()), chunk.article


def test_every_article_text_opens_with_its_own_number():
    chunks = split_articles(_read(DATA / "resolucao-400.md"))

    for chunk in chunks:
        assert chunk.text.startswith(f"Art. {chunk.article}"), chunk.article


def test_article_21_is_under_the_section_on_delay_and_cancellation():
    chunks = _by_article(split_articles(_read(DATA / "resolucao-400.md")))

    assert chunks["21"].heading == ("Do Atraso, Cancelamento, Interrupção do Serviço e Preterição")
    assert chunks["1"].heading == ""
    assert chunks["32"].heading.startswith("DAS OBRIGAÇÕES POSTERIORES")


# --- the passenger-rights pages ----------------------------------------------------------------


def test_the_passenger_pages_give_chunks_without_article_and_without_page_noise():
    chunks = split_sections(_read(DATA / "passenger-rights.md"))

    assert len(chunks) > 15
    assert all(chunk.article is None for chunk in chunks)
    for chunk in chunks:
        assert chunk.text.strip()
        assert "---" not in chunk.text.splitlines()
        assert not any(line.startswith("URL:") for line in chunk.text.splitlines())
        assert not any(line.startswith("#") for line in chunk.text.splitlines())


def test_the_source_of_a_section_is_its_page_title():
    chunks = split_sections(_read(DATA / "passenger-rights.md"))
    sources = {chunk.heading: chunk.source for chunk in chunks}

    assert sources["Bagagem despachada"] == "Bagagem"
    assert (
        sources["Assistência material"]
        == "Atrasos, cancelamentos, negativa de embarque e assistências"
    )
    assert sources["Assistência ao passageiro"].startswith("Nota do Ministério de Portos")


def test_both_levels_of_title_open_a_section_and_a_title_without_text_gives_none():
    text = (
        "intro\n\n---\n\n# Página 1: Um\n\nURL: x\n\n## Vazio\n\n### Fundo\n\nCorpo.\n\n"
        "## Outro\n\nMais.\n\n---\n\n# Página 2: Dois\n\n## Último\n\nFim.\n"
    )

    chunks = split_sections(text)

    assert [(c.source, c.heading, c.text) for c in chunks] == [
        ("Um", "Fundo", "Corpo."),
        ("Um", "Outro", "Mais."),
        ("Dois", "Último", "Fim."),
    ]


# --- search_rules over real chunks -------------------------------------------------------------


def _deps_with(chunks: list[SourceChunk]) -> Deps:
    rule_chunks = [RuleChunk(**chunk.model_dump(), score=0.0) for chunk in chunks]
    return Deps(
        model=ScriptedChatModel(scripts={}),
        retriever=StaticRetriever(rule_chunks),
        ledger=InMemoryRefundLedger(),
        clock=lambda: datetime(2026, 12, 3, 15, 0, tzinfo=UTC),
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )


def test_search_rules_shows_the_label_once_for_arts_1_and_21():
    chunks = _by_article(split_articles(_read(DATA / "resolucao-400.md")))
    deps = _deps_with([chunks["1"], chunks["21"]])

    art_1 = search_rules({}, SearchRulesArgs(query="estabelecer condições gerais"), deps)
    art_21 = search_rules({}, SearchRulesArgs(query="alternativas reacomodação"), deps)

    assert art_1.content.startswith("Art. 1º Estabelecer")
    assert "Art. 1:" not in art_1.content
    assert art_21.content.startswith("Art. 21. O transportador")
    assert "Art. 21:" not in art_21.content
