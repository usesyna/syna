"""Closing a period, such as a sprint, and carrying its open tasks into the next one.

A period is any row that rows of other databases link to. Its open tasks are the linked
rows whose status is not complete; what is done stays with the period it was done in.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.databases import rows
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    RowAccess,
    conflict,
    get_database,
    get_row,
    lock_databases,
)
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import Property, PropertyType, Schema, invalid
from syna.databases.schemas import DatabaseCarry, DatabaseCarryTarget
from syna.errors import ApiError
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal
from syna.workspaces.models import Role

T = PropertyType
MAX_CARRIED = 500
_NUMBER = re.compile(r"(\d+)(\D*)$")


@dataclass(frozen=True, slots=True)
class _Tasks:
    database: DatabaseAccess
    links: list[Property]
    done: Property

    def is_open(self, values: dict[str, Any]) -> bool:
        value = values.get(self.done.id)
        if self.done.type is T.CHECKBOX:
            return value is not True
        option = self.done.option(value) if value else None
        return option is None or option.get("group") != "complete"


def _done_property(database: Database) -> Property | None:
    schema = Schema(database.properties)
    chosen = schema.get((database.task_settings or {}).get("done_property"))
    if chosen is not None and chosen.type in (T.STATUS, T.CHECKBOX):
        return chosen
    return next((prop for prop in schema.active if prop.type is T.STATUS), None)


async def _task_databases(
    session: AsyncSession, principal: Principal, found: RowAccess
) -> list[_Tasks]:
    """The databases the caller edits, with a status, whose rows link to those of this one."""
    target = str(found.database_id)
    ids = await session.scalars(
        select(Database.id)
        .join(Page, Page.id == Database.id)
        .where(
            Page.workspace_id == found.page.workspace_id,
            Page.trashed_at.is_(None),
            Database.id != found.database_id,
            Database.properties.contains([{"type": "relation", "config": {"database_id": target}}]),
        )
        .order_by(Database.id)
    )
    result = []
    for database_id in list(ids):
        try:
            access = await get_database(session, principal, database_id, Role.EDITOR)
        except ApiError:
            continue
        done = _done_property(access.database)
        links = [
            prop
            for prop in Schema(access.database.properties).active
            if prop.type is T.RELATION and str(prop.config.get("database_id")) == target
        ]
        if done is not None and links:
            result.append(_Tasks(access, links, done))
    return result


async def _open_tasks(
    session: AsyncSession, principal: Principal, found: RowAccess, tasks: _Tasks
) -> list[tuple[uuid.UUID, dict[str, Any]]]:
    reader = Reader(principal)
    listed = []
    for prop in tasks.links:
        listed += (
            await session.execute(
                select(Page.id, DatabaseRow.values)
                .join(DatabaseRow, DatabaseRow.id == Page.id)
                .where(
                    Page.parent_id == tasks.database.id,
                    Page.kind == PageKind.ROW,
                    Page.trashed_at.is_(None),
                    reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
                    DatabaseRow.values.contains({prop.id: [str(found.id)]}),
                )
            )
        ).all()
    return sorted(
        {row_id: values for row_id, values in listed if tasks.is_open(values)}.items(),
        key=lambda item: item[0],
    )


def next_title(title: str) -> str:
    """``Sprint 12`` gives ``Sprint 13``; a title without a number gets a 2."""
    match = _NUMBER.search(title)
    if match is None:
        return f"{title} 2".strip()
    number = str(int(match[1]) + 1).zfill(len(match[1]))
    return f"{title[: match.start()]}{number}{match[2]}"


def _next_dates(schema: Schema, values: dict[str, Any]) -> dict[str, Any]:
    """The ranges of the period, moved right after it for as long as it lasted."""
    moved = {}
    for prop in schema.active:
        value = values.get(prop.id)
        if prop.type is not T.DATE or not isinstance(value, dict) or not value.get("end"):
            continue
        start, end = value["start"], value["end"]
        first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
        days = (last.date() - first.date()).days + (1 if len(end) == 10 else 0)
        shift = timedelta(days=max(days, 1))

        def later(text: str, by: timedelta = shift) -> str:
            shifted = datetime.fromisoformat(text) + by
            return shifted.date().isoformat() if len(text) == 10 else shifted.isoformat()

        moved[prop.id] = {**value, "start": later(start), "end": later(end)}
    return moved


def _status(schema: Schema, group: str) -> tuple[str, str] | None:
    for prop in schema.active:
        if prop.type is T.STATUS:
            for option in prop.config.get("options", []):
                if option.get("group") == group:
                    return prop.id, option["id"]
            return None
    return None


async def preview(session: AsyncSession, principal: Principal, found: RowAccess) -> DatabaseCarry:
    """What closing the row would carry over, and the rows that can take it."""
    tasks = await _task_databases(session, principal, found)
    if not tasks:
        return DatabaseCarry(available=False, open_tasks=0, next_title="", targets=[])
    count = 0
    for item in tasks:
        count += len(await _open_tasks(session, principal, found, item))
    reader = Reader(principal)
    database = await get_database(session, principal, found.database_id)
    done = _done_property(database.database)
    listed = await session.execute(
        select(Page.id, Page.title, DatabaseRow.values)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .where(
            Page.parent_id == found.database_id,
            Page.kind == PageKind.ROW,
            Page.trashed_at.is_(None),
            Page.id != found.id,
            reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
        )
        .order_by(Page.created_at.desc())
        .limit(200)
    )
    targets = [
        DatabaseCarryTarget(id=row_id, title=title)
        for row_id, title, values in listed
        if done is None or _Tasks(database, [], done).is_open(values)
    ]
    return DatabaseCarry(
        available=True,
        open_tasks=count,
        next_title=next_title(found.page.title),
        targets=targets[:50],
    )


async def close_and_carry(
    session: AsyncSession,
    principal: Principal,
    found: RowAccess,
    into_id: uuid.UUID | None,
    *,
    related: dict[uuid.UUID, int] | None = None,
) -> tuple[uuid.UUID, int]:
    """Close the row and link its open tasks to ``into_id``, or to a new row that follows it.

    Returns the row that took the tasks and how many it took. The rows written are noted in
    ``related`` when given, each with its version before the sprint closed.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    if into_id == found.id:
        raise invalid("Choose another row for the open tasks")
    tasks = await _task_databases(session, principal, found)
    if not tasks:
        raise invalid("No database with a status links to this row")
    projects = {found.page.project_id, *(item.database.page.project_id for item in tasks)}
    # Every project, then every database, then the rows: the order of all writes.
    await pages.lock_tree(session, *sorted(projects))
    found = await get_row(session, principal, found.id, Role.EDITOR)
    tasks = [
        item
        for item in await _task_databases(session, principal, found)
        if item.database.page.project_id in projects
    ]
    database = await get_database(session, principal, found.database_id, Role.EDITOR)
    if database.page.project_id not in projects:
        raise conflict("The database moved: try again")
    schema = Schema(database.database.properties)
    wanted = {database.id, *rows.two_way_targets(schema)}
    for item in tasks:
        wanted |= {
            item.database.id,
            *rows.two_way_targets(Schema(item.database.database.properties)),
        }
    await lock_databases(session, wanted, exclusive={database.id})

    closing = await rows.lock_row_snapshot(session, found.id)
    if related is not None:
        related.setdefault(found.id, closing.version)
    values = dict(closing.values)
    carried = [
        (item, row_id, linked)
        for item in tasks
        for row_id, linked in await _open_tasks(session, principal, found, item)
    ]
    if len(carried) > MAX_CARRIED:
        raise invalid(f"At most {MAX_CARRIED} open tasks are carried over at a time")

    running, closed = _status(schema, "in_progress"), _status(schema, "complete")
    if into_id is None:
        fresh = _next_dates(schema, values)
        if running is not None:
            fresh[running[0]] = running[1]
        into_id = await rows.create_row(
            session,
            principal,
            database,
            title=next_title(found.page.title),
            icon=found.page.icon,
            values=fresh,
            level_rank=found.page.level_rank,
        )
    else:
        target = await get_row(session, principal, into_id, Role.EDITOR)
        if target.database_id != database.id:
            raise invalid("The open tasks go to a row of the same database")
        if related is not None:
            related.setdefault(into_id, target.row.version)
        if running is not None:
            await rows.update_row(
                session, principal, target, values={running[0]: running[1]}, related=related
            )
    for item, row_id, linked in carried:
        task = await get_row(session, principal, row_id, Role.EDITOR)
        if related is not None:
            related.setdefault(row_id, task.row.version)
        old, new = str(found.id), str(into_id)
        moved = {
            prop.id: list(dict.fromkeys(new if link == old else link for link in linked[prop.id]))
            for prop in item.links
            if old in (linked.get(prop.id) or [])
        }
        readable = await rows.readable_references(
            session,
            Reader(principal),
            Schema(item.database.database.properties),
            [moved],
            project_id=task.page.project_id,
        )
        # Links the caller cannot see are kept by the update itself.
        await rows.update_row(
            session,
            principal,
            task,
            values={
                key: [link for link in value if link in readable] for key, value in moved.items()
            },
            related=related,
        )
    if closed is not None:
        fresh_row = await get_row(session, principal, found.id, Role.EDITOR)
        await rows.update_row(
            session, principal, fresh_row, values={closed[0]: closed[1]}, related=related
        )
    return into_id, len(carried)
