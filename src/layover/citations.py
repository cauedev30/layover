"""Finding the articles of Resolution 400 that a text cites."""

import re

# The opening word and the first number: "Art. 21", "art. 21", "artigo 21", "Art. 1º", "art. 25-A".
# The `\b` keeps "Part. 5" out, and the letter must touch the hyphen so that "art. 21 - a seguir"
# stays "21". Group 1 is the opening, to tell the plural ("arts.", "artigos") from the singular.
_OPENING = re.compile(r"\b(arts?\.|artigos?)\s*(?=\d)", re.IGNORECASE)
_NUMBER = re.compile(r"(\d+)\s*[º°]?(?:-([A-Za-z])\b)?")
# What may sit between two numbers of a list: a comma, "e" or "ou", and an inciso in between
# ("arts. 21, I, e 28"; capital Roman numerals only). The next thing must be a digit.
_SEPARATOR = re.compile(
    r"\s*(?:,\s*(?:(?-i:[IVXLC]+)\b\s*,?\s*)?(?:(?:e|ou)\s+)?|(?:e|ou)\s+)(?=\d)",
    re.IGNORECASE,
)


def _is_plural(opening: str) -> bool:
    return opening.lower() in ("arts.", "artigos")


def extract_articles(text: str) -> list[str]:
    """The bare article numbers `text` cites ("21", "25-A"), without repeats, in order.

    A plural opening ("arts.", "artigos") reads the whole list that follows: "arts. 21 e 28",
    "arts. 11, 21 e 29", "arts. 25-A e 25-B", and "arts. 21, I, e 28" too (the inciso in between
    does not stop the list and is not an article). A singular opening reads its one number:
    "art. 21 e o 28" gives only "21".
    """
    found: dict[str, None] = {}
    for opening in _OPENING.finditer(text):
        position = opening.end()
        while number := _NUMBER.match(text, position):
            digits, letter = number.groups()
            found[f"{digits}-{letter.upper()}" if letter else digits] = None
            separator = _SEPARATOR.match(text, number.end())
            if not _is_plural(opening.group(1)) or separator is None:
                break
            position = separator.end()
    return list(found)
