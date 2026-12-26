"""Words a person asked to be told about: how they are kept, and whether a text holds one.

A word counts in any case and with or without accents, and only as a whole word: ``rossi``
finds "Rossi," and "ROSSÌ", never "arrossire". An entry of several words is found as that
phrase, whatever the spaces between them.
"""

import re
import unicodedata
from collections.abc import Iterable

MAX_KEYWORDS = 50
MIN_LENGTH = 2
MAX_LENGTH = 60

# What a message points at (a person, a page, an emoji) is an address, not words.
_REFERENCE = re.compile(r"\[\[[^\[\]]*\]\]")


def fold(text: str) -> str:
    """The text as words are compared: no accents, no case, single spaces."""
    bare = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(bare.casefold().split())


def clean(words: Iterable[str]) -> list[str]:
    """The words to keep, as they were written, each once. ``ValueError`` when one is too
    short, too long or holds no letter or digit, or when there are too many."""
    kept: dict[str, str] = {}
    for word in words:
        word = " ".join(word.split())
        folded = fold(word)
        if not word:
            continue
        if not MIN_LENGTH <= len(word) <= MAX_LENGTH or not re.search(r"[^\W_]", folded):
            raise ValueError(f"Each word takes {MIN_LENGTH} to {MAX_LENGTH} characters")
        kept.setdefault(folded, word)
    if len(kept) > MAX_KEYWORDS:
        raise ValueError(f"At most {MAX_KEYWORDS} words")
    return list(kept.values())


def prepared(body: str) -> str:
    """A message body ready for :func:`holds`: folded once, compared with many words."""
    return fold(_REFERENCE.sub(" ", body))


def holds(text: str, words: Iterable[str]) -> bool:
    """Whether a text of :func:`prepared` holds one of the words, whole."""
    return any(
        re.search(rf"(?<!\w){re.escape(folded)}(?!\w)", text) is not None
        for folded in map(fold, words)
        if folded and folded in text
    )
