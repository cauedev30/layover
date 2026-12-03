"""Splits the Markdown files in `data/anac/` into chunks: one per article, or one per page section.

This is pure text work, with no database and no network: the chunks go on to the embedder and
the vector store. `split_articles` reads `resolucao-400.md`; `split_sections` reads
`passenger-rights.md`.
"""

import re

from pydantic import BaseModel, ConfigDict

from layover.rag.static import SOURCE

_ARTICLE_TITLE = re.compile(r"^## Art\. (?P<number>\d+(?:-[A-Z])?)º?\s*$")
_PAGE_TITLE = re.compile(r"^# Página \d+: (?P<title>.+?)\s*$")


class SourceChunk(BaseModel):
    """A passage cut from a source file, before it has an embedding or a score."""

    model_config = ConfigDict(frozen=True)

    source: str
    article: str | None
    heading: str
    text: str


def _next_text_line(lines: list[str], start: int) -> str:
    """The first non-empty line from `start` on, which is the title of a chapter or section."""
    return next((line.strip() for line in lines[start:] if line.strip()), "")


def split_articles(text: str) -> list[SourceChunk]:
    """The Resolution, one chunk per article.

    An article starts at its `## Art. N` line and ends at the next `#` or `##` line. The preamble
    and the annex are not articles. `heading` is the title of the innermost chapter or section.
    """
    lines = text.splitlines()
    chunks: list[SourceChunk] = []
    heading = ""
    number: str | None = None
    body: list[str] = []

    def close() -> None:
        content = "\n".join(body).strip()
        if number is not None and content:
            chunks.append(SourceChunk(source=SOURCE, article=number, heading=heading, text=content))

    for position, line in enumerate(lines):
        article = _ARTICLE_TITLE.match(line)
        if article:
            close()
            number, body = article["number"], []
        elif line.startswith("# "):
            # a chapter, a section or the annex: it ends the article, and its title line is not text
            close()
            number, body = None, []
            label = line[2:].strip()
            if label.upper().startswith("CAPÍTULO") or label.startswith("Seção"):
                heading = _next_text_line(lines, position + 1)
        elif number is not None:
            body.append(line)
    close()
    return chunks


def split_sections(text: str) -> list[SourceChunk]:
    """The passenger-rights pages, one chunk per `##` or `###` title; `article` is always None."""
    chunks: list[SourceChunk] = []
    source: str | None = None
    heading: str | None = None
    body: list[str] = []

    def close() -> None:
        content = "\n".join(body).strip()
        if source is not None and heading is not None and content:
            chunks.append(SourceChunk(source=source, article=None, heading=heading, text=content))

    for line in text.splitlines():
        page = _PAGE_TITLE.match(line)
        if page:
            close()
            source, heading, body = page["title"], None, []
        elif line.strip() == "---":
            close()
            heading, body = None, []
        elif line.startswith(("## ", "### ")):
            close()
            heading, body = line.lstrip("#").strip(), []
        elif heading is not None:
            body.append(line)
    close()
    return chunks
