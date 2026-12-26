"""Databases filled from a source: the issues of GitHub or Jira, the files of Drive, the
events of a calendar, as rows.

The connections already bring those items into the memory of a project. A synced database
follows the items of one connection in its own project: each becomes a row, a change
updates it, and an item that goes away takes its row to the trash. The columns the source
fills (``Property.synced``) are read-only and rows are not added by hand; every other
column is the people's own, and a sync never touches it.

A row is read by whoever reads its database, so only what those people may read becomes
one: items of a private audience are left out, and so are those above the level of the
database. The sync works with the access of the person who set it up, checked each time;
taking away what its readers may no longer read does not wait for that person: an owner of
the workspace does it when they cannot.

Locks come in the order of the row services: the project, the databases, then the source
and the rows.
"""

import uuid
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import ColumnElement, Select, and_, delete, false, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.connections.models import Connection, ConnectionScope
from syna.databases import rows, service
from syna.databases.access import DatabaseAccess, RowAccess, conflict, get_database, get_row
from syna.databases.models import (
    Database,
    DatabaseRow,
    DatabaseSource,
    DatabaseSourceRow,
    DatabaseView,
)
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
from syna.db import matches_ids
from syna.errors import ApiError
from syna.memory.access import readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, ProjectAccess, Role
from syna.workspaces.models import Project, WorkspaceMember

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
    "youtrack": _TRACKER,
    "google_drive": ("kind", "folder", "author", "created", "updated", "link"),
    "google_calendar": ("when", "place", "container", "state", "author", "updated", "link"),
}
# What a source can bring, also while it has none of it yet: an empty repository, a setting
# still off.
_TYPES = {
    "github": ("issue", "pull_request", "comment", "document"),
    "jira": ("issue", "comment"),
    "linear": ("issue", "comment"),
    "youtrack": ("issue", "comment"),
}
_DEFAULT = ("kind", "labels", "author", "created", "updated", "link")
_WITH_OPTIONS = (T.SELECT, T.MULTI_SELECT)
_COLORS = ("green", "purple", "blue", "orange", "pink", "yellow", "brown", "red", "gray")


def _not_synced() -> ApiError:
    return ApiError(404, "database_source.not_found", "This database does not follow a source")


def _shown_name(principal: Principal, connection: Connection | None) -> str | None:
    if connection is None or (
        connection.scope is ConnectionScope.PERSONAL and connection.owner_id != principal.user_id
    ):
        return None
    return connection.name


def _open(project_id: uuid.UUID, level_rank: int | None = None) -> ColumnElement[bool]:
    """Imported, open to the whole project, within the level: what may be in a row."""
    return and_(
        MemoryItem.project_id == project_id,
        MemoryItem.kind == MemoryKind.SOURCE,
        MemoryItem.audience_id.is_(None),
        MemoryItem.trashed_at.is_(None),
        *([] if level_rank is None else [MemoryItem.level_rank <= level_rank]),
    )


def _items(principal: Principal, project_id: uuid.UUID) -> Select[tuple[MemoryItem]]:
    return readable_items(principal, project_id=project_id).where(
        _open(project_id), MemoryItem.connection_id.is_not(None)
    )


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
            item_types=dict(
                sorted(
                    {
                        **dict.fromkeys(_TYPES.get(connection.connector_key, ()), 0),
                        **types[connection.id],
                    }.items()
                )
            ),
            level_rank=connection.level_rank
            if connection.level_rank is not None and connection.level_rank <= access.clearance_rank
            else None,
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
            f"This source can bring: {', '.join(source.item_types)}",
        )
    # What a source brings has its level: in a more open database none of it could be shown.
    if payload.parent_id is None:
        level_rank = (await session.get_one(Project, access.project_id)).default_level_rank
    else:
        parent = await pages.get_page(session, principal, payload.parent_id)
        level_rank = parent.page.level_rank
    level_rank = max(level_rank, source.level_rank or 0)
    column = 1 if language == "it" else 0
    names = _BY_CONNECTOR.get(source.connector_key, _DEFAULT)
    found = await service.create_database(
        session,
        principal,
        access,
        title=payload.title,
        parent_id=payload.parent_id,
        level_rank=level_rank,
        properties=[
            {"name": COLUMNS[name][column], "type": COLUMNS[name][2].value} for name in names
        ],
    )
    database = await session.get_one(Database, found.id, populate_existing=True)
    schema = Schema(database.properties)
    for prop in schema.all:
        prop.synced = True
        if language == "it" and prop.type is T.TITLE:
            prop.name = "Nome"
    database.properties = schema.dump()
    if language == "it":
        await session.execute(
            update(DatabaseView).where(DatabaseView.database_id == found.id).values(name="Tabella")
        )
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
    page = await session.get_one(Page, database_id)
    above = await session.scalar(
        _items(principal, source.project_id)
        .where(
            MemoryItem.connection_id == source.connection_id,
            MemoryItem.item_type.in_(source.item_types),
            MemoryItem.level_rank > page.level_rank,
        )
        .with_only_columns(func.count())
        .order_by(None)
    )
    return DatabaseSourceOut(
        connector_key=source.connector_key,
        name=_shown_name(principal, connection),
        item_types=source.item_types,
        synced_at=source.synced_at,
        problem="removed" if connection is None else source.problem,
        full=source.full,
        above_level=above or 0,
    )


async def stop(session: AsyncSession, principal: Principal, database_id: uuid.UUID) -> None:
    """Leave the rows as they are, from now on ordinary rows of an ordinary database.

    What its readers may no longer read goes first, even when no sync had the time to."""
    found = await get_database(session, principal, database_id, Role.EDITOR)
    held = await _hold(session, database_id)
    if held is None:
        raise _not_synced()
    found = await get_database(session, principal, database_id, Role.EDITOR)
    with writing_synced():
        while await _withdraw(session, held):
            pass
    database, schema = await service.lock_schema(session, found)
    for prop in schema.all:
        prop.synced = False
    database.properties = schema.dump()
    database.schema_version += 1
    connection_id = held.source.connection_id
    await session.execute(
        delete(DatabaseSourceRow).where(DatabaseSourceRow.database_id == database_id)
    )
    await session.delete(held.source)
    await session.flush()
    await events.emit(
        session,
        "database.unfollow_source",
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=database_id,
        metadata={"connection_id": connection_id},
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
        # A pull request that was merged is "closed" to its source: say which of the two.
        "state": "merged" if meta.get("merged") else _option_name(_first(meta, "status", "state")),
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


async def _set_options(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    prop: Property,
    options: list[dict[str, Any]],
) -> None:
    config = {**prop.config, "options": options}
    await service.update_property(session, principal, found, prop.id, config=config)


async def _used_options(
    session: AsyncSession, database_id: uuid.UUID, prop: Property, among: set[str]
) -> set[str]:
    """Those of ``among`` that a row holds, in the trash or not."""
    held = await session.scalars(
        select(DatabaseRow.values[prop.id])
        .join(Page, Page.id == DatabaseRow.id)
        .where(Page.parent_id == database_id, DatabaseRow.values.has_key(prop.id))
    )
    used: set[str] = set()
    for value in held:
        used.update(among.intersection(value if isinstance(value, list) else [value]))
    return used


async def _add_options(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    columns: Mapping[str, Property],
    records: Sequence[Mapping[str, Any]],
) -> None:
    """Options for the states, kinds and labels met for the first time. In a column that
    is full, those no row holds any more make room."""
    for name, prop in columns.items():
        if prop.type not in _WITH_OPTIONS:
            continue
        options = list(prop.options)
        known = {option["name"].casefold() for option in options}
        needed: dict[str, str] = {}
        for record in records:
            value = record[name]
            for text in value if isinstance(value, list) else [value]:
                if text:
                    needed.setdefault(text.casefold(), text)
        new = [text for folded, text in needed.items() if folded not in known]
        if not new:
            continue
        if len(options) + len(new) > MAX_OPTIONS:
            used = await _used_options(session, found.id, prop, {item["id"] for item in options})
            options = [
                item for item in options if item["id"] in used or item["name"].casefold() in needed
            ]
        start = len(options)
        await _set_options(
            session,
            principal,
            found,
            prop,
            [
                *options,
                *(
                    {"name": text, "color": _COLORS[(start + index) % len(_COLORS)]}
                    for index, text in enumerate(new[: MAX_OPTIONS - start])
                ),
            ],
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


@dataclass(slots=True)
class _Held:
    """A synced database whose locks this transaction holds."""

    source: DatabaseSource
    # As an owner of the workspace, who reads and edits all of it.
    keeper: Principal
    found: DatabaseAccess
    # Who set it up, while they can edit it.
    actor: Principal | None


async def _keeper(session: AsyncSession, workspace_id: uuid.UUID) -> Principal | None:
    user_id = await session.scalar(
        select(WorkspaceMember.user_id)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.role == Role.OWNER,
            User.is_active,
        )
        .order_by(WorkspaceMember.created_at, WorkspaceMember.id)
        .limit(1)
    )
    return None if user_id is None else await principal_of_user(session, user_id)


async def _hold(session: AsyncSession, database_id: uuid.UUID) -> _Held | None:
    """Take the locks, then read what they protect; None when it follows nothing."""
    project_id = await session.scalar(
        select(Page.project_id)
        .join(DatabaseSource, DatabaseSource.id == Page.id)
        .where(Page.id == database_id)
    )
    if project_id is None:
        return None
    await pages.lock_tree(session, project_id)
    page = await session.get(Page, database_id, populate_existing=True)
    if page is None:
        return None
    if page.project_id != project_id:
        raise conflict("The database moved: try again")
    await rows.lock_with_partners(session, database_id, exclusive=True)
    source = await session.scalar(
        select(DatabaseSource)
        .where(DatabaseSource.id == database_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    keeper = await _keeper(session, page.workspace_id)
    if source is None or keeper is None:
        return None
    actor = None
    if source.actor_id is not None:
        candidate = await principal_of_user(session, source.actor_id)
        with suppress(HTTPException):
            await get_database(session, candidate, database_id, Role.EDITOR, in_trash=None)
            actor = candidate
    found = await get_database(session, keeper, database_id, Role.EDITOR, in_trash=None)
    return _Held(source, keeper, found, actor)


async def _row(session: AsyncSession, held: _Held, row_id: uuid.UUID) -> RowAccess:
    """The row as who set the database up, or as the keeper when it was closed to them."""
    if held.actor is not None:
        with suppress(HTTPException):
            return await get_row(session, held.actor, row_id, Role.EDITOR, in_trash=None)
    return await get_row(session, held.keeper, row_id, Role.EDITOR, in_trash=None)


def _latest(held: _Held, principal: Principal) -> Select[tuple[uuid.UUID]]:
    """The items the database holds: the latest ones, where there are too many."""
    return (
        _items(principal, held.source.project_id)
        .where(
            _open(held.source.project_id, held.found.page.level_rank),
            MemoryItem.connection_id == held.source.connection_id,
            MemoryItem.item_type.in_(held.source.item_types),
        )
        .with_only_columns(MemoryItem.id)
        .order_by(None)
        .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id)
        .limit(MAX_ROWS)
    )


async def _withdraw(session: AsyncSession, held: _Held) -> int:
    """Move to the trash the rows whose item is gone, or is no longer for these readers.

    The row keeps only what people wrote in their own columns: they read the trash too, and
    the item can be closed to them later. What it says is written again if it comes back."""
    link, found = DatabaseSourceRow, held.found
    allowed = select(MemoryItem.id).where(_open(held.source.project_id, found.page.level_rank))
    outside = link.item_id.not_in(allowed)
    if held.source.problem is None and held.actor is not None:
        latest = _latest(held, held.actor).subquery()
        outside = or_(outside, link.item_id.not_in(select(latest.c.id)))
    gone = list(
        await session.scalars(
            select(link)
            .where(link.database_id == found.id, link.withdrawn.is_(False), outside)
            .order_by(link.id)
            .limit(BATCH)
        )
    )
    if not gone:
        return 0
    mine = [prop for prop in Schema(found.database.properties).all if prop.synced]
    dropped: dict[str, set[str]] = {}
    for entry in gone:
        entry.withdrawn, entry.item_seq = True, None
        row = await _row(session, held, entry.id)
        if row.page.trashed_at is not None:
            await rows.restore_row(session, row)
            row = await _row(session, held, entry.id)
        values = row.row.values if row.row is not None else {}
        for prop in mine:
            if prop.type in _WITH_OPTIONS and (value := values.get(prop.id)):
                dropped.setdefault(prop.id, set()).update(
                    value if isinstance(value, list) else [value]
                )
        shown = {
            prop.id: None for prop in mine if prop.deleted_at is None and prop.type is not T.TITLE
        }
        await rows.update_row(session, row.principal, row, title="", values=shown, shift=False)
        row = await _row(session, held, entry.id)
        if row.row is not None:
            # Those of a deleted column too: it can be restored.
            theirs = {prop.id for prop in mine}
            row.row.values = {
                key: value for key, value in row.row.values.items() if key not in theirs
            }
            await session.flush()
        await rows.trash_row(session, row)
    await _forget_options(session, held, dropped)
    return len(gone)


async def _forget_options(
    session: AsyncSession, held: _Held, dropped: Mapping[str, set[str]]
) -> None:
    """The names only withdrawn rows used are kept from the readers of the schema too."""
    for property_id, options in dropped.items():
        found = await get_database(session, held.keeper, held.found.id, Role.EDITOR, in_trash=None)
        schema = Schema(found.database.properties)
        prop = schema.get(property_id, deleted=True)
        if prop is None:
            continue
        unused = options - await _used_options(session, found.id, prop, options)
        if not unused:
            continue
        left = [option for option in prop.options if option["id"] not in unused]
        if prop.deleted_at is None:
            await _set_options(session, held.keeper, found, prop, left)
        else:
            prop.config = {**prop.config, "options": left}
            found.database.properties = schema.dump()
            found.database.schema_version += 1
            await session.flush()


async def _withdraw_now(session: AsyncSession, databases: Select[tuple[uuid.UUID]]) -> None:
    """In the transaction that opens the databases to more people, who find it done."""
    for database_id in list(await session.scalars(databases.order_by(DatabaseSource.id))):
        held = await _hold(session, database_id)
        if held is None or held.found.page.trashed_at is not None:
            continue
        with writing_synced():
            while await _withdraw(session, held):
                pass


def _merged_shown_closed(held: _Held) -> ColumnElement[bool]:
    """A merged pull request whose row still says closed, as rows were written before the two
    were told apart: its item has not changed, and it is written again once."""
    state = _columns(held.source, Schema(held.found.database.properties)).get("state")
    closed = state and next(
        (option["id"] for option in state.options if option["name"].casefold() == "closed"), None
    )
    if not closed:
        return false()
    return and_(
        MemoryItem.meta.contains({"merged": True}),
        select(DatabaseRow.id)
        .where(
            DatabaseRow.id == DatabaseSourceRow.id, DatabaseRow.values[state.id].astext == closed
        )
        .exists(),
    )


async def _bring(session: AsyncSession, held: _Held, principal: Principal) -> int:
    """Write the items that are new or changed since their row was last written."""
    link, database_id = DatabaseSourceRow, held.found.id
    latest = _latest(held, principal).subquery()
    pending = (
        await session.execute(
            select(MemoryItem, link)
            .join(latest, latest.c.id == MemoryItem.id)
            .outerjoin(link, and_(link.item_id == MemoryItem.id, link.database_id == database_id))
            .outerjoin(Page, Page.id == link.id)
            .where(
                or_(
                    link.id.is_(None),
                    link.withdrawn,
                    # One in the trash for another reason is written once it is back.
                    and_(
                        Page.trashed_at.is_(None),
                        or_(
                            link.item_seq.is_distinct_from(MemoryItem.change_seq),
                            _merged_shown_closed(held),
                        ),
                    ),
                )
            )
            # The oldest first, as rows are added: a table without a sort ends with the latest.
            .order_by(MemoryItem.occurred_at, MemoryItem.id)
            .limit(BATCH)
        )
    ).all()
    if not pending:
        return 0
    records = [_values(item) for item, _ in pending]
    found = await get_database(session, principal, database_id, Role.EDITOR)
    await _add_options(
        session, principal, found, _columns(held.source, Schema(found.database.properties)), records
    )
    found = await get_database(session, principal, database_id, Role.EDITOR)
    columns = _columns(held.source, Schema(found.database.properties))
    new: list[tuple[MemoryItem, tuple[str, dict[str, Any]]]] = []
    for (item, entry), record in zip(pending, records, strict=True):
        written = (_title(item), _written(columns, record))
        if entry is None:
            new.append((item, written))
            continue
        row = await _row(session, held, entry.id)
        if row.page.trashed_at is not None:
            await rows.restore_row(session, row)
            row = await _row(session, held, entry.id)
        entry.withdrawn, entry.item_seq = False, item.change_seq
        await rows.update_row(
            session, row.principal, row, title=written[0], values=written[1], shift=False
        )
    if new:
        ids = await rows.create_rows(
            session, principal, found, [written for _, written in new], defer_mirror=True
        )
        session.add_all(
            DatabaseSourceRow(
                id=row_id, database_id=database_id, item_id=item.id, item_seq=item.change_seq
            )
            for row_id, (item, _) in zip(ids, new, strict=True)
        )
    await session.flush()
    return len(pending)


async def _problem(session: AsyncSession, held: _Held) -> str | None:
    if held.found.page.project_id != held.source.project_id:
        return "moved"
    if await session.get(Connection, held.source.connection_id) is None:
        return "removed"
    return "access" if held.actor is None else None


async def sync(session: AsyncSession, database_id: uuid.UUID) -> bool:
    """Bring a database up to its source; returns whether more is left for another job."""
    with writing_synced():
        for _ in range(BATCHES_PER_JOB):
            held = await _hold(session, database_id)
            if held is None or held.found.page.trashed_at is not None:
                return False
            source = held.source
            source.problem = await _problem(session, held)
            done = await _withdraw(session, held)
            if source.problem is None and held.actor is not None:
                done += await _bring(session, held, held.actor)
            if not done:
                if source.problem is None:
                    count = await session.scalar(
                        select(func.count()).where(
                            DatabaseSourceRow.database_id == database_id,
                            DatabaseSourceRow.withdrawn.is_(False),
                        )
                    )
                    source.full = (count or 0) >= MAX_ROWS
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


def _from_source() -> ApiError:
    return ApiError(
        409,
        "database.synced_rows",
        "This row comes from the source its database follows: change it there",
    )


async def _on_page_change(session: AsyncSession, event: events.Event) -> None:
    """A row is a page too: its title and its place in the trash are the source's, whatever
    the request that changes them."""
    if syncing() or event.target_id is None:
        return
    if await _follows(session, uuid.UUID(str(event.target_id))):
        raise _from_source()


async def _on_page_restored(session: AsyncSession, event: events.Event) -> None:
    """A row the source took away comes back with its item only, and a database without what
    was closed to its readers while it was in the trash."""
    if syncing():
        return
    restored = [uuid.UUID(str(item)) for item in event.payload["page_ids"]]
    withdrawn = select(DatabaseSourceRow.id).where(
        matches_ids(DatabaseSourceRow.id, restored), DatabaseSourceRow.withdrawn
    )
    if await session.scalar(withdrawn.limit(1)) is not None:
        raise _from_source()
    databases = select(DatabaseSource.id).where(matches_ids(DatabaseSource.id, restored))
    await _withdraw_now(session, databases)
    await enqueue(session, list(await session.scalars(databases)))


async def _on_page_moved(session: AsyncSession, event: events.Event) -> None:
    """The people of another project were never meant to read what was imported here."""
    place = select(Page.project_id).where(Page.id == uuid.UUID(str(event.target_id)))
    moved = await session.scalar(
        select(DatabaseSource.id)
        .join(Page, Page.id == DatabaseSource.id)
        .where(
            Page.project_id == place.scalar_subquery(),
            Page.project_id != DatabaseSource.project_id,
        )
        .limit(1)
    )
    if moved is not None:
        raise ApiError(
            409,
            "database.synced_move",
            "A database that follows a source stays in its project: stop following it first",
        )


async def _on_page_level(session: AsyncSession, event: events.Event) -> None:
    """A lowered database is read by more people: what is not for them goes first."""
    if event.target_id is None:
        return
    page_id = uuid.UUID(str(event.target_id))
    databases = select(DatabaseSource.id).where(DatabaseSource.id == page_id)
    if event.metadata.get("to", 0) < event.metadata.get("from", 0):
        await _withdraw_now(session, databases)
    await enqueue(session, list(await session.scalars(databases)))


async def _on_item_change(session: AsyncSession, event: events.Event) -> None:
    if event.target_id is None:
        return
    await enqueue(
        session,
        list(
            await session.scalars(
                select(DatabaseSourceRow.database_id).where(
                    DatabaseSourceRow.item_id == uuid.UUID(str(event.target_id))
                )
            )
        ),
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
events.subscribe(_on_page_restored, actions=["page.restore"])
events.subscribe(_on_page_moved, actions=["page.move"])
events.subscribe(_on_page_level, actions=["page.change_level"])
events.subscribe(
    _on_item_change,
    actions=[
        "memory_item.raise_level",
        "memory_item.change_audience",
        "memory_item.move",
        "memory_item.trash",
        "memory_item.purge",
    ],
)
events.subscribe(_on_property_restored, actions=["database_property.restore"])
