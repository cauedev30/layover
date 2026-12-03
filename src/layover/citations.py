"""Finding the articles of Resolution 400 that a text cites."""

import re

# "Art. 21", "art. 21", "artigo 21", "Art. 1º", "art. 25-A". The `\b` keeps "Part. 5" out, and the
# letter must touch the hyphen so that "art. 21 - a seguir" stays "21".
_ARTICLE = re.compile(r"\b(?:arts?\.|artigos?)\s*(\d+)\s*[º°]?(?:-([A-Za-z])\b)?", re.IGNORECASE)


def extract_articles(text: str) -> list[str]:
    """The bare article numbers `text` cites ("21", "25-A"), without repeats, in order.

    A plural opening ("arts. 11", "artigos 11") is read, but only its first number: the others of a
    list ("arts. 11 e 20") are not.
    """
    found: dict[str, None] = {}
    for number, letter in _ARTICLE.findall(text):
        found[f"{number}-{letter.upper()}" if letter else number] = None
    return list(found)
