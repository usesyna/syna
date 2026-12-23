"""Dependencies between the rows of a database, and the dates that move with them.

A relation of a database with itself can say which rows a row waits for
(``dependency`` in its configuration). The timeline draws it as arrows, and when the date
(``dependency_date``) of a row changes, the rows that wait for it can move with it:

* ``arrows``: nothing moves, the arrows only show the order;
* ``overlap``: a row that would start before the end of one it waits for starts after it;
* ``gap``: a row moves by as much as the end of the one it waits for did, either way.

A row that moves keeps its length, and moves in turn the rows that wait for it. Rows in a
circle, rows the writer cannot read and rows without a date stay where they are.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.access import Reader, conflict
from syna.databases.models import DatabaseRow
from syna.databases.properties import Property, PropertyType, Schema
from syna.pages.models import Page, PageKind

# Rows one change of date can move: past this many the change is refused, never half done.
MAX_SHIFTED = 200
_DAY = timedelta(days=1)

DateValue = Mapping[str, Any]


def dependency_of(schema: Schema) -> tuple[Property, Property] | None:
    """The relation that says which rows a row waits for, and the date that moves with it."""
    for prop in schema.active:
        if prop.type is PropertyType.RELATION and prop.config.get("dependency"):
            when = schema.get(str(prop.config.get("dependency_date")))
            if when is None or when.type is not PropertyType.DATE:
                return None
            return prop, when
    return None


def _moment(value: str) -> datetime:
    if len(value) == 10:
        return datetime.combine(date.fromisoformat(value), datetime.min.time())
    return datetime.fromisoformat(value).replace(tzinfo=None)


def _timed(value: DateValue) -> bool:
    return len(value["start"]) > 10


def _start(value: DateValue) -> datetime:
    return _moment(value["start"])


def _end(value: DateValue) -> datetime:
    """When the row is over: a day without a time lasts until the next one."""
    end = _moment(value.get("end") or value["start"])
    return end if _timed(value) else end + _DAY


def _whole_days(delta: timedelta, *, up: bool = False) -> timedelta:
    days, rest = divmod(delta, _DAY)
    return timedelta(days=days + (1 if rest and (up or rest * 2 >= _DAY) else 0))


def _moved(value: DateValue, delta: timedelta) -> dict[str, Any]:
    def part(text: str) -> str:
        moment = _moment(text) + delta
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if len(text) > 10 else f"{moment:%Y-%m-%d}"

    end = value.get("end")
    return {"start": part(value["start"]), "end": part(end) if end else None}


def shifted(
    mode: str, value: DateValue, waits_for: Collection[tuple[DateValue | None, DateValue]]
) -> dict[str, Any] | None:
    """Where a row goes when the rows it waits for moved (from, to), or None to stay."""
    if mode == "overlap":
        late = max(_end(after) for _, after in waits_for) - _start(value)
    else:
        moves = [_end(after) - _end(before) for before, after in waits_for if before]
        late = max(moves, default=timedelta())
    if not _timed(value):
        late = _whole_days(late, up=mode == "overlap")
    if not late or (mode == "overlap" and late < timedelta()):
        return None
    try:
        return _moved(value, late)
    except OverflowError as error:
        raise conflict("A row that waits for this one would move past the calendar") from error


async def _waiting(
    session: AsyncSession,
    reader: Reader,
    database_id: uuid.UUID,
    relation: Property,
    row_ids: Collection[str],
) -> list[tuple[uuid.UUID, dict[str, Any]]]:
    """The rows that wait for one of ``row_ids``, among those the writer reads."""
    found = await session.execute(
        select(DatabaseRow.id, DatabaseRow.values)
        .join(Page, Page.id == DatabaseRow.id)
        .where(
            Page.parent_id == database_id,
            Page.kind == PageKind.ROW,
            Page.trashed_at.is_(None),
            reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
            or_(*(DatabaseRow.values.contains({relation.id: [item]}) for item in sorted(row_ids))),
        )
        .order_by(DatabaseRow.id)
    )
    return [(row_id, values) for row_id, values in found]


async def following_dates(
    session: AsyncSession,
    reader: Reader,
    database_id: uuid.UUID,
    schema: Schema,
    row_id: uuid.UUID,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    staying: Collection[uuid.UUID] = (),
) -> dict[uuid.UUID, dict[str, Any]]:
    """The values to write on the rows that move because the date of ``row_id`` changed.

    ``staying`` are rows written by the same batch: they go where the batch puts them.
    """
    found = dependency_of(schema)
    if found is None:
        return {}
    relation, when = found
    mode = relation.config["dependency"]
    if mode == "arrows" or not after.get(when.id) or before.get(when.id) == after.get(when.id):
        return {}
    origin = str(row_id)
    dates: dict[str, DateValue] = {}
    waits_for: dict[str, set[str]] = defaultdict(set)
    reached = {origin}
    edge = {origin}
    held = {origin, *map(str, staying)}
    while edge:
        following = set()
        for waiting_id, values in await _waiting(session, reader, database_id, relation, edge):
            key = str(waiting_id)
            if key in held or not values.get(when.id):
                continue
            dates[key] = values[when.id]
            waits_for[key] |= edge.intersection(values.get(relation.id) or [])
            if key not in reached:
                following.add(key)
        reached |= following
        edge = following
        if len(reached) > MAX_SHIFTED + 1:
            raise conflict(
                f"More than {MAX_SHIFTED} rows wait for this one and would move with it. "
                "Set the dependency to arrows only, or move them in smaller groups."
            )
    # From the first rows to the last, so that a row that waits for two moves only once.
    moves: dict[str, tuple[DateValue | None, DateValue]] = {
        origin: (before.get(when.id), after[when.id])
    }
    settled = {origin}
    left = dict(waits_for)
    while ready := sorted(key for key, waits in left.items() if waits <= settled):
        for key in ready:
            causes = [moves[item] for item in sorted(left.pop(key)) if item in moves]
            settled.add(key)
            target = shifted(mode, dates[key], causes) if causes else None
            if target is not None:
                moves[key] = (dates[key], target)
    return {uuid.UUID(key): {when.id: to} for key, (_, to) in moves.items() if key != origin}
