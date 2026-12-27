"""Databases and rows in the memory, through the mirror every page has (``syna.pages.mirror``).

A row's mirror holds its own values as text (:func:`syna.databases.rows.row_text`),
then its body; a database's mirror holds its description. What a row reads from
other rows or files (relation titles, rollups, formulas over them) stays out of
the mirror: raising, moving or trashing those would not rewrite it. Row
changes refresh the mirror of the row; bulk changes, imports and schema changes
mark the rows, which the sweeper of the pages syncs within minutes.

The mirror names everybody in the row. An external person reads it without the people they
may not know of (:func:`syna.databases.rows.texts_for`, by ``syna.memory.access.as_read``).
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.databases import rows
from syna.databases.access import load_database
from syna.memory import access as memory_access
from syna.pages import mirror
from syna.pages.models import Page, PageKind


async def _row_body(session: AsyncSession, page_id: uuid.UUID) -> str:
    return await rows.row_text(session, page_id)


async def _database_body(session: AsyncSession, page_id: uuid.UUID) -> str:
    return (await load_database(session, page_id)).description or ""


def _uuid(value: object) -> uuid.UUID:
    return uuid.UUID(str(value))


async def _rows_of(session: AsyncSession, database_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await session.scalars(
            select(Page.id).where(
                Page.parent_id == database_id,
                Page.kind == PageKind.ROW,
                Page.trashed_at.is_(None),
            )
        )
    )


async def _on_row_change(session: AsyncSession, event: events.Event) -> None:
    if event.payload.get("defer_mirror"):
        return
    if event.action == "database_row.update" and "title" in event.payload:
        # Renamed with these values: the rename refreshed the mirror with them already.
        return
    # No value changed (an icon): the text of the row is as it was, its mark stays.
    same_text = event.action == "database_row.update" and not event.payload.get("values")
    await mirror.request_sync(session, _uuid(event.target_id), same_text=same_text)


async def _on_rows_change(session: AsyncSession, event: events.Event) -> None:
    await mirror.mark_for_sync(session, [_uuid(row_id) for row_id in event.payload["row_ids"]])


async def _on_database_change(session: AsyncSession, event: events.Event) -> None:
    database_id = _uuid(event.target_id)
    if event.action in ("database.create", "database.update"):
        await mirror.request_sync(session, database_id)
        return
    # The names of the properties or the rows themselves changed: every row's text may.
    await mirror.mark_for_sync(session, await _rows_of(session, database_id))


mirror.body_providers[PageKind.ROW] = _row_body
mirror.title_lines[PageKind.ROW] = rows.title_line
memory_access.row_texts = rows.texts_for
mirror.body_providers[PageKind.DATABASE] = _database_body
events.subscribe(_on_row_change, actions=["database_row.create", "database_row.update"])
events.subscribe(_on_rows_change, actions=["database_row.bulk_update"])
events.subscribe(
    _on_database_change,
    actions=[
        "database.create",
        "database.update",
        "database.import",
        "database_property.create",
        "database_property.update",
        "database_property.move",
        "database_property.delete",
        "database_property.restore",
        "database_property.convert",
        "database_property.undo_conversion",
    ],
)
