"""The lists of pages a page of Confluence works out as it is opened, kept here as a database
inside that page: a page properties report, and the pages with a label.

There, each one who opens it has the pages they may read. Here its rows are the same for all who
read the page it is in: a page is one of them only when every one of these reads it too, and how
many were left out is said. It is as it was on the day of the backup, and is not made again when
a page of it changes: each row points to its page.
"""

import base64
import hashlib
import re
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from syna.atlassian_import.model import Content
from syna.atlassian_import.rows import MAX_TITLE
from syna.atlassian_import.text.properties import THIS, Report, page_properties, report_of

if TYPE_CHECKING:
    from syna.atlassian_import.confluence.plan import Links, Wiki

# A list longer than this is no list anybody reads: the rest is counted.
MAX_ROWS = 1000
MAX_COLUMNS = 60
MAX_COLUMN_NAME = 100
MAX_VALUE = 10_000
_KINDS = {"page": "page", "blog": "blogpost"}
_WORDS = {
    "en": {
        "page-properties-report": "Page properties",
        "content-by-label": "Pages by label",
        "title": "Title",
        "page": "Page",
        "unsaid": "(not everybody here can open it)",
    },
    "it": {
        "page-properties-report": "Proprietà delle pagine",
        "content-by-label": "Pagine per etichetta",
        "title": "Titolo",
        "page": "Pagina",
        "unsaid": "(non tutti qui possono aprirlo)",
    },
}


@dataclass(slots=True)
class ReportRow:
    source_id: str
    id: uuid.UUID
    title: str
    values: dict[str, Any]


@dataclass(slots=True)
class ReportPlan:
    """A database, for who reads the page it is in and at its level."""

    source_id: str
    id: uuid.UUID
    title: str
    # As ``Database.properties`` has them.
    properties: list[dict[str, Any]]
    rows: list[ReportRow] = field(default_factory=list)
    # The pages that are not rows: not every reader of this one may read them, or too many.
    unread: int = 0
    cut: int = 0
    # The names in its values that some of its readers may not know: other words are there.
    unsaid: int = 0


class Labelled:
    """The pages of the wiki by label, from one pass over them."""

    def __init__(self, wiki: "Wiki") -> None:
        self._wiki = wiki
        self._by_label: dict[str, list[str]] = {}
        for space_id in wiki.spaces:
            for content in wiki.backup.contents(space_id):
                for label in content.labels:
                    self._by_label.setdefault(label.casefold(), []).append(content.id)

    def of(self, labels: Iterable[str]) -> Iterator[Content]:
        ids = dict.fromkeys(id for label in labels for id in self._by_label.get(label, ()))
        return (found for id in ids if (found := self._wiki.backup.content(id)) is not None)


def source_of(content: Content, kind: str, params: Mapping[str, str]) -> str:
    """The id of a report: of its page, and of what it asks for."""
    said = repr((kind, sorted(params.items())))
    return f"{content.id}:{hashlib.sha256(said.encode()).hexdigest()[:16]}"


def plan_report(
    wiki: "Wiki",
    content: Content,
    kind: str,
    params: Mapping[str, str],
    *,
    reads: Callable[[Content], bool],
    links_of: Callable[[Content], "Links"],
) -> ReportPlan | None:
    """``content``: the page it is in. ``reads``: whether all who read that one read another.
    ``links_of``: what a page of it points to. None when what it asks for cannot be told from
    the backup."""
    report = report_of(kind, params)
    if report is None:
        return None
    pages = _matching(wiki, content, report)
    if pages is None:
        return None
    if params.get("excludecurrent", "").lower() == "true":
        pages = (one for one in pages if one.id != content.id)
    words = _WORDS.get(wiki.context.language, _WORDS["en"])
    asked = ", ".join(dict.fromkeys(label for group in report.labels for label in group))
    title = f"{words[kind]}: {asked}" if asked else words[kind]
    source_id = source_of(content, kind, params)
    plan = ReportPlan(source_id, wiki.context.id_of("report", source_id), title[:MAX_TITLE], [])
    found: list[tuple[Content, dict[str, str]]] = []
    for one in pages:
        if not reads(one):
            plan.unread += 1
        elif kind == "content-by-label":
            found.append((one, {}))
        elif (text := wiki.backup.body(one.id)) is not None:
            links = links_of(one)
            rows = page_properties(text, links, name=report.name)
            names = [name for some in links.hidden.values() for name in some if name]
            for row in rows:
                row, unsaid = _without(row, names, words["unsaid"])
                plan.unsaid += unsaid
                found.append((one, row))
    _sort(found, report)
    plan.cut = max(0, len(found) - MAX_ROWS)
    columns = _columns(report, (row for _, row in found), {words["page"]})
    plan.properties = [
        {"id": "title", "name": report.first_column[:MAX_COLUMN_NAME] or words["title"]}
        | {"type": "title", "config": {}},
        {"id": _short("page"), "name": words["page"], "type": "mention", "config": {}},
        *({"id": id, "name": name, "type": "text", "config": {}} for id, name in columns.values()),
    ]
    _tell_apart(plan.properties)
    for number, (one, row) in enumerate(found[:MAX_ROWS]):
        row_id = f"{source_id}:{number}"
        plan.rows.append(
            ReportRow(
                row_id,
                wiki.context.id_of("report_row", row_id),
                one.title[:MAX_TITLE],
                {
                    _short("page"): [str(wiki.context.id_of("page", one.id))],
                    **{
                        columns[key][0]: value[:MAX_VALUE]
                        for name, value in row.items()
                        if value and (key := name.casefold()) in columns
                    },
                },
            )
        )
    return plan


# One letter as an address writes it, in the bytes of UTF-8.
_IN_AN_ADDRESS = re.compile(
    r"%[0-7][0-9a-f]|%[cd][0-9a-f]%[89ab][0-9a-f]"
    r"|%e[0-9a-f](?:%[89ab][0-9a-f]){2}|%f[0-7](?:%[89ab][0-9a-f]){3}",
    re.IGNORECASE,
)
# More marks than these on one letter are no word.
_MARKS = 8


def _folded(text: str) -> tuple[str, Sequence[int], Sequence[int]]:
    """A text as names are compared, and where what each character of it stands for begins and
    ends. "ß" is two letters there, and "é" one however it is written."""
    if text.isascii() and "%" not in text:
        return text.lower(), range(len(text)), range(1, len(text) + 1)
    letters: list[tuple[str, int, int]] = []
    at, marks = 0, 0
    while at < len(text):
        one, end = text[at], at + 1
        if one == "%" and (found := _IN_AN_ADDRESS.match(text, at)):
            one, end = unquote(found[0]), found.end()
        # A mark goes with its letter, and so do the parts of a Korean one.
        if (
            letters
            and marks < _MARKS
            and (unicodedata.category(one[0])[0] == "M" or "\u1160" <= one <= "\u11ff")
        ):
            letters[-1] = (letters[-1][0] + one, letters[-1][1], end)
            marks += 1
        else:
            letters.append((one, at, end))
            marks = 0
        at = end
    said: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for letter, start, end in letters:
        for _ in range(2):
            letter = unicodedata.normalize("NFKC", letter.casefold())
        # The two letters i of Turkish, which are the same one in capitals elsewhere.
        letter = letter.replace("\u0131", "i").replace("i\u0307", "i")
        said.append(letter)
        starts += [start] * len(letter)
        ends += [end] * len(letter)
    return "".join(said), starts, ends


def without_names(text: str, names: Iterable[str], words: str) -> tuple[str, int]:
    """A text with other words for these names, also as an address has them, and how many times
    one was there."""
    either = {r"(?:\s|\+)+".join(map(re.escape, _folded(name)[0].split())) for name in names}
    either.discard("")
    if not either:
        return text, 0
    longest = "|".join(sorted(either, key=len, reverse=True))
    folded, starts, ends = _folded(text)
    # One right after another, as two links side by side: no edge of a word between them.
    if re.fullmatch(rf"(?:\s*(?:{longest}))+\s*", folded):
        return words, 1
    said, at, count = [], 0, 0
    for found in re.finditer(rf"(?<!\w)(?:{longest})(?!\w)", folded):
        said += [text[at : starts[found.start()]], words]
        at = ends[found.end() - 1]
        count += 1
    return "".join([*said, text[at:]]), count


def _without(row: dict[str, str], names: list[str], words: str) -> tuple[dict[str, str], int]:
    count, out = 0, {}
    for key, value in row.items() if names else ():
        (key, some), (value, more) = (without_names(one, names, words) for one in (key, value))
        count += some + more
        out.setdefault(key, value)
    return (out, count) if names else (row, 0)


def _matching(wiki: "Wiki", here: Content, report: Report) -> Iterator[Content] | None:
    """The pages it lists, whoever may read them; None when one of the spaces or of the pages it
    names is not in the backup, and so which ones they are is not said."""
    spaces = set()
    for key in report.spaces:
        space = wiki.spaces.get(here.space_id) if key == THIS else wiki.space_of(key)
        if space is None:
            return None
        spaces.add(space.id)
    parents = {here.id if one == THIS else one for one in report.parents}
    ancestors = {here.id if one == THIS else one for one in report.ancestors}
    if any(wiki.backup.content(one) is None for one in parents | ancestors):
        return None
    wanted = [frozenset(group) for group in report.labels]
    without = frozenset(report.without)

    def matches(one: Content) -> bool:
        labels = {label.casefold() for label in one.labels}
        return (
            (not spaces or one.space_id in spaces)
            and all(labels & group for group in wanted)
            and not labels & without
            and (not report.types or _KINDS.get(one.kind) in report.types)
            and (not parents or one.parent_id in parents)
            and (not ancestors or _is_under(wiki, one, ancestors))
        )

    if wanted:
        candidates: Iterable[Content] = wiki.labelled().of(min(wanted, key=len))
    else:
        candidates = (one for id in spaces or wiki.spaces for one in wiki.backup.contents(id))
    return (one for one in candidates if matches(one))


def _is_under(wiki: "Wiki", one: Content, ancestors: set[str]) -> bool:
    at, seen = one.parent_id, {one.id}
    while at is not None and at not in seen:
        if at in ancestors:
            return True
        seen.add(at)
        parent = wiki.backup.content(at)
        at = parent.parent_id if parent is not None else None
    return False


def _sort(found: list[tuple[Content, dict[str, str]]], report: Report) -> None:
    never = datetime.min.replace(tzinfo=UTC)
    by = report.sort.casefold()

    def key(one: tuple[Content, dict[str, str]]) -> Any:
        content, row = one
        if by == "modified":
            return content.changed_at or content.at or never
        if by == "creation":
            return content.at or never
        if by and by != "title":
            return next((value for name, value in row.items() if name.casefold() == by), "")
        return content.title.casefold()

    found.sort(key=lambda one: (one[0].title.casefold(), one[0].id))
    found.sort(key=key, reverse=report.descending)


def _columns(
    report: Report, rows: Iterable[Mapping[str, str]], taken: Iterable[str]
) -> dict[str, tuple[str, str]]:
    """The id and the name of the column of each property, by its name in lower case: those the
    report names, or all those the pages have."""
    names = {name.casefold(): name for name in report.headings}
    if not names:
        for row in rows:
            for name in row:
                names.setdefault(name.casefold(), name)
    return {
        key: (_short("property", key), name[:MAX_COLUMN_NAME])
        for key, name in list(names.items())[:MAX_COLUMNS]
    }


def _tell_apart(properties: list[dict[str, Any]]) -> None:
    """Two columns of a database never have the same name: the later one gets a number."""
    taken: set[str] = set()
    for one in properties:
        name, number = one["name"], 1
        while one["name"].casefold() in taken:
            number += 1
            one["name"] = f"{name} {number}"
        taken.add(one["name"].casefold())


def _short(*parts: str) -> str:
    digest = hashlib.sha256("/".join(parts).encode()).digest()
    return base64.urlsafe_b64encode(digest[:6]).decode()
