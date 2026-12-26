"""The date of what a source says: when it was written or last changed, never when it was imported.

The model is given these dates with each source, and the sources of an answer show them.

* Imported items: the dates of their source. When it gave none (an uploaded file, an import
  without dates) the date is unknown, and said so.
* Pages and whiteboards: when they were made, and when their text last changed.
* Notes: when they were written, and when their text last changed.
* Facts written by people: the same. Facts taken from other items: the date of the latest of
  those items, since the fact was only found later. Who reads a fact reads its evidence.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import ColumnElement, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna.memory.access import read_from_scans
from syna.memory.models import FactEvidence, FactOrigin, MemoryItem, MemoryKind

#: Written in Syna, by a person or an agent: Syna itself knows when.
WRITTEN_HERE = frozenset({"manual", "mcp", "personal", "assistant"})


@dataclass(frozen=True, slots=True)
class Dates:
    #: When it was first in Syna: said only when nothing else is known.
    added: datetime
    written: datetime | None = None
    changed: datetime | None = None
    #: The date is the one of the item a fact was taken from.
    of_source: bool = False
    #: The text, or that of a source of the fact, was read from a scan or a photo.
    from_scan: bool = False

    @property
    def latest(self) -> datetime | None:
        """When what it says was last true to its author; None when unknown."""
        return self.changed or self.written

    def text(self) -> str:
        """For the model, in a few words."""
        if self.from_scan:
            return f"{self._when()}, read from a scan: letters and digits may be wrong"
        return self._when()

    def _when(self) -> str:
        if self.latest is None:
            return f"Date: unknown (added to Syna on {_day(self.added)})"
        if self.of_source:
            return f"Date: taken from a source of {_day(self.latest)}"
        written = _day(self.written) if self.written else None
        changed = _day(self.changed) if self.changed else None
        if written is None:
            return f"Date: last changed {changed}"
        if changed is None or changed == written:
            return f"Date: written {written}"
        return f"Date: written {written}, last changed {changed}"


def _day(at: datetime) -> str:
    return at.astimezone(UTC).date().isoformat()


async def dates(session: AsyncSession, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Dates]:
    """The dates of memory items, by id. The caller has checked that they can be read."""
    if not item_ids:
        return {}
    found, taken = await _own(session, item_ids)
    if not taken:
        return await _with_scans(session, found, {})
    evidence: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for fact_id, source_id in await session.execute(
        select(FactEvidence.fact_id, FactEvidence.source_id).where(FactEvidence.fact_id.in_(taken))
    ):
        evidence[fact_id].append(source_id)
    sources, _ = await _own(session, {source for ids in evidence.values() for source in ids})
    for fact_id, source_ids in evidence.items():
        known = [
            sources[source].latest
            for source in source_ids
            if source in sources and sources[source].latest is not None
        ]
        added = found[fact_id].added
        found[fact_id] = Dates(added, max(known), of_source=True) if known else Dates(added)
    return await _with_scans(session, found, evidence)


async def _with_scans(
    session: AsyncSession,
    found: dict[uuid.UUID, Dates],
    evidence: Mapping[uuid.UUID, Collection[uuid.UUID]],
) -> dict[uuid.UUID, Dates]:
    scans = await read_from_scans(
        session, set(found).union(source for ids in evidence.values() for source in ids)
    )
    for item_id in found if scans else ():
        if item_id in scans or not scans.isdisjoint(evidence.get(item_id, ())):
            found[item_id] = replace(found[item_id], from_scan=True)
    return found


def later(first: datetime | None, second: datetime | None) -> bool | None:
    """Whether the first of two dates is the later one; None when that is not certain: one is
    unknown, or on the same day one says no hour."""
    if first is None or second is None or first == second:
        return None
    days = [at.astimezone(UTC) for at in (first, second)]
    if days[0].date() == days[1].date() and any(at.time() == time.min for at in days):
        return None
    return first > second


def latest_of(item: type[MemoryItem]) -> ColumnElement[datetime | None]:
    """:attr:`Dates.latest` of an item, in SQL."""
    source = aliased(MemoryItem)
    taken = (
        select(func.max(_own_latest(source)))
        .join(FactEvidence, FactEvidence.source_id == source.id)
        .where(FactEvidence.fact_id == item.id)
        .correlate(item)
        .scalar_subquery()
    )
    return case(
        (and_(item.kind == MemoryKind.FACT, item.origin == FactOrigin.AUTO), taken),
        else_=_own_latest(item),
    )


def _own_latest(item: type[MemoryItem]) -> ColumnElement[datetime | None]:
    """The latest of the dates of :func:`_own`, in SQL."""
    return case(
        (item.kind == MemoryKind.FACT, func.coalesce(item.written_at, item.created_at)),
        (
            item.kind == MemoryKind.PAGE,
            func.coalesce(item.written_at, item.source_updated_at, item.occurred_at),
        ),
        (
            or_(item.source_created_at.is_not(None), item.source_updated_at.is_not(None)),
            func.coalesce(item.source_updated_at, item.source_created_at),
        ),
        (
            item.source_type.in_(WRITTEN_HERE),
            func.coalesce(item.content_changed_at, item.occurred_at),
        ),
    )


async def of_rows(
    session: AsyncSession, rows: Iterable[Any], mirrors: Mapping[uuid.UUID, uuid.UUID]
) -> dict[uuid.UUID, Dates]:
    """The dates of what a tool returned: memory items, and pages and whiteboards by their own
    id (``mirrors``: the mirror of each page). Conversations have none: their messages do."""
    from syna.whiteboards.models import Whiteboard  # imports the memory

    rows = list(rows)
    known = await dates(
        session, {row.id for row in rows if isinstance(row, MemoryItem)} | set(mirrors.values())
    )
    found = {row.id: known[key] for row in rows if (key := mirrors.get(row.id, row.id)) in known}
    for row in rows:
        if isinstance(row, Whiteboard):
            found[row.id] = Dates(row.created_at, row.created_at, row.updated_at)
    return found


async def _own(
    session: AsyncSession, item_ids: Collection[uuid.UUID]
) -> tuple[dict[uuid.UUID, Dates], set[uuid.UUID]]:
    """The dates each item has by itself, and the facts that were taken from other items."""
    if not item_ids:
        return {}, set()
    rows = await session.execute(
        # Columns: some are deferred on the entity.
        select(
            MemoryItem.id,
            MemoryItem.kind,
            MemoryItem.source_type,
            MemoryItem.origin,
            MemoryItem.occurred_at,
            MemoryItem.created_at,
            MemoryItem.source_created_at,
            MemoryItem.source_updated_at,
            MemoryItem.written_at,
            MemoryItem.content_changed_at,
        ).where(MemoryItem.id.in_(item_ids))
    )
    found: dict[uuid.UUID, Dates] = {}
    taken: set[uuid.UUID] = set()
    for row in rows:
        if row.kind is MemoryKind.FACT:
            found[row.id] = Dates(row.created_at, row.created_at, row.written_at)
            if row.origin is FactOrigin.AUTO:
                taken.add(row.id)
        elif row.kind is MemoryKind.PAGE:
            changed = row.written_at or row.source_updated_at
            found[row.id] = Dates(row.created_at, row.occurred_at, changed)
        elif row.source_created_at is not None or row.source_updated_at is not None:
            found[row.id] = Dates(row.created_at, row.source_created_at, row.source_updated_at)
        elif row.source_type in WRITTEN_HERE:
            found[row.id] = Dates(row.created_at, row.occurred_at, row.content_changed_at)
        else:
            found[row.id] = Dates(row.created_at)
    return found, taken
