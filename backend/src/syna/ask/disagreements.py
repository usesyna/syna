"""The sources of an answer that say different things.

The model that answers marks them in the same answer (:data:`RULE`): no other call is made.
Syna keeps a mark only when both sources exist, are cited and are two different items, adds
what is already known of the facts and sources cited (``syna.contradictions``), and leaves out
what a reviewer has decided. The dates and the words shown next to each source are Syna's,
taken from the source: the model only gives two numbers.
"""

import re
import uuid
from collections.abc import Mapping, Sequence

from syna.contradictions.models import Relation, Status
from syna.contradictions.service import Between
from syna.search.text import fold

type Numbers = tuple[int, int]

#: The most pairs told of one answer.
MAX_PAIRS = 3
MAX_QUOTE = 280

RULE = (
    "After the answer, on a line of its own, mark each pair of sources that disagree with their "
    "two numbers, like [DISAGREE 1 3]: only sources you cited, that say of the same thing what "
    "cannot both be true now. Do not mark sources that complete each other, speak of different "
    "cases, or that a source or the reviewers say were replaced. Never explain the mark"
)

MARK = re.compile(r"\[\s*DISAGREE\b([^\]\n]*)(?:\]|(?=\n)|\Z)", re.IGNORECASE)
_CITATIONS = re.compile(r"((?:\[\s*\d+(?:\s*[,;]\s*\d+)*\s*\]\s*)+)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"\d+(?:[.,:]\d+)*|\w{3,}")


def unmarked(text: str) -> str:
    """A text given to the model, with no mark in it that an answer could repeat."""
    return MARK.sub(lambda mark: f"({mark[0][1:]}", text)


def marked(text: str, cited: Sequence[int]) -> tuple[Numbers, ...]:
    """The pairs of cited sources a model marked in its answer."""
    pairs: list[Numbers] = []
    for mark in MARK.finditer(text):
        numbers = [int(number) for number in re.findall(r"\d{1,4}", mark[1])]
        # Of three or more, the first is told against each of the others.
        pairs += [
            (min(numbers[0], other), max(numbers[0], other))
            for other in numbers[1:]
            if other != numbers[0] and {numbers[0], other} <= set(cited)
        ]
    return tuple(dict.fromkeys(pairs))[:MAX_PAIRS]


def told(
    marks: Sequence[Numbers], items: Mapping[int, uuid.UUID], relations: Sequence[Between]
) -> tuple[Numbers, ...]:
    """The pairs to tell of an answer: those already known to be open among the sources it
    cites (``items``: the memory item of each number), then those the model marked that
    nobody has decided."""
    numbers: dict[uuid.UUID, int] = {}
    for number, item_id in sorted(items.items()):
        numbers.setdefault(item_id, number)
    open_pairs, settled = [], set()
    for relation in relations:
        first, second = numbers.get(relation.first_id), numbers.get(relation.second_id)
        if first is None or second is None:
            continue
        pair = (min(first, second), max(first, second))
        if relation.status is Status.OPEN and relation.relation is not Relation.DUPLICATE:
            open_pairs.append(pair)
        else:
            settled.add(pair)
    for first, second in marks:
        # Two passages of one item count as that item.
        pair = tuple(sorted(numbers.get(items[n], n) if n in items else n for n in (first, second)))
        if pair[0] != pair[1] and pair not in settled:
            open_pairs.append((pair[0], pair[1]))
    return tuple(dict.fromkeys(open_pairs))[:MAX_PAIRS]


def quote(text: str | None, answer: str, number: int) -> str | None:
    """The sentence of a source closest to what the answer says citing it, word for word."""
    sentences = [found for part in _SENTENCE.split(text or "") if (found := " ".join(part.split()))]
    if not sentences:
        return None
    said: set[str] = set()
    for paragraph in answer.splitlines():
        # A citation speaks for the text since the one before it.
        parts = _CITATIONS.split(paragraph)
        for before, citations in zip(parts[::2], parts[1::2], strict=False):
            if str(number) in re.findall(r"\d+", citations):
                said |= _words(before)

    def score(sentence: str) -> int:
        # What sources disagree about is often a number.
        return sum(3 if word[0].isdigit() else 1 for word in _words(sentence) & said)

    return max(sentences, key=score)


def shortened(text: str | None) -> str | None:
    if text is None or len(text) <= MAX_QUOTE:
        return text
    return text[: MAX_QUOTE - 1].rsplit(" ", 1)[0].rstrip() + "…"


def _words(text: str) -> set[str]:
    return set(_WORD.findall(fold(text)))
