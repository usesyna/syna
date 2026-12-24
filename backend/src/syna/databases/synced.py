"""Databases filled from a source: the issues of GitHub or Jira, the files of Drive, the
events of a calendar, as rows.

The connections already bring those items into the memory of a project. A synced database
follows the items of one connection in its own project: each becomes a row, a change
updates it, and an item that goes away takes its row to the trash. The columns the source
fills (``Property.synced``) are read-only and rows are not added by hand; every other
column is the people's own, and a sync never touches it.

A row is read by whoever reads its database, so only what those people may read becomes
one: items of a private audience are left out, and so are those above the level of the
database. The sync works with the access of the person who set it up, checked each time.
"""

import uuid
from collections.abc import Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.auth.principal import principal_of_user
from syna.connections.models import Connection, ConnectionScope
from syna.databases import rows, service
from syna.databases.access import DatabaseAccess, get_database, get_row
from syna.databases.models import Database, DatabaseSource, DatabaseSourceRow
from syna.databases.properties import (
    MAX_OPTIONS,
    Property,
    PropertyType,
    Schema,
    clean_value,
    syncing,
    writing_synced,
)
from syna.databases.schemas import DatabaseSourceOut, SyncableSource, SyncedDatabaseCreate
from syna.errors import ApiError
from syna.memory.access import readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, ProjectAccess, Role

SYNC = "databases.sync_source"
# Rows written in one transaction, and in one job before it hands over to the next.
BATCH = 100
BATCHES_PER_JOB = 20
# A source with more than this keeps its latest items.
MAX_ROWS = 5_000

T = PropertyType
# The columns of a synced database: the names people see and their type.
COLUMNS: dict[str, tuple[str, str, PropertyType]] = {
    "state": ("State", "Stato", T.SELECT),
    "kind": ("Kind", "Tipo", T.SELECT),
    "priority": ("Priority", "Priorità", T.SELECT),
    "container": ("Where", "Dove", T.SELECT),
    "folder": ("Folder", "Cartella", T.TEXT),
    "when": ("When", "Quando", T.DATE),
    "place": ("Place", "Luogo", T.TEXT),
    "assignee": ("Assignee", "Assegnato a", T.TEXT),
    "labels": ("Labels", "Etichette", T.MULTI_SELECT),
    "author": ("Author", "Autore", T.TEXT),
    "created": ("Opened", "Aperto il", T.DATE),
    "updated": ("Updated in the source", "Aggiornato nella fonte", T.DATE),
    "link": ("Link", "Link", T.URL),
}
_TRACKER = (
    "state",
    "kind",
    "priority",
    "container",
    "assignee",
    "labels",
    "author",
    "created",
    "updated",
    "link",
)
_BY_CONNECTOR = {
    "github": tuple(name for name in _TRACKER if name != "priority"),
    "jira": _TRACKER,
    "linear": _TRACKER,
    "google_drive": ("kind", "folder", "author", "created", "updated", "link"),
    "google_calendar": ("when", "place", "container", "state", "author", "updated", "link"),
}
_DEFAULT = ("kind", "labels", "author", "created", "updated", "link")
_COLORS = ("green", "purple", "blue", "orange", "pink", "yellow", "brown", "red", "gray")


def _not_synced() -> ApiError:
    return ApiError(404, "database_source.not_found", "This database does not follow a source")


def _shown_name(principal: Principal, connection: Connection | None) -> str | None:
    if connection is None or (
        connection.scope is ConnectionScope.PERSONAL and connection.owner_id != principal.user_id
    ):
        return None
    return connection.name


def _items(
    principal: Principal,
    project_id: uuid.UUID,
    level_rank: int | None = None,
) -> Select[tuple[MemoryItem]]:
    """What may become a row: imported, open to the whole project, within the level."""
    stmt = readable_items(principal, project_id=project_id).where(
        MemoryItem.project_id == project_id,
        MemoryItem.kind == MemoryKind.SOURCE,
        MemoryItem.connection_id.is_not(None),
        MemoryItem.audience_id.is_(None),
        MemoryItem.trashed_at.is_(None),
    )
    return stmt if level_rank is None else stmt.where(MemoryItem.level_rank <= level_rank)


async def available(
    session: AsyncSession, principal: Principal, access: ProjectAccess
) -> list[SyncableSource]:
    """The connections with something in this project, by name."""
    counted = await session.execute(
        _items(principal, access.project_id)
        .with_only_columns(MemoryItem.connection_id, MemoryItem.item_type, func.count())
        .group_by(MemoryItem.connection_id, MemoryItem.item_type)
        .order_by(None)
    )
    types: dict[uuid.UUID, dict[str, int]] = {}
    for connection_id, item_type, count in counted:
        types.setdefault(connection_id, {})[item_type] = count
    found = await session.scalars(
        select(Connection).where(Connection.id.in_(types)).order_by(Connection.name, Connection.id)
    )
    return [
        SyncableSource(
            connection_id=connection.id,
            connector_key=connection.connector_key,
            name=_shown_name(principal, connection),
            item_types=dict(sorted(types[connection.id].items())),
        )
        for connection in found
    ]


async def create(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    payload: SyncedDatabaseCreate,
    *,
    language: str = "en",
) -> DatabaseAccess:
    """A database that follows the items of a connection. The rows come in the background."""
    permissions.ensure_role(access, Role.EDITOR)
    source = next(
        (
            candidate
            for candidate in await available(session, principal, access)
            if candidate.connection_id == payload.connection_id
        ),
        None,
    )
    if source is None:
        raise ApiError(
            404,
            "database_source.nothing_to_follow",
            "This source has nothing in the project that its people can read",
        )
    if unknown := sorted(set(payload.item_types) - source.item_types.keys()):
        raise ApiError(
            422,
            "database_source.unknown_type",
            f"Nothing of type {', '.join(unknown)} here. "
            f"This source has: {', '.join(source.item_types)}",
        )
    column = 1 if language == "it" else 0
    names = _BY_CONNECTOR.get(source.connector_key, _DEFAULT)
    found = await service.create_database(
        session,
        principal,
        access,
        title=payload.title,
        parent_id=payload.parent_id,
        properties=[
            {"name": COLUMNS[name][column], "type": COLUMNS[name][2].value} for name in names
        ],
    )
    database = await session.get_one(Database, found.id, populate_existing=True)
    schema = Schema(database.properties)
    for prop in schema.all:
        prop.synced = True
    database.properties = schema.dump()
    added = [prop for prop in schema.active if prop.type is not T.TITLE]
    session.add(
        DatabaseSource(
            id=found.id,
            connection_id=source.connection_id,
            project_id=access.project_id,
            connector_key=source.connector_key,
            item_types=sorted(set(payload.item_types)),
            fields={name: prop.id for name, prop in zip(names, added, strict=True)},
            actor_id=principal.user_id,
        )
    )
    await session.flush()
    await events.emit(
        session,
        "database.follow_source",
        workspace_id=access.workspace_id,
        target_type="database",
        target_id=found.id,
        metadata={
            "connection_id": source.connection_id,
            "connector": source.connector_key,
            "item_types": sorted(set(payload.item_types)),
        },
    )
    await enqueue(session, [found.id])
    return await get_database(session, principal, found.id)


async def enqueue(session: AsyncSession, database_ids: Sequence[uuid.UUID]) -> None:
    for database_id in database_ids:
        await jobs.enqueue(
            session, SYNC, database_id=database_id, idempotency_key=f"{SYNC}:{database_id}"
        )


async def followers(session: AsyncSession, connection_id: uuid.UUID | None) -> list[uuid.UUID]:
    """The databases that follow this connection, or any."""
    stmt = select(DatabaseSource.id)
    if connection_id is not None:
        stmt = stmt.where(DatabaseSource.connection_id == connection_id)
    return list(await session.scalars(stmt.order_by(DatabaseSource.id)))


async def describe(
    session: AsyncSession, principal: Principal, database_id: uuid.UUID
) -> DatabaseSourceOut | None:
    source = await session.get(DatabaseSource, database_id, populate_existing=True)
    if source is None:
        return None
    connection = await session.get(Connection, source.connection_id)
    return DatabaseSourceOut(
        connector_key=source.connector_key,
        name=_shown_name(principal, connection),
        item_types=source.item_types,
        synced_at=source.synced_at,
        problem="removed" if connection is None else source.problem,
        full=source.full,
    )


async def stop(session: AsyncSession, principal: Principal, database_id: uuid.UUID) -> None:
    """Leave the rows as they are, from now on ordinary rows of an ordinary database."""
    source = await session.scalar(
        select(DatabaseSource).where(DatabaseSource.id == database_id).with_for_update()
    )
    found = await get_database(session, principal, database_id, Role.EDITOR)
    if source is None:
        raise _not_synced()
    database, schema = await service.lock_schema(session, found)
    for prop in schema.all:
        prop.synced = False
    database.properties = schema.dump()
    database.schema_version += 1
    await session.execute(
        delete(DatabaseSourceRow).where(DatabaseSourceRow.database_id == database_id)
    )
    await session.delete(source)
    await session.flush()
    await events.emit(
        session,
        "database.unfollow_source",
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=database_id,
        metadata={"connection_id": source.connection_id},
    )


# --- What an item says ------------------------------------------------------


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _first(meta: Mapping[str, Any], *keys: str) -> str | None:
    return next((text for key in keys if (text := _text(meta.get(key)))), None)


def _day(moment: datetime | None) -> dict[str, Any] | None:
    return {"start": moment.isoformat()} if moment is not None else None


def _option_name(text: str | None) -> str | None:
    """As options are named: one line, without commas, of at most 100 characters."""
    return " ".join((text or "").replace(",", " ").split())[:100].strip() or None


def _title(item: MemoryItem) -> str:
    written = item.title or next(
        (line for line in item.body.splitlines() if line.strip()), item.external_id or ""
    )
    return " ".join(written.split())[:255].strip()


def _values(item: MemoryItem) -> dict[str, Any]:
    """The item by column, whatever the source calls each thing."""
    meta = item.meta or {}
    assignees = meta.get("assignees")
    if not isinstance(assignees, list):
        assignees = [meta.get("assignee")]
    people = [
        _first(person, "name", "displayName", "email")
        if isinstance(person, Mapping)
        else _text(person)
        for person in assignees
    ]
    when = None
    if start := _text(meta.get("start")):
        when = {"start": start, "end": _text(meta.get("end"))}
    return {
        "state": _option_name(_first(meta, "status", "state")),
        "kind": _option_name(_first(meta, "type") or item.item_type.replace("_", " ").capitalize()),
        "priority": _option_name(_first(meta, "priority")),
        "container": _option_name(_first(meta, "repository", "project", "team", "calendar")),
        "folder": _first(meta, "path"),
        "when": when,
        "place": _first(meta, "location"),
        "assignee": ", ".join(person for person in people if person) or None,
        "labels": list(
            dict.fromkeys(name for label in item.labels if (name := _option_name(label)))
        ),
        "author": _text(item.author_name),
        "created": _day(item.source_created_at),
        "updated": _day(item.source_updated_at),
        "link": item.url,
    }


def _columns(source: DatabaseSource, schema: Schema) -> dict[str, Property]:
    """The columns still there to fill: one deleted is left alone."""
    return {
        name: prop
        for name, property_id in source.fields.items()
        if name in COLUMNS
        and (prop := schema.get(property_id)) is not None
        and prop.type is COLUMNS[name][2]
    }


async def _add_options(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    columns: Mapping[str, Property],
    records: Sequence[Mapping[str, Any]],
) -> None:
    """Options for the states, kinds and labels met for the first time."""
    for name, prop in columns.items():
        if prop.type not in (T.SELECT, T.MULTI_SELECT):
            continue
        known = {option["name"].casefold() for option in prop.options}
        new: dict[str, str] = {}
        for record in records:
            value = record[name]
            for text in value if isinstance(value, list) else [value]:
                if text and text.casefold() not in known:
                    new.setdefault(text.casefold(), text)
        added = list(new.values())[: MAX_OPTIONS - len(prop.options)]
        if added:
            start = len(prop.options)
            await service.update_property(
                session,
                principal,
                found,
                prop.id,
                config={
                    **prop.config,
                    "options": [
                        *prop.options,
                        *(
                            {"name": text, "color": _COLORS[(start + index) % len(_COLORS)]}
                            for index, text in enumerate(added)
                        ),
                    ],
                },
            )


def _written(columns: Mapping[str, Property], record: Mapping[str, Any]) -> dict[str, Any]:
    """The cells of a row. A value the column cannot hold leaves it empty."""
    cells: dict[str, Any] = {}
    for name, prop in columns.items():
        value = record[name]
        if prop.type is T.MULTI_SELECT:
            known = {option["name"].casefold() for option in prop.options}
            value = [text for text in value if text.casefold() in known]
        cells[prop.id] = None
        with suppress(ApiError):
            clean_value(prop, value)
            cells[prop.id] = value
    return cells


# --- Following --------------------------------------------------------------


async def _locked(
    session: AsyncSession, database_id: uuid.UUID
) -> tuple[DatabaseSource, Principal, DatabaseAccess] | None:
    """The source, held by this sync until the next commit, as who set it up; None when
    there is nothing to do or it had to stop."""
    source = await session.scalar(
        select(DatabaseSource)
        .where(DatabaseSource.id == database_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if source is None:
        return None
    page = await session.get(Page, database_id, populate_existing=True)
    if page is None or page.trashed_at is not None:
        return None
    problem = None
    found = principal = None
    if page.project_id != source.project_id:
        problem = "moved"
    elif source.actor_id is None:
        problem = "access"
    else:
        principal = await principal_of_user(session, source.actor_id)
        try:
            found = await get_database(session, principal, database_id, Role.EDITOR)
        except ApiError:
            problem = "access"
    source.problem = problem
    if problem or found is None or principal is None:
        await session.commit()
        return None
    return source, principal, found


def _followed(
    source: DatabaseSource, principal: Principal, found: DatabaseAccess
) -> Select[tuple[MemoryItem]]:
    """The items the database holds now: the latest ones, where there are too many."""
    followed = _items(principal, source.project_id, found.page.level_rank).where(
        MemoryItem.connection_id == source.connection_id,
        MemoryItem.item_type.in_(source.item_types),
    )
    latest = (
        followed.with_only_columns(MemoryItem.id)
        .order_by(None)
        .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id)
        .limit(MAX_ROWS)
        .subquery()
    )
    return select(MemoryItem).join(latest, latest.c.id == MemoryItem.id)


async def _withdraw(
    session: AsyncSession, source: DatabaseSource, principal: Principal, found: DatabaseAccess
) -> int:
    """Move to the trash the rows whose item is gone, or is no longer for these readers."""
    followed = _followed(source, principal, found).with_only_columns(MemoryItem.id).order_by(None)
    gone = list(
        await session.scalars(
            select(DatabaseSourceRow)
            .where(
                DatabaseSourceRow.database_id == found.id,
                DatabaseSourceRow.withdrawn.is_(False),
                DatabaseSourceRow.item_id.not_in(followed),
            )
            .order_by(DatabaseSourceRow.id)
            .limit(BATCH)
        )
    )
    for link in gone:
        link.withdrawn = True
        row = await get_row(session, principal, link.id, Role.EDITOR, in_trash=None)
        if row.page.trashed_at is None:
            await rows.trash_row(session, row)
    return len(gone)


async def _bring(
    session: AsyncSession, source: DatabaseSource, principal: Principal, found: DatabaseAccess
) -> int:
    """Write the items that are new or changed since their row was last written."""
    link = DatabaseSourceRow
    pending = (
        await session.execute(
            _followed(source, principal, found)
            .outerjoin(link, and_(link.item_id == MemoryItem.id, link.database_id == found.id))
            .add_columns(link)
            .where(
                or_(
                    link.id.is_(None),
                    link.withdrawn,
                    link.item_seq.is_distinct_from(MemoryItem.change_seq),
                )
            )
            .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id)
            .limit(BATCH)
        )
    ).all()
    if not pending:
        return 0
    records = [_values(item) for item, _ in pending]
    await _add_options(
        session, principal, found, _columns(source, Schema(found.database.properties)), records
    )
    found = await get_database(session, principal, found.id, Role.EDITOR)
    columns = _columns(source, Schema(found.database.properties))
    new: list[tuple[MemoryItem, tuple[str, dict[str, Any]]]] = []
    for (item, row_link), record in zip(pending, records, strict=True):
        written = (_title(item), _written(columns, record))
        if row_link is None:
            new.append((item, written))
            continue
        row = await get_row(session, principal, row_link.id, Role.EDITOR, in_trash=None)
        if row_link.withdrawn and row.page.trashed_at is not None:
            await rows.restore_row(session, row)
            row = await get_row(session, principal, row_link.id, Role.EDITOR)
        row_link.withdrawn = False
        row_link.item_seq = item.change_seq
        if row.page.trashed_at is None:
            await rows.update_row(
                session, principal, row, title=written[0], values=written[1], shift=False
            )
    if new:
        # The latest item last: a table without a sort shows the oldest first, as others do.
        new.reverse()
        ids = await rows.create_rows(
            session, principal, found, [written for _, written in new], defer_mirror=True
        )
        session.add_all(
            DatabaseSourceRow(
                id=row_id, database_id=found.id, item_id=item.id, item_seq=item.change_seq
            )
            for row_id, (item, _) in zip(ids, new, strict=True)
        )
    await session.flush()
    return len(pending)


async def sync(session: AsyncSession, database_id: uuid.UUID) -> bool:
    """Bring a database up to its source; returns whether more is left for another job."""
    with writing_synced():
        for _ in range(BATCHES_PER_JOB):
            locked = await _locked(session, database_id)
            if locked is None:
                return False
            source, principal, found = locked
            done = await _withdraw(session, source, principal, found)
            done += await _bring(session, source, principal, found)
            if not done:
                held = await session.scalar(
                    select(func.count()).where(
                        DatabaseSourceRow.database_id == database_id,
                        DatabaseSourceRow.withdrawn.is_(False),
                    )
                )
                source.full = (held or 0) >= MAX_ROWS
                source.synced_at = datetime.now(UTC)
                await session.commit()
                return False
            await session.commit()
    return True


# --- What people do to the rows ---------------------------------------------


async def _follows(session: AsyncSession, row_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            select(
                select(DatabaseSource.id)
                .join(Page, Page.parent_id == DatabaseSource.id)
                .where(Page.id == row_id, Page.kind == PageKind.ROW)
                .exists()
            )
        )
    )


async def _on_page_change(session: AsyncSession, event: events.Event) -> None:
    """A row is a page too: its title and its place in the trash are the source's, whatever
    the request that changes them."""
    if syncing() or event.target_id is None:
        return
    if await _follows(session, uuid.UUID(str(event.target_id))):
        raise ApiError(
            409,
            "database.synced_rows",
            "This row comes from the source its database follows: change it there",
        )


async def _on_property_restored(session: AsyncSession, event: events.Event) -> None:
    """A column brought back missed what changed meanwhile: write every row again."""
    database_id = uuid.UUID(str(event.target_id))
    changed = await session.execute(
        update(DatabaseSourceRow)
        .where(DatabaseSourceRow.database_id == database_id)
        .values(item_seq=None)
        .execution_options(synchronize_session=False)
    )
    if changed.rowcount:
        await enqueue(session, [database_id])


events.subscribe(_on_page_change, actions=["page.rename", "page.trash"])
events.subscribe(_on_property_restored, actions=["database_property.restore"])
