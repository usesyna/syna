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

from sqlalchemy import ColumnElement, func, literal, literal_column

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
    """A ``tsquery`` in text form: every typed word as a prefix of a title word.

    The parser of the index keeps some words with punctuation inside whole
    (``3.0``, ``v2.1``, ``ops@example.com``) and splits others (``x_y``), so a
    word typed with punctuation inside matches either way: as one prefix, or as
    the prefixes of its pieces. Each word is a quoted lexeme, so what a person
    types cannot change the query syntax. None when nothing is left.
    """
    words: list[str] = []
    for chunk in fold(text).split():
        pieces = _PREFIX_WORD.findall(chunk)
        if not pieces:
            continue
        whole = chunk[chunk.find(pieces[0]) : chunk.rfind(pieces[-1]) + len(pieces[-1])]
        alone = " & ".join(_prefix(piece) for piece in pieces)
        words.append(alone if len(pieces) == 1 else f"({_prefix(whole)} | ({alone}))")
    return " & ".join(words[:MAX_PREFIX_WORDS]) or None


def _prefix(lexeme: str) -> str:
    """A lexeme of a title, quoted for a ``tsquery``, matched as a prefix."""
    escaped = lexeme.replace("\\", "\\\\").replace("'", "''")
    return f"'{escaped}':*A"


def text_query(query: object) -> ColumnElement:
    """``tsquery`` of what a person typed (web search syntax: quotes, ``-word``, ``or``)."""
    return _concat(
        [func.websearch_to_tsquery(_config(config), func.unaccent(query)) for config in CONFIGS]
    )


def term_query(term: "Term") -> ColumnElement:
    """``tsquery`` of one term of a question: its analyses OR-ed, and its prefixes when long."""
    value = f'"{term.text}"' if term.phrase else term.text
    parts = [text_query(literal(value))]
    if term.prefix is not None:
        # Letters only: nothing in it can change the query syntax.
        parts += [func.to_tsquery(_config(c), literal(f"{term.prefix}:*")) for c in CONFIGS]
    return _concat(parts)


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


# --- Questions ----------------------------------------------------------------

# Words that say nothing about what a question looks for, in the languages Syna ships,
# folded. Postgres drops some of them per analysis, not all ("quando" stays in Italian).
_STOP_WORDS = """
    a about after all also am an and any are as at be been before being between both but by
    can could did do does doing done each either for from get got had has have having he her
    here hers him his how i if in into is it its just know let me might more most much must my
    no nor not of off on once only or other our ours out over please same shall she should so
    some such tell than that the their theirs them then there these they this those through to
    too under until up us very was we were what whats when where which while who whom whose
    why will with would yes you your yours
    ad agli ai al alla alle allo all anche avere avete abbiamo c ce chi che ci cio co col coi
    come con cosa cos da dagli dai dal dalla dalle dallo dall degli dei del della delle dello
    dell di dimmi dove e ed era erano essere fa fra gia gli ha hai hanno ho il in io la le lei
    li lo loro lui ma me mi mia mie miei mio ne negli nei nel nella nelle nello nell no noi non
    o od ogni per perche piu po poco puoi qual quale quali quando quanta quante quanti quanto
    quella quelle quelli quello quell questa queste questi questo quest sai se sei si siamo
    siete sono sta stata stato su sua sue sugli sui sul sulla sulle sullo sull suo suoi te ti
    tra tu tua tue tuo tuoi tutti tutto un una uno vi voi
"""
STOP_WORDS = frozenset(_STOP_WORDS.split())
# Words of at least this length also match as prefixes when answering a question,
# which absorbs plurals and verb endings the stemmers leave apart ("scade", "scadenza").
PREFIX_MIN_LENGTH = 5
MAX_QUESTION_TERMS = 12
_PHRASE = re.compile(r'"([^"]*)"|“([^”]*)”')
# A word, a code ("INV-204", "v2.1") or a number; ``-word`` after a space excludes it.
_QUESTION_TOKEN = re.compile(r"(?:(?<!\S)(-))?([^\W_]+(?:[-./:][^\W_]+)*)")


@dataclass(frozen=True, slots=True)
class Term:
    """A meaningful part of a question: a word, a code, a number or a quoted phrase."""

    text: str
    phrase: bool = False
    # Letters only, set when the term may also match as a prefix.
    prefix: str | None = None


@dataclass(frozen=True, slots=True)
class QuestionTerms:
    terms: list[Term]
    # Words written as ``-word``: passages with them are left out.
    excluded: list[str]

    @property
    def words(self) -> list[str]:
        """Every word of the terms, for highlighting and the title boost."""
        return [word for term in self.terms for word in _WORD.findall(term.text)]


def question_terms(question: str) -> QuestionTerms:
    """What a question is about: its words without stop words, its codes, numbers and phrases.

    Everything is folded (lower case, no accents). A quoted phrase stays one term,
    stop words included. Punctuation and question words are dropped.
    """
    terms: list[Term] = []
    excluded: list[str] = []

    def add(term: Term) -> None:
        if term not in terms and len(terms) < MAX_QUESTION_TERMS:
            terms.append(term)

    rest = []
    position = 0
    for match in _PHRASE.finditer(question):
        rest.append(question[position : match.start()])
        position = match.end()
        words = _PREFIX_WORD.findall(fold(match.group(1) or match.group(2) or ""))
        if len(words) > 1:
            add(Term(" ".join(words), phrase=True))
        else:
            rest.append(f" {' '.join(words)} ")
    rest.append(question[position:])
    for minus, token in _QUESTION_TOKEN.findall(" ".join(rest)):
        token = fold(token)
        if token in STOP_WORDS or (len(token) == 1 and not token.isdigit()):
            continue
        if minus:
            excluded.append(token)
            continue
        prefix = token if token.isalpha() and len(token) >= PREFIX_MIN_LENGTH else None
        add(Term(token, prefix=prefix))
    return QuestionTerms(terms, excluded)


# As ``websearch_to_tsquery`` takes them, once ``unaccent`` made every dash one.
_DASH = r"-\u2010\u2011\u2013\u2014\u2212"
_EXCLUDED = re.compile(rf'(?<!\w)[{_DASH}][{_DASH}\s]*("[^"]*"?|[^\s"]+)')


def without_excluded(query: str) -> str:
    """The query without the words it leaves out (``-word``, ``-"some words"``)."""
    return " ".join(_EXCLUDED.sub(" ", query).split())


def excluded_words(query: str) -> list[str]:
    """What :func:`without_excluded` takes away, each word or phrase as it is written."""
    return _EXCLUDED.findall(query)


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
