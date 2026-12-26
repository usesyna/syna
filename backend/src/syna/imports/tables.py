"""The tables of an archive as databases: the type of each column, the rows and their links.

An export holds text only, so the type of a column is read from its cells, and a column
becomes something other than text only when every cell of it fits:

* a relation, when each entry links to a row page of one same table of the archive
  (Notion writes ``Title (link)``, several joined by commas);
* a checkbox (``Yes`` and ``No`` in every row), a date, a number, an address or an email;
* a select or a multi-select, when a few short values come back again and again.

Notion repeats the values of a row at the top of its page, ``Name: value`` a line: they
are taken out of the page, and tell apart two rows of the same title.
"""

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from syna.databases.properties import Property, PropertyType, parse_text

T = PropertyType
MAX_ROWS = 5000
MAX_COLUMNS = 100
_MAX_NAME = 100
_MAX_OPTIONS = 60
_MAX_OPTION = 60
# Names of columns that hold a choice even when a small table repeats no value.
_CHOICES = frozenset(
    {"status", "stato", "stage", "fase", "priority", "priorità", "type", "tipo", "category"}
    | {"categoria", "tags", "tag", "etichette"}
)
_NUMBER = re.compile(r"[-+]?(?:0|[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)(?:\.\d+)?|[-+]?\.\d+")
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_EMAIL = re.compile(r"[^\s@,]+@[^\s@,]+\.[^\s@,]+")
# A time written with its zone.
_ZONED = re.compile(r"\d(?:Z|[+-]\d{2}:?\d{2})$")
_INSTANT = "%Y-%m-%dT%H:%M:%SZ"
# Where an entry of a relation points, in brackets after its title, and the id in it.
_LINKED = re.compile(r"\(([^()\s]*)\)")
_LINKED_ID = re.compile(r".*([0-9a-f]{32})")


@dataclass
class Column:
    name: str
    type: PropertyType
    options: list[str] = field(default_factory=list)
    # The key of the table a relation points at.
    target: str | None = None


@dataclass
class Row:
    key: str
    title: str
    cells: list[str]


@dataclass
class Table:
    # The name of the first column, which holds the titles of the rows; then the others.
    title: str
    columns: list[Column]
    rows: list[Row]


def read_table(text: str) -> tuple[list[str], list[list[str]], list[str]]:
    """The header, the rows and what was left out. Raises ``csv.Error``."""
    records = [
        record
        for record in csv.reader(io.StringIO(text.removeprefix("\ufeff").replace("\x00", "")))
        if any(cell.strip() for cell in record)
    ]
    if not records:
        return [], [], []
    problems = []
    width = max(len(record) for record in records[: MAX_ROWS + 1])
    if width > MAX_COLUMNS:
        problems.append(f"Only the first {MAX_COLUMNS} of {width} columns are imported")
        width = MAX_COLUMNS
    if len(records) - 1 > MAX_ROWS:
        problems.append(f"Only the first {MAX_ROWS} of {len(records) - 1} rows are imported")
    header: list[str] = []
    used: set[str] = set()
    for index in range(width):
        raw = records[0][index] if index < len(records[0]) else ""
        name = " ".join(raw.split())[: _MAX_NAME - 5] or f"Column {index + 1}"
        unique, number = name, 2
        while unique.casefold() in used:
            unique, number = f"{name} {number}", number + 1
        used.add(unique.casefold())
        header.append(unique)
    body = [
        [*record[:width], *[""] * (width - len(record))] for record in records[1 : MAX_ROWS + 1]
    ]
    return header, body, problems


def linked_ids(cell: str) -> list[tuple[str, str]] | None:
    """The ``(title, id)`` of each entry of a relation; None when the cell is not one."""
    found, end = [], 0
    for match in _LINKED.finditer(cell):
        if (target := _LINKED_ID.match(match[1])) is None:
            continue
        title = cell[end : match.start()].strip().lstrip(", \n")
        if "\n" in title:
            return None
        found.append((title, target[1]))
        end = match.end()
    return found if found and not cell[end:].strip(", ") else None


def _reads(kind: PropertyType, cells: list[str]) -> bool:
    prop = Property("cell", "Cell", kind)
    return all(parse_text(prop, cell)[1] for cell in cells)


def _choices(name: str, cells: list[str]) -> tuple[PropertyType, list[str]] | None:
    if any("\n" in cell for cell in cells):
        return None
    parts = [[part.strip() for part in cell.split(",") if part.strip()] for cell in cells]
    several = any(len(entry) > 1 for entry in parts)
    names: dict[str, str] = {}
    total = 0
    for entry in parts:
        for part in entry:
            if len(part) > _MAX_OPTION:
                return None
            names.setdefault(part.casefold(), part)
            total += 1
    # Few values that come back: twice each on average, unless the name says it is a choice.
    known = name.casefold() in _CHOICES
    if len(names) > _MAX_OPTIONS or not (known or total >= 2 * len(names) > 0):
        return None
    return (T.MULTI_SELECT if several else T.SELECT), list(names.values())


def column_of(
    name: str, cells: list[str], table_of: Callable[[str], str | None]
) -> tuple[Column, list[str]]:
    """The property a column becomes, and its cells as that property reads them.

    ``table_of`` gives the key of the table holding the row with this id, if any."""
    filled = [cell for cell in cells if cell.strip()]
    if not filled:
        return Column(name, T.TEXT), cells
    links = [linked_ids(cell) for cell in filled]
    if all(link is not None for link in links):
        targets = {table_of(row_id) for link in links for _, row_id in link or []}
        if len(targets) == 1 and (target := targets.pop()) is not None:
            return Column(name, T.RELATION, target=target), cells
        # Pages, or rows of several tables: their names are kept.
        cells = [", ".join(title for title, _ in linked_ids(cell) or []) for cell in cells]
        return Column(name, T.TEXT), cells
    values = {cell.strip() for cell in filled}
    if len(filled) == len(cells) and values <= {"Yes", "No"}:
        return Column(name, T.CHECKBOX), cells
    if all(_NUMBER.fullmatch(value) for value in values) and _reads(T.NUMBER, filled):
        return Column(name, T.NUMBER), cells
    if not any(value.isdigit() for value in values) and _reads(T.DATE, filled):
        return Column(name, T.DATE), cells
    if all(_URL.fullmatch(value) for value in values) and _reads(T.URL, filled):
        return Column(name, T.URL), cells
    if all(_EMAIL.fullmatch(value) for value in values) and _reads(T.EMAIL, filled):
        return Column(name, T.EMAIL), cells
    choice = _choices(name, filled)
    if choice is not None:
        return Column(name, choice[0], choice[1]), cells
    return Column(name, T.TEXT), cells


def split_values(text: str, names: set[str]) -> tuple[dict[str, str], str]:
    """The values Notion writes at the top of the page of a row, and the page without them."""
    body = text.lstrip("\r\n")
    head, _, rest = body.replace("\r\n", "\n").partition("\n\n")
    values: dict[str, str] = {}
    for line in head.split("\n"):
        name, colon, value = line.partition(":")
        if colon and name.strip().casefold() in names:
            values[name.strip().casefold()] = value.strip()
        elif not values:
            return {}, text
    return (values, rest) if values else ({}, text)


def match_pages(
    header: list[str], body: list[list[str]], pages: list[tuple[str, str, dict[str, str]]]
) -> tuple[list[str | None], list[int]]:
    """The page of each row, by title and then by the values both repeat; and the pages left.

    ``pages`` are ``(key, title, values at the top of the page)``."""
    by_title: dict[str, list[int]] = {}
    for index, (_, title, _) in enumerate(pages):
        by_title.setdefault(" ".join(title.split()).casefold(), []).append(index)
    folded = [name.casefold() for name in header]
    found: list[str | None] = []
    for record in body:
        candidates = by_title.get(" ".join(record[0].split()).casefold(), [])
        if not candidates:
            found.append(None)
            continue
        cells = dict(zip(folded, (cell.strip() for cell in record), strict=True))
        best = max(
            candidates,
            key=lambda index: (
                sum(1 for name, value in pages[index][2].items() if cells.get(name) == value),
                -index,
            ),
        )
        candidates.remove(best)
        found.append(pages[best][0])
    return found, sorted(index for left in by_title.values() for index in left)


def cell_value(prop: Property, cell: str, row_id: Callable[[str], Any], zone: ZoneInfo) -> Any:
    """The value of a cell for its property; None when it cannot be read.

    A time without a zone is the clock of the workspace (``zone``)."""
    if prop.type is T.RELATION:
        ids = [row_id(found) for _, found in linked_ids(cell) or []]
        return list(dict.fromkeys(str(found) for found in ids if found is not None))
    value, ok = parse_text(prop, cell)
    if not ok:
        return None
    if prop.type is T.DATE and value and not _ZONED.search(cell.strip()):
        return {side: _local(moment, zone) for side, moment in value.items()}
    return value


def _local(moment: str | None, zone: ZoneInfo) -> str | None:
    if moment is None or "T" not in moment:
        return moment
    clock = datetime.strptime(moment, _INSTANT).replace(tzinfo=zone)
    return clock.astimezone(UTC).strftime(_INSTANT)
