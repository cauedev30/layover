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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("arts. 21 e 28", ["21", "28"]),
        ("Arts. 11, 21 e 29", ["11", "21", "29"]),
        ("artigos 21 e 28", ["21", "28"]),
        ("Artigos 21, 28 e 29 da Resolução", ["21", "28", "29"]),
        ("arts. 21 ou 28", ["21", "28"]),
        ("arts. 11 e 20", ["11", "20"]),
        ("arts. 1º e 21", ["1", "21"]),
    ],
)
def test_a_plural_opening_reads_the_whole_list(text, expected):
    assert extract_articles(text) == expected


@pytest.mark.parametrize("text", ["arts. 21, I, e 28", "arts. 21, I e 28", "arts. 21, II, 28"])
def test_an_inciso_inside_a_list_neither_stops_it_nor_counts_as_an_article(text):
    assert extract_articles(text) == ["21", "28"]


def test_letter_suffixes_inside_a_list_are_kept():
    assert extract_articles("arts. 25-A e 25-B") == ["25-A", "25-B"]


def test_a_singular_opening_reads_only_its_own_number():
    assert extract_articles("art. 21 e o 28") == ["21"]
    assert extract_articles("art. 21 e 28") == ["21"]


def test_a_list_stops_where_the_numbers_stop():
    assert extract_articles("arts. 21 e 28 da Resolução 400") == ["21", "28"]
    assert extract_articles("arts. 21, I") == ["21"]


def test_a_list_followed_by_a_singular_article_reads_both():
    assert extract_articles("arts. 21 e 28 e depois o art. 11") == ["21", "28", "11"]
