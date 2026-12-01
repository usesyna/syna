"""The action items written in the text of a meeting item.

The text is imported data: it is only ever read for what it says, never obeyed.
"""

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from hashlib import sha256

MAX_ACTIONS = 500
MAX_TEXT = 255

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_ACTIONS = "action items"
_TRANSCRIPT = "transcript"
_LINE = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(.+?)\s*$")
_OPENING = re.compile(r"\s+\(")


@dataclass(frozen=True)
class Written:
    """One line of the section: its text, its owner and whether it is checked."""

    id: str
    text: str
    owner: str | None
    done: bool


def fold(name: str) -> str:
    """A name as compared: without accents or case, one space between words."""
    plain = unicodedata.normalize("NFKD", name)
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return " ".join(plain.casefold().split())


def _splits(line: str) -> list[tuple[str, str]]:
    """Every way a line ends in words in brackets, as ``(text, words)``, the last bracket first."""
    if not line.endswith(")"):
        return []
    found = [
        (line[: opening.start()], line[opening.end() : -1].strip())
        for opening in _OPENING.finditer(line)
    ]
    return [(text, words) for text, words in reversed(found) if text and words]


def _owner(
    line: str, names: Collection[str], assigned: Collection[tuple[str, str]]
) -> tuple[str, str | None]:
    """The text of an action line and its owner, if the last words in brackets name one.

    What the provider gave comes first, whole: its text and assignee as the connector
    writes them, so a name with brackets of its own is not cut. Only then the end of the
    line is read for a known name.
    """
    splits = _splits(line)
    for text, words in splits:
        if (fold(text), fold(words)) in assigned:
            return text, words
    for text, words in splits:
        if fold(words) in names:
            return text, words
    return line, None


def _section(body: str) -> list[tuple[str, bool]]:
    """The items of the first level two section "Action items" as ``(text, done)``.

    A line that continues an item (not blank, not another item or a heading) belongs to
    it: the connector writes the text of an action as the provider gave it.
    """
    entries: list[list] = []
    inside = continuing = False
    for line in body.splitlines():
        if heading := _HEADING.match(line):
            if len(heading.group(1)) > 2:
                continuing = False
                continue
            title = heading.group(2).casefold()
            # What follows the transcript heading was said, not written by the provider.
            if inside or title == _TRANSCRIPT:
                break
            inside, continuing = title == _ACTIONS, False
            continue
        if not inside:
            continue
        if match := _LINE.match(line):
            entries.append([match.group(2), match.group(1) != " "])
            continuing = True
        elif continuing and line.strip():
            entries[-1][0] += " " + line.strip()
        else:
            continuing = False
    return [(text, done) for text, done in entries[:MAX_ACTIONS]]


def written_actions(
    body: str,
    names: Collection[str] = (),
    assigned: Collection[tuple[str, str]] = (),
) -> list[Written]:
    """The checklist under the first heading "Action items", in order.

    Only that section counts: a line of the transcript that looks like a heading must
    not add items.

    The last words in brackets name the owner only when they are one of ``names`` (people
    as :func:`fold` writes them: the members of the workspace, those at the meeting) or when
    the provider gave exactly them as the assignee of exactly that text (``assigned``, pairs
    of folded text and owner); otherwise they are part of the text.

    Each one is identified by a hash of its folded text and how many identical ones came
    before it, which does not change when other lines are added or reordered, nor when
    only its owner changes. Brackets that name nobody are part of the text: two items that
    differ only in them are two.
    """
    found: list[Written] = []
    seen: dict[str, int] = {}
    for line, done in _section(body):
        text, owner = _owner(line, names, assigned)
        key = fold(text)
        count = seen[key] = seen.get(key, 0) + 1
        found.append(
            Written(
                id=sha256(f"{count}:{key}".encode()).hexdigest()[:32],
                text=text,
                owner=owner,
                done=done,
            )
        )
    return found
