"""Text handling of the index: chunks, text vectors and queries, snippets.

Language
--------
A workspace often mixes Italian and English (an Italian team writing in
English tickets), so the language is not a workspace setting. Every text is
analysed three times into one ``tsvector``: with ``simple`` (exact words) and
with the ``english`` and ``italian`` stemmers, always after ``unaccent``. A
query is analysed the same three ways and the three ``tsquery`` are OR-ed: it
matches when all its words match in at least one of the analyses. So
"contratto" finds "contratti", "deploy" finds "deployment", "citta" finds
"città", and a word unknown to both stemmers still matches exactly. The cost
is a larger vector and the odd cross-language stem collision, which ranking
absorbs. Changing the analysis means bumping ``INDEX_VERSION``
(``syna.search.indexing``): entries of older versions are rebuilt.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from functools import reduce

from sqlalchemy import ColumnElement, func, literal_column

CONFIGS = ("simple", "english", "italian")

# Characters per chunk and how much consecutive chunks share.
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 200
SNIPPET_LENGTH = 280

_BREAKS = ("\n\n", "\n", ". ", " ")
_WORD = re.compile(r"\w+")
_QUERY_WORD = re.compile(r"(-?)(\w+)")
_PREFIX_WORD = re.compile(r"[^\W_]+")
MAX_PREFIX_WORDS = 8


# --- Chunks -----------------------------------------------------------------


def chunk_text(body: str) -> list[str]:
    """Split a body into overlapping chunks, cutting at paragraph, line, sentence or word ends.

    Always returns at least one chunk (possibly empty), so an item with only a
    title is still indexed.
    """
    text = body.strip()
    if len(text) <= CHUNK_SIZE:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            for separator in _BREAKS:
                cut = text.rfind(separator, start + CHUNK_SIZE // 2, end)
                if cut != -1:
                    end = cut + len(separator)
                    break
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        overlap_start = max(end - CHUNK_OVERLAP, start + 1)
        space = text.find(" ", overlap_start, end)
        start = space + 1 if space != -1 else overlap_start
    return chunks or [""]


def chunk_hash(title: str, body: str, labels: str = "") -> str:
    return hashlib.sha256(f"{title}\x00{body}\x00{labels}".encode()).hexdigest()


def embedding_input(title: str, body: str) -> str:
    """What the embedding model reads for a chunk: the title carries the context."""
    return f"{title}\n\n{body}".strip() if title else body.strip()


# --- Full text in SQL -------------------------------------------------------


def _config(name: str) -> ColumnElement:
    return literal_column(f"'{name}'::regconfig")


def _concat(parts: list[ColumnElement]) -> ColumnElement:
    return reduce(lambda left, right: left.op("||")(right), parts)


def document_vector(title: object, body: object, labels: object = "") -> ColumnElement:
    """``tsvector`` of a chunk: the title with weight A, the body B, the labels C."""
    return _concat(
        [
            func.setweight(
                func.to_tsvector(_config(config), func.unaccent(value)),
                literal_column(f"'{weight}'::\"char\""),
            )
            for weight, value in (("A", title), ("B", body), ("C", labels))
            for config in CONFIGS
        ]
    )


def prefix_query(text: str) -> str | None:
    """A ``to_tsquery('simple', ...)`` string: every typed word as a prefix of a title word.

    Only letters and digits reach it, so what a person types cannot change the
    query syntax. None when nothing is left.
    """
    words = _PREFIX_WORD.findall(fold(text))[:MAX_PREFIX_WORDS]
    return " & ".join(f"{word}:*A" for word in words) or None


def text_query(query: object) -> ColumnElement:
    """``tsquery`` of what a person typed (web search syntax: quotes, ``-word``, ``or``)."""
    return _concat(
        [func.websearch_to_tsquery(_config(config), func.unaccent(query)) for config in CONFIGS]
    )


# --- Matching and snippets in Python ----------------------------------------


def fold(text: str) -> str:
    """Lower case without accents, as ``unaccent`` and the analysis see it."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def query_terms(query: str) -> list[str]:
    """The words a query looks for, folded; excluded words (``-word``) and ``or`` left out."""
    return [
        fold(word)
        for minus, word in _QUERY_WORD.findall(query)
        if not minus and word.lower() != "or"
    ]


def term_matches(word: str, term: str) -> bool:
    """Whether a folded word stands for a folded query term: same word or same stem, roughly."""
    if word == term:
        return True
    if len(term) < 4:
        return False
    return word.startswith(term[: max(4, len(term) - 2)])


def title_matches(title: str | None, terms: list[str]) -> bool:
    """Every term of the query is in the title."""
    if not title or not terms:
        return False
    words = [fold(word) for word in _WORD.findall(title)]
    return all(any(term_matches(word, term) for word in words) for term in terms)


def same_text(left: str | None, right: str) -> bool:
    """Equal once case, accents, punctuation and spacing are ignored."""
    if not left:
        return False
    return _WORD.findall(fold(left)) == _WORD.findall(fold(right))


@dataclass(frozen=True, slots=True)
class SnippetPart:
    """A run of plain text; ``match`` marks the words the query found."""

    text: str
    match: bool = False


def snippet(body: str, terms: list[str], length: int = SNIPPET_LENGTH) -> list[SnippetPart]:
    """A window of the body around the first matching word, split into plain-text parts.

    The parts are text, never markup: a client renders them as text nodes and
    emphasises the ``match`` ones.
    """
    flat = " ".join(body.split())
    words = list(_WORD.finditer(flat))
    hits = [word for word in words if any(term_matches(fold(word.group()), t) for t in terms)]
    start = 0
    if hits and hits[0].start() > length // 3:
        start = flat.rfind(" ", 0, max(0, hits[0].start() - length // 4)) + 1
    end = min(len(flat), start + length)
    if end < len(flat):
        space = flat.rfind(" ", start, end)
        end = space if space > start else end
    parts: list[SnippetPart] = []
    position = start
    for hit in hits:
        if hit.start() < start or hit.end() > end:
            continue
        if hit.start() > position:
            parts.append(SnippetPart(flat[position : hit.start()]))
        parts.append(SnippetPart(hit.group(), True))
        position = hit.end()
    if position < end:
        parts.append(SnippetPart(flat[position:end]))
    if start > 0:
        parts.insert(0, SnippetPart("…"))
    if end < len(flat):
        parts.append(SnippetPart("…"))
    return parts
