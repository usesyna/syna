"""Cells as one reader sees them: references, rollups and formulas.

A :class:`Computer` loads rows, people and files for one :class:`Reader` and
caches them for one request. References only ever resolve to what the reader
can read:

* a relation cell lists the readable related rows and nothing else (no count
  of the hidden ones), and a page cell the readable standalone pages;
* a rollup aggregates over the readable related rows only, and nothing in its
  result tells a related row that is hidden from one that does not exist;
* a formula sees the same values, so it cannot reveal more than the cells.

Formulas and rollups can depend on each other across relations. Every
evaluation carries the chain of ``(row, property)`` it comes from: meeting one
again is a circular reference, and chains are limited to :data:`MAX_CHAIN`.
Both end as the error value of the cell, never as a failed request.

Rollups over rollups can multiply: twenty rows related to each other, listing
the list of the level below, grow twenty times at every level. A rollup reads
at most :data:`MAX_ROLLUP_VALUES` values, and a :class:`Computer` (one request,
one export, one indexing job) spends at most :data:`EVALUATION_BUDGET` units of
work on rollups and formulas, counted before the values are gathered. Few
values can still be much text: twenty related rows of 10,000 characters, listed
through three rollups, are 160,000 values but 1.6 GB. So what rollups and
formulas produce is also measured, as it is produced (characters of text, one
per other value or list item), against :data:`MAX_OUTPUT`: nothing formats,
sorts or serialises a value before it was charged. Past any limit a cell is the
error ``too_large``, and so is every cell reading it.
"""

import itertools
import math
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Select, func, literal, select, true, tuple_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.databases import formula, pull_requests
from syna.databases.access import Reader, readable_subpage
from syna.databases.formula import Failed, FormulaError
from syna.databases.invited import INVITED, invited_among
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import (
    COMPUTED,
    MAX_LIST,
    MAX_RELATIONS,
    Property,
    PropertyType,
    Schema,
    default_schema,
    fits,
    format_date,
    mentioned_users,
    render,
)
from syna.pages.models import Page, PageKind
from syna.storage.models import Attachment
from syna.workspaces import people

T = PropertyType
MAX_CHAIN = 12
# Values one rollup reads, once lists are flattened: 500 related rows with 100 items each.
MAX_ROLLUP_VALUES = 50_000
# Work for one Computer: one unit per related row read and per value gathered or passed on.
EVALUATION_BUDGET = 1_000_000
# What the rollups and formulas of one Computer produce, measured by :func:`output_size`.
MAX_OUTPUT = 10_000_000
TOO_LARGE = formula.TOO_LARGE
# Pages read at once by id.
PAGE_BATCH = 10_000
# A row that exists but that the reader cannot read.
HIDDEN = object()


@dataclass(slots=True)
class RowData:
    id: uuid.UUID
    database_id: uuid.UUID
    project_id: uuid.UUID
    title: str
    icon: str | None
    level_rank: int
    values: dict[str, Any]
    version: int
    position: float | None
    number: int | None
    created_at: datetime
    created_by_id: uuid.UUID | None
    updated_at: datetime
    updated_by_id: uuid.UUID | None
    trashed_at: datetime | None
    public_form_submission: bool = False
    # The agent that created the row, or made its last change, for the person above.
    created_by_agent: dict[str, Any] | None = None
    updated_by_agent: dict[str, Any] | None = None
    # The cover of the row's page (``syna.pages.schemas.cover_of``).
    cover_attachment_id: uuid.UUID | None = None
    cover_token: str | None = None
    cover_offset: int = 50


def rows_select(property_id: str | None = None) -> Select:
    """Rows (pages of kind ``row``) with their values; filter on ``Page.parent_id``."""
    values = (
        func.coalesce(DatabaseRow.values, literal({}, JSONB))
        if property_id is None
        else func.jsonb_build_object(property_id, DatabaseRow.values[property_id])
    )
    return (
        select(
            Page.id,
            Page.parent_id.label("database_id"),
            Page.project_id,
            Page.title,
            Page.icon,
            Page.level_rank,
            values.label("values"),
            func.coalesce(DatabaseRow.version, 0).label("version"),
            DatabaseRow.position,
            DatabaseRow.number,
            Page.created_at,
            Page.created_by_id,
            Page.updated_at,
            Page.updated_by_id,
            Page.trashed_at,
            func.coalesce(DatabaseRow.public_form_submission, False).label(
                "public_form_submission"
            ),
            Page.cover_attachment_id,
            Page.cover_token,
            Page.cover_offset,
            Page.created_by_agent,
            Page.updated_by_agent,
        )
        .select_from(Page)
        .outerjoin(DatabaseRow, DatabaseRow.id == Page.id)
        .where(Page.kind == PageKind.ROW)
    )


def row_from(record: Any) -> RowData:
    return RowData(
        id=record.id,
        database_id=record.database_id,
        project_id=record.project_id,
        title=record.title,
        icon=record.icon,
        level_rank=record.level_rank,
        values=dict(record.values or {}),
        version=record.version,
        position=record.position,
        number=record.number,
        created_at=record.created_at,
        created_by_id=record.created_by_id,
        updated_at=record.updated_at,
        updated_by_id=record.updated_by_id,
        trashed_at=record.trashed_at,
        public_form_submission=record.public_form_submission,
        cover_attachment_id=record.cover_attachment_id,
        cover_token=record.cover_token,
        cover_offset=record.cover_offset,
        created_by_agent=record.created_by_agent,
        updated_by_agent=record.updated_by_agent,
    )


def iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uuids(values: Any) -> list[uuid.UUID]:
    if not isinstance(values, list):
        return []
    found = []
    for value in values:
        try:
            found.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return found


def _reference_filter_cost(prop: Property) -> int:
    """Charge each scan at the input limit, independently of any hidden links."""
    return MAX_RELATIONS if prop.type is T.RELATION else MAX_LIST


def fitting_value(row: RowData, prop: Property) -> Any:
    """The stored value of a cell, or None when it does not fit the type of the property."""
    value = row.values.get(prop.id)
    return value if fits(prop, value) else None


def _date_value(value: Any, key: str = "start") -> date | None:
    if not value:
        return None
    start = value.get(key)
    if not start:
        return None
    if len(start) == 10:
        return date.fromisoformat(start)
    return datetime.fromisoformat(start.replace("Z", "+00:00"))


def _flat(values: Sequence[Any]) -> list[Any]:
    flat: list[Any] = []
    for value in values:
        flat.extend(value if isinstance(value, list) else [value])
    return flat


def _present(value: Any) -> bool:
    return value is not None and value != "" and value != []


def _hashable(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_hashable(item) for item in value)
    return (bool, value) if isinstance(value, bool) else value


_EMPTY_FUNCTIONS = {"count_empty", "count_not_empty", "percent_empty", "percent_not_empty"}
_CHECKBOX_FUNCTIONS = {"count_checked", "count_unchecked", "percent_checked", "percent_unchecked"}


def _count_or_percent(function: str, count: int, total: int) -> float | None:
    if function.startswith("percent_"):
        return round(100 * count / total, 2) if total else None
    return float(count)


def _aggregate(function: str, values: list[Any]) -> formula.Value:
    """Aggregate values already checked for compatibility with the function."""
    if function == "count":
        return float(len(values))
    if function in _EMPTY_FUNCTIONS:
        count = sum(_present(value) for value in values)
        if function in ("count_empty", "percent_empty"):
            count = len(values) - count
        return _count_or_percent(function, count, len(values))
    if function in _CHECKBOX_FUNCTIONS:
        count = values.count(function in ("count_checked", "percent_checked"))
        return _count_or_percent(function, count, len(values))
    flat = [value for value in _flat(values) if _present(value)]
    if function == "count_values":
        return float(len(flat))
    if function in ("count_unique", "show_unique"):
        unique = {_hashable(value): value for value in flat}
        return float(len(unique)) if function == "count_unique" else list(unique.values())
    if function == "show_original":
        return flat
    if function in ("earliest", "latest", "date_range") or (
        function in ("min", "max") and flat and all(isinstance(v, date) for v in flat)
    ):
        if not all(isinstance(value, date) for value in flat):
            raise FormulaError("Earliest and latest need dates")
        if not flat:
            return None
        key = formula.as_datetime
        if function == "date_range":
            start, end = min(flat, key=key), max(flat, key=key)
            return f"{formula.format_value(start)} -> {formula.format_value(end)}"
        return (min if function in ("earliest", "min") else max)(flat, key=key)
    if not all(isinstance(value, int | float) and not isinstance(value, bool) for value in flat):
        raise FormulaError("This rollup needs numbers")
    numbers = [float(value) for value in flat]
    if function == "sum":
        return sum(numbers)
    if not numbers:
        return None
    if function == "average":
        return sum(numbers) / len(numbers)
    if function == "median":
        numbers.sort()
        middle = len(numbers) // 2
        if len(numbers) % 2:
            return numbers[middle]
        a, b = numbers[middle - 1 : middle + 1]
        total = a + b
        return total / 2 if math.isfinite(total) else a / 2 + b / 2
    if function == "range":
        return max(numbers) - min(numbers)
    return min(numbers) if function == "min" else max(numbers)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_date(value: Any) -> bool:
    return isinstance(value, date)


def rollup(function: str, values: list[Any]) -> tuple[formula.Value, int]:
    """A rollup over the values of the readable related rows, with how many related values
    were left out because their type does not suit the function (empty ones are not)."""
    if function in _EMPTY_FUNCTIONS or function in (
        "count",
        "count_values",
        "count_unique",
        "show_original",
        "show_unique",
    ):
        return _aggregate(function, values), 0
    if function in _CHECKBOX_FUNCTIONS:
        usable = [value for value in values if isinstance(value, bool)]
        return _aggregate(function, usable), sum(
            1 for value in values if _present(value) and not isinstance(value, bool)
        )
    present = [item for value in values for item in _flat([value]) if _present(item)]
    # min and max compare dates or numbers, as the first value that is either says.
    first = next((item for item in present if _is_date(item) or _is_number(item)), None)
    dates = function in ("earliest", "latest", "date_range") or (
        function in ("min", "max") and first is not None and _is_date(first)
    )
    accepts = _is_date if dates else _is_number
    usable = [
        value for value in values if all(accepts(item) for item in _flat([value]) if _present(item))
    ]
    result = _aggregate(function, usable)
    if isinstance(result, float) and not math.isfinite(result):
        raise FormulaError("The result is not a valid number")
    return result, len(values) - len(usable)


def aggregate(function: str, values: list[Any]) -> formula.Value:
    """The same aggregate as a rollup cell, without its ignored count."""
    return rollup(function, values)[0]


def output_size(value: Any) -> int:
    """What a value weighs once written out: its characters, or one per other value,
    and a list the weight of its items plus one per item."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return len(value) + sum(output_size(item) for item in value)
    return 1


def _too_large() -> FormulaError:
    return FormulaError("Too large to compute", code=TOO_LARGE)


@dataclass
class Used:
    """What a computation for one reader was made from, for a caller that passes on what an
    answer depends on (the assistant's provenance): every readable row it read the values
    of or counted, with its project and level as read, and every file it named (by name,
    type and size), with its workspace, project and level. Rows and files hidden from the
    reader are never in it, since nothing of them reaches the answer. The standalone pages
    page cells and filters named are among the rows, and also in ``pages``: what an answer
    says of them (a title, a match) holds only while they stay readable where they were."""

    rows: dict[uuid.UUID, tuple[uuid.UUID, int]] = field(default_factory=dict)
    pages: dict[uuid.UUID, tuple[uuid.UUID, int]] = field(default_factory=dict)
    # The pages, rows and databases mentions named, as ``pages``.
    mentions: dict[uuid.UUID, tuple[uuid.UUID, int]] = field(default_factory=dict)
    # Readable rollup targets whose schema was used, even when no rows matched.
    databases: dict[uuid.UUID, tuple[uuid.UUID, int]] = field(default_factory=dict)
    files: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None, int | None]] = field(
        default_factory=dict
    )
    # Whether to list the rows that were only counted: needed by who keeps what an answer
    # was made from, and as long as the database is large.
    counting: bool = True

    # The pull requests cells named, with their workspace, project and level.
    items: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, int]] = field(default_factory=dict)

    def take(self, computer: "Computer") -> None:
        """What the computer used: the rows whose cells or values it gave, those related and
        rolled up, those filtered on, the page owning the view it ran, and the files it named;
        not what it only preloaded."""
        for row in computer.consumed.values():
            self.rows[row.id] = (row.project_id, row.level_rank)
        self.rows.update(computer.consumed_subpages)
        self.rows.update(computer.consumed_pages)
        self.pages.update(computer.consumed_pages)
        self.rows.update(computer.consumed_mentions)
        self.mentions.update(computer.consumed_mentions)
        self.databases.update(
            (key, place) for key, place in computer.database_places.items() if place
        )
        self.files.update(computer.consumed_files)
        self.items.update(computer.consumed_items)

    async def count(self, session: AsyncSession, matching: Select) -> None:
        """The rows a total, a group count or a calculation counts."""
        if not self.counting:
            return
        counted = matching.subquery()
        for row in await session.execute(
            select(counted.c.id, counted.c.project_id, counted.c.level_rank)
        ):
            self.rows[row.id] = (row.project_id, row.level_rank)


@dataclass(slots=True, eq=False)
class _RowGroup:
    """The related rows one relation cell gives a formula, with the rows they were read from."""

    relation: Property
    rows: list[tuple[formula.Row, RowData]]


class Computer:
    """Rows, names and computed values for one reader, cached for one request."""

    def __init__(
        self, session: AsyncSession, reader: Reader, *, now: datetime | None = None
    ) -> None:
        self.session = session
        self.reader = reader
        self.now = now or datetime.now(UTC)
        self.rows: dict[uuid.UUID, Any] = {}
        self.database_places: dict[uuid.UUID, tuple[uuid.UUID, int] | None] = {}
        self.schemas: dict[uuid.UUID, Schema] = {}
        self.users: dict[uuid.UUID, str] = {}
        # Those of ``users`` who have not joined yet, named without their address.
        self.invited: set[uuid.UUID] = set()
        self.files: dict[uuid.UUID, dict[str, Any] | None] = {}
        self.subpages: dict[uuid.UUID, list[Any]] = {}
        # Standalone pages named by page cells: readable ones, None for the others.
        self.pages: dict[uuid.UUID, Any] = {}
        # What mentions name: readable pages, rows and databases, None for the others.
        self.named: dict[uuid.UUID, Any] = {}
        self.consumed_mentions: dict[uuid.UUID, tuple[uuid.UUID, int]] = {}
        # Where each readable file is: workspace, project and level.
        self.file_places: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None, int | None]] = {}
        # What a result was made from, apart from what was only preloaded for it: the rows
        # whose cells or values were given, related or rolled up, and the files named.
        self.consumed: dict[uuid.UUID, RowData] = {}
        self.consumed_subpages: dict[uuid.UUID, tuple[uuid.UUID, int]] = {}
        # Other pages a result was made from: pages named by page cells, and the page whose
        # block owns the view queried.
        self.consumed_pages: dict[uuid.UUID, tuple[uuid.UUID, int]] = {}
        self.consumed_files: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID | None, int | None]] = {}
        self.pull_requests: dict[uuid.UUID, list[Any]] = {}
        self.consumed_items: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, int]] = {}
        self.results: dict[tuple[uuid.UUID, str], tuple[bool, Any]] = {}
        # An error met through a value still being computed (a circular or too deep reference)
        # holds only while that value is: by its position in the chain, the results to forget
        # once it is computed, and the position each of those results waits on.
        self.pending: dict[int, list[tuple[uuid.UUID, str]]] = {}
        self.waiting: dict[tuple[uuid.UUID, str], int] = {}
        # The lowest position in the chain the computation under way met again.
        self.reached = MAX_CHAIN
        # How many related values each rollup cell left out for being of the wrong type.
        self.ignored: dict[tuple[uuid.UUID, str], int] = {}
        self.parsed: dict[str, formula.Node | FormulaError] = {}
        self.budget = EVALUATION_BUDGET
        self.output = 0

    # --- Loading ----------------------------------------------------------

    def remember(self, rows: Iterable[RowData]) -> None:
        for row in rows:
            self.rows[row.id] = row

    def use_schema(self, database_id: uuid.UUID, schema: Schema) -> None:
        self.schemas[database_id] = schema

    async def schema(self, database_id: uuid.UUID) -> Schema:
        """Read a target schema and its access columns under the same visibility predicate."""
        if database_id not in self.database_places:
            target = (
                await self.session.execute(
                    select(Page.project_id, Page.level_rank, Database.properties)
                    .outerjoin(Database, Database.id == Page.id)
                    .where(
                        Page.id == database_id,
                        Page.kind == PageKind.DATABASE,
                        readable_subpage(self.reader),
                    )
                )
            ).one_or_none()
            if target is None:
                self.database_places[database_id] = None
                self.schemas[database_id] = Schema([])
            else:
                self.database_places[database_id] = (target.project_id, target.level_rank)
                if database_id not in self.schemas:
                    self.schemas[database_id] = Schema(
                        target.properties if target.properties is not None else default_schema()
                    )
        return self.schemas[database_id]

    async def load_rows(self, ids: Iterable[uuid.UUID]) -> None:
        missing = list({row_id for row_id in ids if row_id not in self.rows})
        if not missing:
            return
        readable = self.reader.page_visible(
            Page.id, Page.project_id, Page.level_rank, Page.audience_id
        ).label("readable")
        for batch in itertools.batched(missing, PAGE_BATCH):
            records = await self.session.execute(
                rows_select()
                .add_columns(readable)
                .where(Page.id.in_(batch), Page.trashed_at.is_(None))
            )
            for record in records:
                self.rows[record.id] = row_from(record) if record.readable else HIDDEN
        for row_id in missing:
            self.rows.setdefault(row_id, None)

    async def load_users(self, ids: Iterable[uuid.UUID]) -> None:
        if self.reader.published_pages is not None:
            return
        missing = list({user_id for user_id in ids if user_id not in self.users})
        if missing:
            rows = await self.session.execute(
                select(User.id, User.name).where(User.id.in_(missing))
            )
            self.users.update({row.id: row.name for row in rows})
            waiting = await invited_among(
                self.session, [user_id for user_id in missing if user_id not in self.users]
            )
            self.invited |= waiting
            self.users.update(dict.fromkeys(waiting, INVITED))
            if self.reader.principal is not None:
                for user_id in await people.unknown(self.session, self.reader.principal, missing):
                    del self.users[user_id]

    async def load_files(self, ids: Iterable[uuid.UUID]) -> None:
        missing = list({file_id for file_id in ids if file_id not in self.files})
        if not missing:
            return
        for batch in itertools.batched(missing, PAGE_BATCH):
            rows = await self.session.execute(
                select(
                    Attachment.id,
                    Attachment.file_name,
                    Attachment.content_type,
                    Attachment.size_bytes,
                    Attachment.workspace_id,
                    Attachment.project_id,
                    Attachment.level_rank,
                ).where(
                    Attachment.id.in_(batch),
                    Attachment.trashed_at.is_(None),
                    self.reader.file_visible(
                        Attachment.id,
                        Attachment.project_id,
                        Attachment.level_rank,
                        Attachment.audience_id,
                    ),
                )
            )
            for row in rows:
                self.files[row.id] = {
                    "id": str(row.id),
                    "file_name": row.file_name,
                    "content_type": row.content_type,
                    "size_bytes": row.size_bytes,
                }
                self.file_places[row.id] = (row.workspace_id, row.project_id, row.level_rank)
        for file_id in missing:
            self.files.setdefault(file_id, None)

    async def load_subpages(self, rows: Iterable[RowData], *, budgeted: bool = False) -> None:
        missing = {(row.project_id, row.id) for row in rows if row.id not in self.subpages}
        if not missing:
            return
        statement = (
            select(
                Page.id,
                Page.parent_id,
                Page.project_id,
                Page.level_rank,
                Page.title,
                Page.icon,
                Page.kind,
            )
            .where(
                tuple_(Page.project_id, Page.parent_id).in_(missing),
                readable_subpage(self.reader),
            )
            .order_by(Page.position, Page.id)
        )
        if budgeted:
            self._spend(0)
            statement = statement.limit(self.budget + 1)
        children = (await self.session.execute(statement)).all()
        if budgeted:
            self._spend(len(children))
        for _, row_id in missing:
            self.subpages[row_id] = []
        for child in children:
            self.subpages[child.parent_id].append(child)

    async def load_pull_requests(self, rows: Iterable[RowData]) -> None:
        missing = {row.id for row in rows if row.id not in self.pull_requests}
        if missing:
            self.pull_requests.update(await pull_requests.load(self.session, self.reader, missing))

    async def readable_pull_requests(self, row: RowData) -> list[Any]:
        await self.load_pull_requests([row])
        items = self.pull_requests[row.id]
        self.consumed_items.update(
            (item.id, (item.workspace_id, item.project_id, item.level_rank)) for item in items
        )
        return items

    async def load_pages(self, ids: Iterable[uuid.UUID]) -> None:
        missing = list({page_id for page_id in ids if page_id not in self.pages})
        if not missing:
            return
        # In batches: a statement takes at most 65,535 parameters.
        for batch in itertools.batched(missing, PAGE_BATCH):
            found = await self.session.execute(
                select(Page.id, Page.title, Page.icon, Page.project_id, Page.level_rank).where(
                    Page.id.in_(batch),
                    Page.kind == PageKind.DOC,
                    Page.trashed_at.is_(None),
                    self.reader.page_visible(
                        Page.id, Page.project_id, Page.level_rank, Page.audience_id
                    ),
                )
            )
            for page in found:
                self.pages[page.id] = page
        for page_id in missing:
            self.pages.setdefault(page_id, None)

    async def pages_unchanged(self) -> bool:
        """Whether the pages a result named (:attr:`consumed_pages`, standalone, and those of
        mentions) are all still readable where they were read: a result made from one raised,
        made private, trashed or moved meanwhile is to be made again."""
        for places, kind in (
            (self.consumed_pages, Page.kind == PageKind.DOC),
            (self.consumed_mentions, true()),
        ):
            for batch in itertools.batched(places.items(), PAGE_BATCH):
                if not await self._unchanged(batch, kind):
                    return False
        return True

    async def _unchanged(self, batch: Sequence[Any], kind: Any) -> bool:
        found = await self.session.execute(
            select(Page.id, Page.project_id).where(
                Page.id.in_([page_id for page_id, _ in batch]),
                kind,
                Page.trashed_at.is_(None),
                self.reader.page_visible(
                    Page.id, Page.project_id, Page.level_rank, Page.audience_id
                ),
            )
        )
        expected = {(page_id, project_id) for page_id, (project_id, _) in batch}
        return {tuple(page) for page in found} == expected

    async def linked_pages(self, value: Any, project_id: uuid.UUID) -> list[Any]:
        """The readable standalone pages a page cell of a row of ``project_id`` names: a page
        of another project (moved since, or the row) is left out silently like a hidden one."""
        ids = _uuids(value)
        await self.load_pages(ids)
        pages = [
            page
            for page in (self.pages.get(page_id) for page_id in ids)
            if page is not None and page.project_id == project_id
        ]
        self.consumed_pages.update((page.id, (page.project_id, page.level_rank)) for page in pages)
        return pages

    async def load_named(self, ids: Iterable[uuid.UUID]) -> None:
        """The pages, rows and databases mentions name: those the reader can read."""
        missing = list({page_id for page_id in ids if page_id not in self.named})
        for batch in itertools.batched(missing, PAGE_BATCH):
            found = await self.session.execute(
                select(
                    Page.id, Page.title, Page.icon, Page.kind, Page.project_id, Page.level_rank
                ).where(
                    Page.id.in_(batch),
                    Page.trashed_at.is_(None),
                    self.reader.page_visible(
                        Page.id, Page.project_id, Page.level_rank, Page.audience_id
                    ),
                )
            )
            self.named.update((page.id, page) for page in found)
        for page_id in missing:
            self.named.setdefault(page_id, None)

    async def mentions(self, value: Any) -> list[dict[str, Any]]:
        """What the mentions of a cell name, in order; what the reader cannot read is left
        out silently."""
        ids = _uuids(value)
        await self.load_named(ids)
        await self.load_users(mentioned_users(value))
        shown: list[dict[str, Any]] = []
        for item in value or []:
            if users := mentioned_users([item]):
                # A public site names nobody of the workspace.
                if self.reader.published_pages is not None:
                    continue
                if (name := self.users.get(users[0])) is not None:
                    shown.append({"id": item, "kind": "person", "title": name, "icon": None})
            elif pages := _uuids([item]):
                if (page := self.named.get(pages[0])) is not None:
                    self.consumed_mentions[page.id] = (page.project_id, page.level_rank)
                    shown.append(
                        {"id": item, "kind": page.kind, "title": page.title, "icon": page.icon}
                    )
            else:
                shown.append({"id": item, "kind": "date", "title": item, "icon": None})
        return shown

    async def readable_subpages(self, row: RowData, *, budgeted: bool = False) -> list[Any]:
        await self.load_subpages([row], budgeted=budgeted)
        children = self.subpages[row.id]
        if budgeted:
            self._spend(len(children))
        self.consumed_subpages.update(
            (child.id, (child.project_id, child.level_rank)) for child in children
        )
        return children

    async def prepare(
        self,
        rows: Sequence[RowData],
        schema: Schema,
        *,
        properties: Sequence[Property] | None = None,
    ) -> None:
        """Load in a few queries what the cells of these rows refer to."""
        users: set[uuid.UUID] = set()
        files: set[uuid.UUID] = set()
        related: set[uuid.UUID] = set()
        linked: set[uuid.UUID] = set()
        named: set[uuid.UUID] = set()
        props = schema.active if properties is None else properties
        for row in rows:
            if properties is None:
                users.update(user for user in (row.created_by_id, row.updated_by_id) if user)
            for prop in props:
                value = row.values.get(prop.id)
                if prop.type is T.PERSON:
                    users.update(_uuids(value))
                elif prop.type is T.FILES:
                    files.update(_uuids(value))
                elif prop.type is T.RELATION:
                    related.update(_uuids(value))
                elif prop.type is T.PAGE:
                    linked.update(_uuids(value))
                elif prop.type is T.MENTION:
                    users.update(mentioned_users(value))
                    named.update(_uuids(value))
        await self.load_users(users)
        await self.load_pages(linked)
        await self.load_named(named)
        await self.load_files(files)
        await self.load_rows(related)
        if any(prop.type is T.SUB_PAGES for prop in props):
            await self.load_subpages(rows)
        if any(prop.type is T.PULL_REQUESTS for prop in props):
            await self.load_pull_requests(rows)

    def consume(self, row: RowData) -> None:
        """Note a row a result is made from (see :class:`Used`)."""
        self.consumed[row.id] = row

    def consume_files(self, ids: Iterable[uuid.UUID]) -> None:
        """Note the readable files among ``ids`` a result names."""
        for file_id in ids:
            if self.files.get(file_id):
                self.consumed_files[file_id] = self.file_places[file_id]

    async def related(self, row: RowData, relation: Property) -> list[RowData]:
        """The readable rows a relation cell points to; hidden ones are left out silently."""
        return await self.related_rows(relation, _uuids(row.values.get(relation.id)))

    async def related_rows(self, relation: Property, ids: Sequence[uuid.UUID]) -> list[RowData]:
        await self.load_rows(ids)
        target = relation.config.get("database_id")
        rows = [
            found
            for found in (self.rows.get(row_id) for row_id in ids)
            if isinstance(found, RowData) and str(found.database_id) == str(target)
        ]
        for found in rows:
            self.consume(found)
        return rows

    def files_read(self) -> frozenset[uuid.UUID]:
        """The attachments whose names, types or sizes this computer handed out so far."""
        return frozenset(file_id for file_id, file in self.files.items() if file)

    async def readable_files(self, value: Any) -> list[dict[str, Any]]:
        ids = _uuids(value)
        await self.load_files(ids)
        self.consume_files(ids)
        return [file for file in (self.files.get(file_id) for file_id in ids) if file]

    async def names(self, value: Any) -> list[str]:
        ids = _uuids(value)
        await self.load_users(ids)
        return [self.users[user_id] for user_id in ids if user_id in self.users]

    async def name(self, user_id: uuid.UUID | None) -> str | None:
        if user_id is None:
            return None
        await self.load_users([user_id])
        return self.users.get(user_id)

    # --- Cells ------------------------------------------------------------

    async def cells(
        self, row: RowData, schema: Schema, props: Sequence[Property] | None = None
    ) -> dict[str, Any]:
        """The values of a row as the API returns them, keyed by property id."""
        return {prop.id: await self.cell(row, schema, prop) for prop in props or schema.active}

    async def cell(self, row: RowData, schema: Schema, prop: Property) -> Any:
        self.consume(row)
        stored = fitting_value(row, prop)
        kind = prop.type
        if kind is T.TITLE:
            return row.title
        if kind in (T.SELECT, T.STATUS):
            return stored if stored is not None and prop.option(stored) else None
        if kind is T.MULTI_SELECT:
            return [item for item in stored or [] if prop.option(item)]
        if kind is T.CHECKBOX:
            return bool(stored)
        if kind is T.PERSON:
            return list(stored or [])
        if kind is T.FILES:
            return await self.readable_files(stored)
        if kind is T.RELATION:
            return [
                {"id": str(item.id), "title": item.title, "icon": item.icon}
                for item in await self.related(row, prop)
            ]
        if kind is T.PAGE:
            return [
                {"id": str(page.id), "title": page.title, "icon": page.icon}
                for page in await self.linked_pages(stored, row.project_id)
            ]
        if kind is T.MENTION:
            return await self.mentions(stored)
        if kind is T.SUB_PAGES:
            return [
                {"id": str(child.id), "title": child.title, "icon": child.icon, "kind": child.kind}
                for child in await self.readable_subpages(row)
            ]
        if kind is T.PULL_REQUESTS:
            return pull_requests.cell(await self.readable_pull_requests(row))
        if kind is T.CREATED_TIME:
            return iso(row.created_at)
        if kind is T.LAST_EDITED_TIME:
            return iso(row.updated_at)
        if kind is T.CREATED_BY:
            return str(row.created_by_id) if row.created_by_id else None
        if kind is T.LAST_EDITED_BY:
            return str(row.updated_by_id) if row.updated_by_id else None
        if kind is T.UNIQUE_ID:
            return row.number
        if kind in COMPUTED:
            try:
                computed = formula.to_json(await self.value(row, schema, prop))
            except FormulaError as error:
                if error.code is not None:
                    return {"error": error.message, "code": error.code}
                return {"error": error.message}
            if ignored := self.ignored.get((row.id, prop.id)):
                computed["ignored"] = ignored
            return computed
        return stored

    async def text(self, row: RowData, schema: Schema, prop: Property) -> str:
        """A cell as plain text, for export and indexing."""
        self.consume(row)
        kind = prop.type
        stored = fitting_value(row, prop)
        if kind is T.TITLE:
            return row.title
        if kind is T.SUB_PAGES:
            return ", ".join(child.title for child in await self.readable_subpages(row))
        if kind is T.PULL_REQUESTS:
            return pull_requests.text(await self.readable_pull_requests(row))
        if kind in COMPUTED:
            try:
                return formula.format_value(await self.value(row, schema, prop))
            except FormulaError:
                return ""
        if kind in (T.CREATED_TIME, T.LAST_EDITED_TIME):
            moment = row.created_at if kind is T.CREATED_TIME else row.updated_at
            return format_date({"start": iso(moment)})
        if kind in (T.CREATED_BY, T.LAST_EDITED_BY):
            user = row.created_by_id if kind is T.CREATED_BY else row.updated_by_id
            return await self.name(user) or ""
        if kind is T.UNIQUE_ID:
            if row.number is None:
                return ""
            prefix = prop.config.get("prefix")
            return f"{prefix}-{row.number}" if prefix else str(row.number)
        names: dict[str, str] = {}
        if kind is T.PERSON:
            await self.load_users(_uuids(stored))
            names = {str(key): value for key, value in self.users.items()}
        elif kind is T.FILES:
            names = {file["id"]: file["file_name"] for file in await self.readable_files(stored)}
        elif kind is T.RELATION:
            names = {str(item.id): item.title for item in await self.related(row, prop)}
        elif kind is T.MENTION:
            names = {item["id"]: item["title"] for item in await self.mentions(stored)}
        elif kind is T.PAGE:
            names = {
                str(page.id): page.title for page in await self.linked_pages(stored, row.project_id)
            }
        return render(prop, stored, names)

    # --- Values, as formulas and rollups read them -------------------------

    def _spend(self, units: int) -> None:
        """Take work from the budget of this computer; past it, the cell is too large."""
        self.budget -= units
        if self.budget < 0:
            raise _too_large()

    def _exhausted(self) -> bool:
        """Whether the budget or the output of this computer is used up, rather than the
        limits of one value."""
        return self.budget < 0 or self.output > MAX_OUTPUT

    def charge(self, units: int) -> None:
        """Work done for this computer's reader outside of a cell (grouping a calculation)."""
        self._spend(units)

    def _produce(self, value: Any) -> None:
        """Charge what a rollup gathers or a formula returns, before anything reads it."""
        self._grow(output_size(value))

    def _grow(self, size: int) -> None:
        self.output += size
        if self.output > MAX_OUTPUT:
            raise _too_large()

    def _parse(self, expression: str) -> formula.Node:
        if expression not in self.parsed:
            try:
                self.parsed[expression] = formula.parse(expression)
            except FormulaError as error:
                self.parsed[expression] = error
        parsed = self.parsed[expression]
        if isinstance(parsed, FormulaError):
            raise FormulaError(f"Syntax error: {parsed.message}")
        return parsed

    async def value(
        self,
        row: RowData,
        schema: Schema,
        prop: Property,
        chain: tuple[tuple[uuid.UUID, str], ...] = (),
    ) -> formula.Value:
        """The value of a property as a formula reads it; raises :class:`FormulaError`."""
        self.consume(row)
        if prop.type not in COMPUTED:
            return await self._stored_value(row, prop)
        key = (row.id, prop.id)
        if key in self.results:
            self.reached = min(self.reached, self.waiting.get(key, MAX_CHAIN))
            ok, result = self.results[key]
            if ok:
                return result
            raise FormulaError(result.message, code=result.code)
        if key in chain:
            self.reached = min(self.reached, chain.index(key))
            raise FormulaError("Circular reference", code="circular_reference")
        if len(chain) >= MAX_CHAIN:
            self.reached = 0
            raise FormulaError("Too many nested references", code="reference_depth")
        depth = len(chain)
        outer, self.reached = self.reached, depth
        try:
            if prop.type is T.FORMULA:
                result = await self._formula(row, schema, prop, (*chain, key))
            else:
                result = await self._rollup(row, schema, prop, (*chain, key))
        except FormulaError as error:
            self.results[key] = (False, error)
            if self.reached < depth:
                # Read from elsewhere once that value is computed, it may well succeed.
                self.waiting[key] = self.reached
                self.pending.setdefault(self.reached, []).append(key)
            raise
        else:
            # A value is only ever computed from values that succeeded: it holds for any chain.
            self.results[key] = (True, result)
            return result
        finally:
            for done in self.pending.pop(depth, ()):
                self.results.pop(done, None)
                self.waiting.pop(done, None)
            self.reached = min(outer, self.reached)

    async def _formula(
        self,
        row: RowData,
        schema: Schema,
        prop: Property,
        chain: tuple[tuple[uuid.UUID, str], ...],
    ) -> formula.Value:
        node = self._parse(prop.config.get("expression", ""))
        env: dict[str, formula.Value | Failed | formula.Unread] = {}
        unread: dict[str, Property] = {}
        for name in formula.references(node):
            ref = schema.by_name(name)
            if ref is None:
                env[name] = Failed(f"Unknown property {name!r}")
            elif ref.type in COMPUTED:
                # Computed once the formula reaches it: a branch it does not take costs nothing.
                env[name], unread[name] = formula.UNREAD, ref
            else:
                env[name] = await self._formula_value(row, schema, ref, chain)
        # Evaluated again once the values it asks for, of this row or of related rows, are
        # read, within the limits of one evaluation. Its steps, the list items it reads and
        # what map() makes are taken from the budget and the output of this computer as it
        # goes, failed attempts included.
        spent = formula.Spent()
        while True:
            self._spend(1 + sum(len(value) for value in env.values() if isinstance(value, list)))
            work, mapped = spent.steps + spent.visits, spent.mapped
            spent.ceiling = work + self.budget
            missing = None
            try:
                result = formula.evaluate(node, env, now=self.now, spent=spent)
            except formula.Missing as asked:
                missing = asked
            finally:
                self._spend(spent.steps + spent.visits - work)
                self._grow(spent.mapped - mapped)
            if missing is None:
                self._produce(result)
                return result
            if missing.group is None:
                ref = unread[missing.name]
                env[missing.name] = await self._formula_value(row, schema, ref, chain)
            else:
                await self._read_member(missing.group, missing.name, chain)

    async def _formula_value(
        self,
        row: RowData,
        schema: Schema,
        ref: Property,
        chain: tuple[tuple[uuid.UUID, str], ...],
    ) -> formula.Value | Failed:
        """The value of the property ``ref`` of ``row`` as its formulas read it: a relation as
        its readable rows, an error as a value that fails the formula once it reads it."""
        try:
            if ref.type is T.RELATION:
                return await self._formula_rows(row, ref)
            return await self.value(row, schema, ref, chain)
        except FormulaError as error:
            if error.code == TOO_LARGE:
                raise
            message, name = error.message, ref.name
            return Failed(message if message.startswith(name) else f"{name}: {message}", error.code)

    async def _formula_rows(self, row: RowData, relation: Property) -> list[formula.Value]:
        """The readable related rows as a formula reads them: their titles, with the values
        ``.prop("Name")`` asks for read on demand (:meth:`_read_member`)."""
        related = await self.related(row, relation)
        group = _RowGroup(relation, [])
        rows: list[formula.Value] = []
        for item in related:
            read = formula.Row(item.title, str(item.id), {}, group)
            group.rows.append((read, item))
            rows.append(read)
        return rows

    async def _read_member(
        self, group: "_RowGroup", name: str, chain: tuple[tuple[uuid.UUID, str], ...]
    ) -> None:
        """Read the property ``name`` of every row of ``group``, each for this reader like a
        rollup reads it: a relation as its readable rows, errors as the value of one row.
        A row past the limits of its own value fails only a formula that reads that row."""
        target = await self.schema(uuid.UUID(str(group.relation.config.get("database_id"))))
        prop = target.by_name(name)
        self._spend(len(group.rows))
        for read, item in group.rows:
            if prop is None:
                read.values[name] = Failed(f"Unknown property {name!r} of a related row")
                continue
            try:
                if prop.type is T.RELATION:
                    value = await self._formula_rows(item, prop)
                else:
                    value = await self.value(item, target, prop, chain)
            except FormulaError as error:
                if error.code == TOO_LARGE and self._exhausted():
                    raise
                message = error.message
                read.values[name] = Failed(
                    message if message.startswith(name) else f"{name}: {message}", error.code
                )
                continue
            self._produce(value)
            read.values[name] = value

    async def passes_filter(
        self,
        row: RowData,
        schema: Schema,
        tree: Mapping[str, Any],
        chain: tuple[tuple[uuid.UUID, str], ...] = (),
    ) -> bool:
        from syna.databases import query

        for join in ("and", "or"):
            if join in tree:
                conditions = [
                    await self.passes_filter(row, schema, child, chain) for child in tree[join]
                ]
                return all(conditions) if join == "and" else not conditions or any(conditions)

        prop = schema.require(tree["property"])
        operator, target = tree["operator"], tree.get("value")
        today = self.now.date()
        if prop.type in COMPUTED:
            try:
                value = await self.value(row, schema, prop, chain)
            except FormulaError as error:
                if error.code is not None:
                    raise
                return False
            return query.matches(operator, value, target, today)

        if prop.type in (T.RELATION, T.PAGE, T.MENTION, T.FILES, T.SUB_PAGES):
            if prop.type is T.SUB_PAGES:
                return bool(await self.readable_subpages(row, budgeted=True)) == (
                    operator == "is_not_empty"
                )
            self._spend(_reference_filter_cost(prop))
            stored = fitting_value(row, prop) or []
            if target == "@me" and prop.type is T.MENTION:
                me = self.reader.principal
                target = f"@{me.user_id}" if me else None
            if operator in ("contains", "does_not_contain"):
                # Only this operand's visibility can affect membership.
                stored = [target] if target in stored else []
            if prop.type is T.FILES:
                present = bool(await self.readable_files(stored))
            elif prop.type is T.RELATION:
                present = bool(await self.related_rows(prop, _uuids(stored)))
            elif prop.type is T.MENTION:
                present = bool(await self.mentions(stored))
            else:
                present = bool(await self.linked_pages(stored, row.project_id))
            return present == (operator in ("contains", "is_not_empty"))
        if prop.type is T.TITLE:
            value = row.title
        elif prop.type is T.CHECKBOX:
            value = bool(fitting_value(row, prop))
        elif prop.type in (
            T.CREATED_BY,
            T.LAST_EDITED_BY,
            T.CREATED_TIME,
            T.LAST_EDITED_TIME,
            T.UNIQUE_ID,
        ):
            value = await self.cell(row, schema, prop)
        else:
            value = fitting_value(row, prop)
        if prop.type in (T.PERSON, T.CREATED_BY, T.LAST_EDITED_BY) and target == "me":
            target = str(self.reader.principal.user_id) if self.reader.principal else None
        if prop.type in (T.SELECT, T.STATUS):
            if operator in ("is_any_of", "is_none_of"):
                return (value in target) == (operator == "is_any_of")
            if operator in ("equals", "does_not_equal"):
                return (value == target) == (operator == "equals")
        if isinstance(value, list) and operator in ("contains", "does_not_contain"):
            return (target in value) == (operator == "contains")
        if value and prop.type in (T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME):
            start = value["start"] if isinstance(value, dict) else value
            end = (value.get("end") or start) if isinstance(value, dict) else start
            value = date.fromisoformat(start[:10])
            if operator in ("between", "overlaps"):
                low, high = (query._resolve_day(day, today) for day in target)
                last = date.fromisoformat(end[:10]) if operator == "overlaps" else value
                return value <= high and last >= low
        return query.matches(operator, value, target, today)

    async def _prepare_rollup_filter(
        self, tree: Mapping[str, Any], schema: Schema, related: Sequence[RowData]
    ) -> None:
        """Validate once and batch the references needed for membership or emptiness."""
        from syna.databases import query

        emptiness_props: dict[str, Property] = {}
        filter_subpages = False
        operand_count = 0
        row_operands: set[uuid.UUID] = set()
        page_operands: set[uuid.UUID] = set()
        for leaf in query._leaves(tree):
            column = schema.get(leaf["property"])
            if column is None:
                raise FormulaError(
                    "The filter of this rollup reads a property that no longer exists"
                )
            if not query.rollup_condition_fits(column, leaf):
                raise FormulaError("The filter of this rollup reads a property that changed type")
            if column.type is T.SUB_PAGES:
                filter_subpages = True
            elif column.type in (T.RELATION, T.PAGE, T.MENTION, T.FILES):
                if leaf["operator"] in ("is_empty", "is_not_empty"):
                    emptiness_props[column.id] = column
                else:
                    operand_count += 1
                    operands = row_operands if column.type is T.RELATION else page_operands
                    operands.update(_uuids([leaf["value"]]))
        if not related:
            return
        self._spend(operand_count)
        await self.load_rows(row_operands)
        await self.load_pages(page_operands)
        if filter_subpages:
            await self.load_subpages(related, budgeted=True)
        if emptiness_props:
            self._spend(
                len(related)
                * sum(_reference_filter_cost(column) for column in emptiness_props.values())
            )
            await self.prepare(related, schema, properties=list(emptiness_props.values()))

    async def _rollup(
        self,
        row: RowData,
        schema: Schema,
        prop: Property,
        chain: tuple[tuple[uuid.UUID, str], ...],
    ) -> formula.Value:
        relation = schema.get(prop.config.get("relation_property_id") or "")
        if relation is None or relation.type is not T.RELATION:
            raise FormulaError("The relation of this rollup no longer exists")
        try:
            target_id = uuid.UUID(str(relation.config.get("database_id")))
        except ValueError as error:
            raise FormulaError("The relation of this rollup no longer exists") from error
        function = prop.config.get("function", "count")
        target_schema = await self.schema(target_id)
        if self.database_places[target_id] is None:
            return aggregate(function, [])
        target = target_schema.get(prop.config.get("target_property_id") or "")
        if target is None:
            raise FormulaError("The property this rollup reads no longer exists")
        tree = prop.config.get("filter")
        values = []
        size = 0
        related = await self.related(row, relation)
        self._spend(len(related))
        if tree is not None:
            await self._prepare_rollup_filter(tree, target_schema, related)
        for item in related:
            if tree is not None and not await self.passes_filter(item, target_schema, tree, chain):
                continue
            try:
                if function == "date_range" and target.type is T.DATE:
                    value = await self._stored_value(item, target, date_range=True)
                else:
                    value = await self.value(item, target_schema, target, chain)
            except FormulaError as error:
                if error.code is not None:
                    raise
                raise FormulaError(f"A related value has an error: {error.message}") from error
            count = len(value) if isinstance(value, list) else 1
            size += count
            if size > MAX_ROLLUP_VALUES:
                raise _too_large()
            self._spend(count)
            self._produce(value)
            values.append(value)
        result, ignored = rollup(function, values)
        if ignored:
            self.ignored[chain[-1]] = ignored
        return result

    async def _stored_value(
        self, row: RowData, prop: Property, *, date_range: bool = False
    ) -> formula.Value:
        stored = fitting_value(row, prop)
        kind = prop.type
        if kind is T.TITLE:
            return row.title
        if kind in (T.TEXT, T.URL, T.EMAIL, T.PHONE, T.PLACE):
            return stored or None
        if kind is T.NUMBER:
            return float(stored) if stored is not None else None
        if kind in (T.SELECT, T.STATUS):
            option = prop.option(stored) if stored else None
            return option["name"] if option else None
        if kind is T.MULTI_SELECT:
            return [o["name"] for o in (prop.option(item) for item in stored or []) if o]
        if kind is T.DATE:
            if date_range and stored and stored.get("end"):
                return [_date_value(stored), _date_value(stored, "end")]
            return _date_value(stored)
        if kind is T.CHECKBOX:
            return bool(stored)
        if kind is T.PERSON:
            return await self.names(stored)
        if kind is T.FILES:
            return [file["file_name"] for file in await self.readable_files(stored)]
        if kind is T.RELATION:
            return [item.title for item in await self.related(row, prop)]
        if kind is T.MENTION:
            return [item["title"] for item in await self.mentions(stored)]
        if kind is T.PAGE:
            return [page.title for page in await self.linked_pages(stored, row.project_id)]
        if kind is T.SUB_PAGES:
            children = await self.readable_subpages(row, budgeted=True)
            titles = [child.title for child in children]
            self._produce(titles)
            return titles
        if kind is T.CREATED_TIME:
            return row.created_at
        if kind is T.LAST_EDITED_TIME:
            return row.updated_at
        if kind is T.CREATED_BY:
            return await self.name(row.created_by_id)
        if kind is T.LAST_EDITED_BY:
            return await self.name(row.updated_by_id)
        if kind is not T.UNIQUE_ID or row.number is None:
            return None
        prefix = prop.config.get("prefix")
        return f"{prefix}-{row.number}" if prefix else float(row.number)
