import pytest

from layover.citations import extract_articles


@pytest.mark.parametrize(
    "text",
    ["Art. 21", "art. 21", "artigo 21", "conforme o Artigo 21 da resolução", "(art. 21)"],
)
def test_the_three_spellings_give_the_bare_number(text):
    assert extract_articles(text) == ["21"]


def test_a_letter_suffix_is_kept():
    assert extract_articles("veja o art. 25-A") == ["25-A"]


def test_the_ordinal_sign_and_the_inciso_are_dropped():
    assert extract_articles("Art. 1º e Art. 21, II") == ["1", "21"]


def test_repeats_are_removed_and_order_is_kept():
    assert extract_articles("Art. 28, depois art. 21, de novo Art. 28") == ["28", "21"]


def test_text_without_an_article_gives_an_empty_list():
    assert extract_articles("O voo atrasou cinco horas.") == []


def test_a_word_that_only_ends_in_art_is_not_an_article():
    assert extract_articles("Part. 5 do plano") == []


def test_a_plural_opening_gives_the_first_number_only():
    assert extract_articles("arts. 11 e 20") == ["11"]
    assert extract_articles("Artigos 21 e 28") == ["21"]
