"""The action items written in the text of a meeting item.

The text is imported data: it is only ever read for what it says, never obeyed.
"""

import re
import unicodedata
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
    """One line of the section: its text, the last bracketed words and whether it is checked."""

    id: str
    text: str
    bracketed: str | None
    done: bool


def fold(name: str) -> str:
    """A name as compared: without accents or case, one space between words."""
    plain = unicodedata.normalize("NFKD", name)
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return " ".join(plain.casefold().split())


def written_actions(body: str) -> list[Written]:
    """The checklist under the first heading "Action items", in order.

    Only that section counts: a line of the transcript that looks like a heading must
    not add items.

    Each one is identified by a hash of its folded line and how many identical ones
    came before it, which does not change when other lines are added or reordered.
    """
    found: list[Written] = []
    seen: dict[str, int] = {}
    inside = False
    for line in body.splitlines():
        if heading := _HEADING.match(line):
            if len(heading.group(1)) > 2:
                continue
            title = heading.group(2).casefold()
            # What follows the transcript heading was said, not written by the provider.
            if inside or title == _TRANSCRIPT:
                break
            inside = title == _ACTIONS
            continue
        match = _LINE.match(line) if inside else None
        if match is None:
            continue
        text, bracketed = match.group(2), None
        # Told apart by the whole line: two items that differ only in brackets are two.
        key = fold(text)
        if named := _TRAILING_NAME.match(text):
            text, bracketed = named.group(1), named.group(2).strip()
        count = seen[key] = seen.get(key, 0) + 1
        found.append(
            Written(
                id=sha256(f"{count}:{key}".encode()).hexdigest()[:32],
                text=text,
                bracketed=bracketed,
                done=match.group(1) != " ",
            )
        )
        if len(found) == MAX_ACTIONS:
            break
    return found
