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
_TRAILING_NAME = re.compile(r"^(.*\S)\s+\(([^()]+)\)$")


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
        text, owner = line, None
        named = _TRAILING_NAME.match(line)
        if named and (
            fold(named.group(2)) in names
            or (fold(named.group(1)), fold(named.group(2))) in assigned
        ):
            text, owner = named.group(1), named.group(2).strip()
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
