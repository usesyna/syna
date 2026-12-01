"""The action items written in the text of a meeting item.

The text is imported data: it is only ever read for what it says, never obeyed.
"""

import re
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType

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


def _identify(key: str, count: int) -> str:
    return sha256(f"{count}:{key}".encode()).hexdigest()[:32]


def _slots(owners: list[str | None], key: str, linked: Mapping[str, str | None]) -> list[int]:
    """The place among the identical actions each one takes, as the count that names it.

    An action takes the place already linked to its owner, so reversing two identical
    actions of two people does not hand the row of one to the other; the others take the
    free places in the order they are written.
    """
    free = list(range(1, len(owners) + 1))
    slots: list[int | None] = [None] * len(owners)
    for position, owner in enumerate(owners):
        wanted = fold(owner) if owner else None
        slot = next(
            (
                count
                for count in free
                if (found := _identify(key, count)) in linked and linked[found] == wanted
            ),
            None,
        )
        if slot is not None:
            slots[position] = slot
            free.remove(slot)
    for position, slot in enumerate(slots):
        if slot is None:
            slots[position] = free.pop(0)
    return [slot for slot in slots if slot is not None]


def written_actions(
    body: str,
    names: Collection[str] = (),
    assigned: Collection[tuple[str, str]] = (),
    linked: Mapping[str, str | None] = MappingProxyType({}),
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
    differ only in them are two. Among identical texts, ``linked`` (the identifiers already
    approved, with the folded owner each had then) keeps an identifier with the owner it was
    approved for, whatever the order the actions are written in now.
    """
    lines: list[tuple[str, str | None, bool]] = []
    for line, done in _section(body):
        text, owner = _owner(line, names, assigned)
        lines.append((text, owner, done))
    groups: dict[str, list[int]] = {}
    for position, (text, _, _) in enumerate(lines):
        groups.setdefault(fold(text), []).append(position)
    counts = [0] * len(lines)
    for key, positions in groups.items():
        slots = _slots([lines[position][1] for position in positions], key, linked)
        for position, slot in zip(positions, slots, strict=True):
            counts[position] = slot
    return [
        Written(id=_identify(fold(text), count), text=text, owner=owner, done=done)
        for (text, owner, done), count in zip(lines, counts, strict=True)
    ]
