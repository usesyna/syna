"""Rows: values, order, duplication, the trash, bulk changes, templates and plain text.

A row is a page of kind ``row`` under its database page, so creating,
trashing, restoring and purging it goes through ``syna.pages.service``: it
takes the level of the database (or a higher one), its body is a page document
with revisions, and trashing the database trashes its rows.

Writing values
--------------
* Every update checks the version the caller read (``base_version``) against
  ``database_rows.version`` under a row lock: a stale write is refused with 409.
* A relation or files cell may hold rows or files the caller cannot read. They
  are never shown to the caller, and an update keeps them: the caller replaces
  only what it can see.
* A two-way relation is kept consistent on both sides in the same transaction.
* ``database_row.update`` carries the changed values in its payload, enough
  for a realtime channel to broadcast the change.
* Every change first takes the lock of the page service on the content of the
  row (or of the database, for bulk changes) and checks the caller's access
  again against the row as it is then: a level change, move or trash that
  committed while the request waited is seen, and none can start before the
  transaction ends.
* Live updates: every created, changed, reordered, trashed or restored row publishes a
  durable event on the realtime stream (``database_row.created``, ``.updated``,
  ``.moved``, ``.trashed``, ``.restored``: ``{database_id, row_id, version}``, no title and
  no value), and a batch of new rows one ``database_rows.created``
  (``{database_id, count}``, or ``database_rows.changed`` with no count past
  ``limits.DATABASE_ROWS_EVENT_MAX`` rows: load the view again). They name their
  rows and are delivered, live, queued or replayed, to who reads every one of
  them at that moment, and published as the last step of the change, in its
  transaction. A person who cannot read a row never learns that it exists or changed.
* Values are checked against the schema read under a share lock on the
  database (``load_database(for_share=True)``), taken after that lock and
  before the rows: a type change, which locks the database for update, never
  runs between the check and the write. The databases a two-way relation
  writes into are locked with it, in one order (``lock_databases``), so a
  write and a change of the other side's schema never wait on each other.
"""

import itertools
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from math import inf, isfinite, nextafter
from types import MappingProxyType
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    and_,
    cast,
    exists,
    func,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, events, limits, permissions, realtime
from syna.audiences.service import list_audience_members
from syna.auth.models import User
from syna.databases import formula, invited, row_access, shifting, status_rules
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    RowAccess,
    conflict,
    get_database,
    get_row,
    load_database,
    lock_databases,
    not_found,
)
from syna.databases.compute import (
    TOO_LARGE,
    Computer,
    Used,
    _uuids,
    fitting_value,
    row_from,
    rows_select,
)
from syna.databases.models import (
    Database,
    DatabaseRow,
    DatabaseRowChange,
    DatabaseTemplate,
    DatabaseView,
)
from syna.databases.properties import (
    AUTOMATIC,
    COMPUTED,
    MAX_LIST,
    REFERENCE_TYPES,
    TITLE_ID,
    Property,
    PropertyType,
    Schema,
    clean_value,
    ensure_adds_rows,
    ensure_own,
    fits,
    invalid,
    is_empty,
    mention_key,
    mentioned_users,
)
from syna.databases.query import row_json
from syna.databases.schemas import (
    DatabaseRowDetail,
    DatabaseRowMove,
    DatabaseRowRevision,
    DatabaseStatusMove,
)
from syna.databases.status_rules import Moves, RowChange
from syna.db import matches_ids
from syna.errors import ApiError
from syna.memory.models import WHITEBOARD_SOURCE_TYPE, MemoryItem, MemoryKind
from syna.pages import branch_history, dependencies, document
from syna.pages import mirror as page_mirror
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.pages.service import PageAccess
from syna.permissions import Principal, ProjectAccess
from syna.storage.models import Attachment
from syna.workspaces import hold, people
from syna.workspaces.models import Role, WorkspaceMember

T = PropertyType
MAX_BULK = 500
# A refused undo or redo receipt of a trash or restore, apart from the other conflicts.
HISTORY_CHANGED = "database_row.history_changed"
# Ids sent to the database in one statement when checking references.
REFERENCE_CHUNK = 5_000
_UNSET: Any = object()
# Keep absent anchors the same size as physical row IDs in encrypted receipts.


# --- Values -----------------------------------------------------------------


def clean_input(
    schema: Schema, raw: Mapping[str, Any], *, skip_unknown: bool = False, stored: bool = False
) -> tuple[dict[str, Any], str | None]:
    """Values written by a client, keyed by property id (or exact name), and the title if any.
    With ``stored``, values already stored (see :func:`clean_value`)."""
    cleaned: dict[str, Any] = {}
    title = None
    for key, value in raw.items():
        prop = schema.get(key) or schema.by_name(key)
        if prop is None:
            if skip_unknown:
                continue
            raise invalid(f"Unknown property {key!r}")
        ensure_own(prop)
        if prop.type is T.TITLE:
            title = clean_value(prop, value) if value is not None else ""
        else:
            cleaned[prop.id] = clean_value(prop, value, stored=stored)
    return cleaned, title


def person_reference_ids(workspace_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    """User IDs accepted by person properties, including suspended members."""
    return select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)


async def check_references(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    schema: Schema,
    cleaned: dict[str, Any],
    *,
    project_id: uuid.UUID,
    held: Mapping[str, Any] | None = None,
) -> None:
    """People must be members of the workspace or invited to it; files and related rows
    readable by the caller, and pages standalone pages of the project of the database
    (``project_id``) it can read.
    A person the same property has in ``held``, the values this write starts from, stays also
    once they left the workspace. An invitation accepted meanwhile is replaced, in
    ``cleaned``, by the account that accepted it."""
    await check_all_references(
        session,
        principal,
        workspace_id,
        schema,
        [cleaned],
        project_id=project_id,
        held=held or {},
    )


async def check_all_references(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    schema: Schema,
    cleaned_rows: Sequence[dict[str, Any]],
    *,
    project_id: uuid.UUID,
    held: Mapping[str, Any] = MappingProxyType({}),
) -> None:
    """:func:`check_references` for the values of many rows, in one query per property."""
    reader = Reader(principal)
    wanted: dict[str, set[uuid.UUID]] = {}
    people: set[uuid.UUID] = set()
    named: set[uuid.UUID] = set()
    assigned: dict[str, set[uuid.UUID]] = {}
    for cleaned in cleaned_rows:
        for property_id, value in cleaned.items():
            prop = schema.get(property_id)
            if prop is None or not value or prop.type not in (T.PERSON, *REFERENCE_TYPES):
                continue
            if prop.type is T.MENTION:
                people.update({*mentioned_users(value)} - {*mentioned_users(held.get(prop.id))})
                named.update(_uuids(value))
                continue
            kept = _ids(held.get(prop.id)) if prop.type is T.PERSON else []
            if prop.type is T.PERSON:
                assigned.setdefault(property_id, set()).update(uuid.UUID(item) for item in value)
            wanted.setdefault(property_id, set()).update(
                uuid.UUID(item) for item in value if item not in kept
            )
    await _check_mentions(session, reader, workspace_id, people, named)
    for property_id, ids in wanted.items():
        prop = schema.require(property_id)
        found: set[uuid.UUID] = set()
        ordered = sorted(assigned.get(property_id, ids))
        for start in range(0, len(ordered), REFERENCE_CHUNK):
            chunk = ordered[start : start + REFERENCE_CHUNK]
            if prop.type is T.PERSON:
                statement = person_reference_ids(workspace_id).where(
                    WorkspaceMember.user_id.in_(chunk)
                )
            elif prop.type is T.FILES:
                statement = select(Attachment.id).where(
                    Attachment.id.in_(chunk),
                    Attachment.workspace_id == workspace_id,
                    Attachment.trashed_at.is_(None),
                    reader.can_read(
                        Attachment.project_id, Attachment.level_rank, Attachment.audience_id
                    ),
                )
            elif prop.type is T.PAGE:
                statement = select(Page.id).where(
                    Page.id.in_(chunk),
                    Page.kind == PageKind.DOC,
                    Page.project_id == project_id,
                    Page.trashed_at.is_(None),
                    reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
                )
            else:
                statement = select(Page.id).where(
                    Page.id.in_(chunk),
                    Page.kind == PageKind.ROW,
                    Page.parent_id == uuid.UUID(prop.config["database_id"]),
                    Page.trashed_at.is_(None),
                    reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
                )
            found.update(await session.scalars(statement))
        if others := assigned.get(property_id, set()) - found:
            waiting, joined = await invited.settle(session, workspace_id, others)
            found |= waiting | joined.keys()
            if joined:
                renamed = {str(old): str(new) for old, new in joined.items()}
                for cleaned in cleaned_rows:
                    if cleaned.get(property_id):
                        cleaned[property_id] = invited.renamed(cleaned[property_id], renamed)
        if ids - found:
            what = {
                T.PERSON: "a person who is neither a member of this workspace nor invited to it",
                T.FILES: "a file that was not found",
                T.RELATION: "a related row that was not found",
                T.PAGE: "a page of this project that was not found",
            }[prop.type]
            raise invalid(f"{prop.name}: {what}")


async def _check_mentions(
    session: AsyncSession,
    reader: Reader,
    workspace_id: uuid.UUID,
    people: set[uuid.UUID],
    named: set[uuid.UUID],
) -> None:
    """A mention names a member of the workspace, or a page, a row or a database of it that the
    caller reads, in any project."""
    for batch in itertools.batched(sorted(people), REFERENCE_CHUNK):
        found = await session.scalars(
            person_reference_ids(workspace_id).where(WorkspaceMember.user_id.in_(batch))
        )
        if set(batch) - set(found):
            raise invalid("A mention names a person who is not a member of this workspace")
    for batch in itertools.batched(sorted(named), REFERENCE_CHUNK):
        found = await session.scalars(
            select(Page.id).where(
                Page.id.in_(batch), Page.workspace_id == workspace_id, _readable_page(reader)
            )
        )
        if set(batch) - set(found):
            raise invalid("A mention names a page, a row or a database that was not found")


def _readable_page(reader: Reader) -> ColumnElement[bool]:
    return and_(
        Page.trashed_at.is_(None),
        reader.page_visible(Page.id, Page.project_id, Page.level_rank, Page.audience_id),
    )


async def linkable_pages(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    search: str,
    limit: int,
    *,
    ids: Sequence[uuid.UUID] | None = None,
) -> list[Page]:
    """Standalone pages of the project of the database that the caller reads, for the picker
    of a page property: titles containing ``search``, those starting with it first, then the
    most recently changed; or, with ``ids``, the ones among them."""
    needle = search.strip()
    statement = select(Page).where(
        Page.project_id == found.page.project_id,
        Page.kind == PageKind.DOC,
        Page.trashed_at.is_(None),
        Reader(principal).can_read(Page.project_id, Page.level_rank, Page.audience_id),
    )
    if ids is not None:
        statement = statement.where(Page.id.in_(ids))
    elif needle:
        statement = statement.where(Page.title.icontains(needle, autoescape=True)).order_by(
            Page.title.istartswith(needle, autoescape=True).desc()
        )
    statement = statement.order_by(Page.updated_at.desc(), Page.id).limit(limit)
    return list(await session.scalars(statement))


async def readable_references(
    session: AsyncSession,
    reader: Reader,
    schema: Schema,
    values: Iterable[Mapping[str, Any]],
    *,
    project_id: uuid.UUID,
) -> set[str]:
    """Which of the rows, pages and files referenced by these values the reader can read: a
    page only when it is a standalone page of the project of the rows (``project_id``)."""
    rows: set[uuid.UUID] = set()
    linked: set[uuid.UUID] = set()
    files: set[uuid.UUID] = set()
    named: set[uuid.UUID] = set()
    readable: set[str] = set()
    for value in values:
        for prop in schema.all:
            if prop.type is T.MENTION:
                items = _ids(value.get(prop.id))
                named.update(_uuids(items))
                # People and days are for every reader.
                readable.update(item for item in items if not _uuids([item]))
            elif prop.type in REFERENCE_TYPES:
                target = {T.FILES: files, T.PAGE: linked}.get(prop.type, rows)
                target.update(uuid.UUID(item) for item in _ids(value.get(prop.id)))
    if named:
        found = await session.scalars(
            select(Page.id).where(Page.id.in_(named), _readable_page(reader))
        )
        readable.update(str(item) for item in found)
    if rows:
        found = await session.scalars(
            select(Page.id).where(
                Page.id.in_(rows),
                Page.trashed_at.is_(None),
                reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
            )
        )
        readable.update(str(item) for item in found)
    if linked:
        found = await session.scalars(
            select(Page.id).where(
                Page.id.in_(linked),
                Page.kind == PageKind.DOC,
                Page.project_id == project_id,
                Page.trashed_at.is_(None),
                reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
            )
        )
        readable.update(str(item) for item in found)
    if files:
        found = await session.scalars(
            select(Attachment.id).where(
                Attachment.id.in_(files),
                Attachment.trashed_at.is_(None),
                reader.can_read(
                    Attachment.project_id, Attachment.level_rank, Attachment.audience_id
                ),
            )
        )
        readable.update(str(item) for item in found)
    return readable


def _given(cleaned: Mapping[str, Any]) -> set[str]:
    """Every id in the values a caller gives: they were checked, and the caller reads them."""
    return {item for value in cleaned.values() for item in _ids(value)}


def _ids(value: Any) -> list[str]:
    """The ids of a stored reference list, and its mentions; anything else reads as no ids."""
    if not isinstance(value, list):
        return []
    return [key for item in value if (key := mention_key(str(item))) is not None]


async def visible_values(
    session: AsyncSession,
    reader: Reader,
    schema: Schema,
    values: Mapping[str, Any],
    *,
    project_id: uuid.UUID,
) -> dict[str, Any]:
    """Stored values (of a template) as a reader may see them.

    Only values of the properties of the schema, in the form of their type now
    (a value kept from before a change of type or a removal is left out), and
    without the rows and files the reader cannot read or the options that are gone.
    """
    readable = await readable_references(session, reader, schema, [values], project_id=project_id)
    shown: dict[str, Any] = {}
    for key, value in values.items():
        prop = schema.get(key)
        if prop is None or not fits(prop, value):
            continue
        if prop.type in REFERENCE_TYPES:
            value = [item for item in _ids(value) if item in readable]
        elif prop.type in (T.SELECT, T.STATUS) and prop.option(value) is None:
            continue
        elif prop.type is T.MULTI_SELECT:
            value = [item for item in value if prop.option(item) is not None]
        if is_empty(value):
            continue
        shown[key] = value
    return shown


def merge(
    schema: Schema, current: Mapping[str, Any], cleaned: Mapping[str, Any], readable: set[str]
) -> dict[str, Any]:
    """The values after an update; references the caller cannot see are kept."""
    result = dict(current)
    for property_id, value in cleaned.items():
        prop = schema.get(property_id)
        if prop is not None and prop.type in REFERENCE_TYPES:
            kept = [item for item in _ids(current.get(property_id)) if item not in readable]
            value = list(dict.fromkeys([*value, *kept]))
            # The pages the caller chose are limited as they come in (clean_input); those
            # hidden from it are kept apart, so a full cell does not tell how many it holds.
            if prop.type is T.FILES and len(value) > MAX_LIST:
                raise invalid(f"{prop.name}: at most {MAX_LIST} items")
        if is_empty(value):
            result.pop(property_id, None)
        else:
            result[property_id] = value
    return result


async def _is_single_partner(session: AsyncSession, prop: Property, partner: str) -> bool:
    """Whether the rows a relation leads to take one link only."""
    target = await session.get(Database, uuid.UUID(str(prop.config["database_id"])))
    other = Schema(target.properties).get(partner) if target is not None else None
    return other is not None and bool(other.config.get("single"))


async def _check_single_partner(
    session: AsyncSession, prop: Property, partner: str, row_id: uuid.UUID, added: list[str]
) -> None:
    """Refuse to give a second link to related rows that take one only."""
    if not await _is_single_partner(session, prop, partner):
        return
    taken = await session.scalar(
        select(DatabaseRow.id)
        .where(
            DatabaseRow.id.in_([uuid.UUID(item) for item in added]),
            func.jsonb_array_length(
                func.coalesce(
                    func.nullif(DatabaseRow.values[partner], text("'null'::jsonb")),
                    text("'[]'::jsonb"),
                ).op("-")(cast(str(row_id), Text))
            )
            > 0,
        )
        .limit(1)
    )
    if taken is not None:
        raise invalid(f"{prop.name}: a row chosen is already linked, and it takes one link only")


async def _sync_two_way(
    session: AsyncSession,
    schema: Schema,
    row_id: uuid.UUID,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    related: dict[uuid.UUID, int] | None = None,
) -> None:
    """Mirror the changes of two-way relations on the related rows.

    Each related row written moves to its next version. With ``related``, every
    one is noted there with its version before the first of these changes, so
    a caller can tell which rows it moved on and from where.
    """
    for prop in schema.active:
        partner = prop.config.get("related_property_id")
        if prop.type is not T.RELATION or not prop.config.get("two_way") or not partner:
            continue
        old, new = set(_ids(before.get(prop.id))), set(_ids(after.get(prop.id)))
        params = {"pid": partner, "row": str(row_id)}
        added, removed = sorted(new - old), sorted(old - new)
        if added:
            await _check_single_partner(session, prop, partner, row_id, added)
            await session.execute(
                text(
                    "INSERT INTO database_rows (id) SELECT id FROM pages "
                    "WHERE id = ANY(CAST(:targets AS uuid[])) ON CONFLICT DO NOTHING"
                ),
                {"targets": added},
            )
            written = await session.execute(
                text(
                    """
                    UPDATE database_rows SET version = version + 1, values = jsonb_set(
                        values, ARRAY[CAST(:pid AS text)],
                        COALESCE(values -> CAST(:pid AS text), '[]'::jsonb)
                        || jsonb_build_array(CAST(:row AS text)))
                    WHERE id = ANY(CAST(:targets AS uuid[]))
                    AND NOT COALESCE(values -> CAST(:pid AS text), '[]'::jsonb)
                        @> jsonb_build_array(CAST(:row AS text))
                    RETURNING id, version
                    """
                ),
                {**params, "targets": added},
            )
            _note_related(related, written)
        if removed:
            written = await session.execute(
                text(
                    """
                    UPDATE database_rows SET version = version + 1, values = jsonb_set(
                        values, ARRAY[CAST(:pid AS text)], COALESCE((
                            SELECT jsonb_agg(item)
                            FROM jsonb_array_elements(values -> CAST(:pid AS text)) item
                            WHERE item <> to_jsonb(CAST(:row AS text))
                        ), '[]'::jsonb))
                    WHERE id = ANY(CAST(:targets AS uuid[]))
                    AND values -> CAST(:pid AS text) @> jsonb_build_array(CAST(:row AS text))
                    RETURNING id, version
                    """
                ),
                {**params, "targets": removed},
            )
            _note_related(related, written)


def _note_related(related: dict[uuid.UUID, int] | None, written: Iterable[Any]) -> None:
    """Note related rows a mirror wrote, each with its version before the first write."""
    if related is not None:
        for row_id, version in written:
            related.setdefault(row_id, version - 1)


def two_way_targets(schema: Schema) -> set[uuid.UUID]:
    """The databases the two-way relations of a schema write into."""
    return {
        uuid.UUID(str(prop.config["database_id"]))
        for prop in schema.active
        if prop.type is T.RELATION
        and prop.config.get("two_way")
        and prop.config.get("related_property_id")
    }


async def lock_with_partners(
    session: AsyncSession,
    database_id: uuid.UUID,
    *,
    exclusive: bool = False,
    read_databases: Collection[uuid.UUID] = (),
) -> Database:
    """Lock a database and the databases its two-way relations write into, by id.

    For writing values (``exclusive`` also locks the database itself for a
    change, as row creation does to number the row). The relations are read
    first without a lock; one made two-way meanwhile has its database locked
    after the others.
    """
    unlocked = Schema((await load_database(session, database_id)).properties)
    locked = await lock_databases(
        session,
        {database_id, *read_databases, *two_way_targets(unlocked)},
        exclusive={database_id} if exclusive else (),
    )
    database = locked[database_id]
    missing = two_way_targets(Schema(database.properties)) - locked.keys()
    if missing:
        await lock_databases(session, missing)
    return database


async def lock_batch_with_partners(
    session: AsyncSession, database_ids: Collection[uuid.UUID]
) -> None:
    """Lock several databases and the partners of their two-way relations in one pass, by id.

    One sorted pass over the union keeps two batches, or a batch and a single write or a
    schema change, from waiting on each other: only the databases a write goes to are
    wanted (the partners of the batch's own databases, as :func:`lock_with_partners`
    wants them), never the partners of those partners, so no lock is taken after one
    that is higher. A database that became two-way with another one after its relations
    were read (and before it was locked) cannot be locked in order any more: the batch
    is refused with a conflict and run again from the start, in a new transaction.
    """
    targets = set(database_ids)
    wanted = set(targets)
    for database_id in targets:
        wanted |= two_way_targets(Schema((await load_database(session, database_id)).properties))
    locked = await lock_databases(session, wanted)
    gained = set().union(
        *(two_way_targets(Schema(locked[item].properties)) for item in targets & locked.keys())
    )
    if gained - wanted:
        raise conflict("The relations of these databases changed meanwhile. Run the batch again.")


async def _relock(session: AsyncSession, found: PageAccess, what: str) -> PageAccess:
    """Lock the content of a row or database page and check the caller's access again."""
    try:
        return await pages.lock_for_content(session, found)
    except ApiError:
        raise
    except HTTPException as error:
        if error.status_code == status.HTTP_404_NOT_FOUND:
            raise not_found(what) from error
        if error.status_code == status.HTTP_409_CONFLICT:
            raise conflict(str(error.detail)) from error
        raise


async def _lock_row(session: AsyncSession, row_id: uuid.UUID) -> DatabaseRow:
    """The values of a row under a lock; a row page created elsewhere gets them now."""
    await session.execute(insert(DatabaseRow).values(id=row_id).on_conflict_do_nothing())
    row = await session.scalar(
        select(DatabaseRow)
        .where(DatabaseRow.id == row_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert row is not None
    return row


async def _lock_revision(session: AsyncSession, row: DatabaseRow) -> DatabaseRowRevision:
    """Lock the page against body edits as well as using the locked row's version."""
    page = await session.scalar(
        select(Page)
        .where(Page.id == row.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    assert page is not None
    return DatabaseRowRevision(
        version=row.version,
        updated_at=page.updated_at,
        level_rank=page.level_rank,
        position=row.position,
    )


async def lock_row_snapshot(session: AsyncSession, row_id: uuid.UUID) -> DatabaseRow:
    """Protect both cell values and the page title until a spreadsheet operation commits."""
    row = await _lock_row(session, row_id)
    await _lock_revision(session, row)
    return row


async def _touch(
    session: AsyncSession,
    row_ids: Sequence[uuid.UUID],
    user_id: uuid.UUID,
    level_rank: int,
) -> None:
    await session.execute(
        update(Page)
        .where(Page.id.in_(row_ids))
        .values(
            updated_at=datetime.now(UTC),
            updated_by_id=user_id,
            updated_by_agent=pages.agent_writer(session, user_id, level_rank),
            updated_level_rank=Page.level_rank,
        )
        .execution_options(synchronize_session=False)
    )


def _start(
    moves: Moves | None,
    schema: Schema,
    values: dict[str, Any],
    title: str,
    creator_id: uuid.UUID | None,
    *,
    defaults: bool = True,
    keep_null: bool = False,
) -> None:
    """Settle the values of a new row: the status it starts in, the default one or where the
    rules of the status say, and what these write with it."""
    change = RowChange({}, values, title, creator_id)
    starts = moves.start(change) if moves is not None and defaults else {}
    for prop in schema.active if defaults else ():
        if keep_null and prop.id in values:
            continue
        if prop.type is T.STATUS and values.get(prop.id) is None:
            default = starts.get(prop.id, prop.config.get("default_option_id"))
            if default:
                values[prop.id] = default
    if moves is not None:
        status_rules.merge(values, moves.check(change))


async def template_state(session: AsyncSession, template_id: uuid.UUID) -> bytes | None:
    return await session.scalar(
        select(DatabaseTemplate.state).where(DatabaseTemplate.id == template_id)
    )


async def template_values(
    session: AsyncSession, principal: Principal, found: DatabaseAccess, template: DatabaseTemplate
) -> dict[str, Any]:
    """The values of a template for a new row, without the links the caller cannot read."""
    schema = Schema(found.database.properties)
    shown = await visible_values(
        session,
        Reader(principal),
        schema,
        template.values,
        project_id=found.page.project_id,
    )
    return clean_input(schema, shown, skip_unknown=True, stored=True)[0]


async def start_from_template(
    session: AsyncSession,
    found: DatabaseAccess,
    row_id: uuid.UUID,
    template: DatabaseTemplate,
    *,
    with_body: bool,
) -> None:
    """Give a row just created with :func:`create_rows` the icon and page of a template."""
    page = await session.get_one(Page, row_id)
    page.icon = template.icon
    await dependencies.inherit(session, found.page, row_id)
    if not with_body:
        return
    state = await template_state(session, template.id)
    if state is not None:
        await _store_state(session, row_id, state, found.access.user_id)
    elif template.body:
        await _store_body(session, row_id, template.body, found.access.user_id)


async def _store_state(
    session: AsyncSession, page_id: uuid.UUID, state: bytes, editor_id: uuid.UUID
) -> None:
    doc = document.for_copy(state)
    plain, snapshot = document.derive(doc)
    await pages.store_content(
        session, page_id, state=doc.get_update(), text=plain, snapshot=snapshot, editor_id=editor_id
    )


async def _store_body(
    session: AsyncSession, page_id: uuid.UUID, body: str, editor_id: uuid.UUID
) -> None:
    doc = document.load(None)
    document.replace_content(doc, document.from_text(body))
    plain, snapshot = document.derive(doc)
    await pages.store_content(
        session, page_id, state=doc.get_update(), text=plain, snapshot=snapshot, editor_id=editor_id
    )


# --- Order ------------------------------------------------------------------


async def _fill_positions(session: AsyncSession, database_id: uuid.UUID) -> None:
    """Give every row of the database a position (rows made through the pages API have none)."""
    params = {"database_id": database_id}
    await session.execute(
        text(
            "INSERT INTO database_rows (id) SELECT id FROM pages "
            "WHERE parent_id = :database_id AND kind = 'row' ON CONFLICT DO NOTHING"
        ),
        params,
    )
    await session.execute(
        text(
            """
            UPDATE database_rows AS r SET position = s.base + s.n
            FROM (
                SELECT d.id, row_number() OVER (ORDER BY p.created_at, p.id) AS n,
                    (SELECT COALESCE(max(x.position), 0) FROM database_rows x
                     JOIN pages y ON y.id = x.id WHERE y.parent_id = :database_id) AS base
                FROM database_rows d JOIN pages p ON p.id = d.id
                WHERE p.parent_id = :database_id AND d.position IS NULL
            ) AS s
            WHERE r.id = s.id
            """
        ),
        params,
    )


ROW_ORDER = (func.coalesce(DatabaseRow.position, inf), Page.created_at, Page.id)


def _rows_of(database_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    return select(Page.id).where(Page.parent_id == database_id, Page.kind == PageKind.ROW)


def _readable_row_ids(database_id: uuid.UUID, reader: Reader) -> Select[tuple[uuid.UUID]]:
    return _rows_of(database_id).where(reader.rows_visible(database_id))


async def _renumber(session: AsyncSession, row_ids: Select[tuple[uuid.UUID]]) -> None:
    await session.execute(insert(DatabaseRow).from_select(["id"], row_ids).on_conflict_do_nothing())
    ordered = (
        select(Page.id, func.row_number().over(order_by=ROW_ORDER).label("position"))
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .where(Page.id.in_(row_ids))
        .subquery()
    )
    # Preserve placement revisions when the order stays the same.
    await session.execute(text("SET LOCAL syna.renumbering_database_rows = 'on'"))
    await session.execute(
        update(DatabaseRow)
        .where(
            DatabaseRow.id == ordered.c.id,
            DatabaseRow.position.is_distinct_from(ordered.c.position),
        )
        .values(position=ordered.c.position)
        .execution_options(synchronize_session=False)
    )
    await session.execute(text("SET LOCAL syna.renumbering_database_rows = 'off'"))


def _adjacent_row(candidates: Select, key, *, before: bool) -> Select:
    if key is not None:
        condition = tuple_(*ROW_ORDER) < key if before else tuple_(*ROW_ORDER) > key
        candidates = candidates.where(condition)
    order = [column.desc() for column in ROW_ORDER] if before else ROW_ORDER
    return candidates.order_by(*order).limit(1)


async def _position(
    session: AsyncSession,
    database_id: uuid.UUID,
    reader: Reader,
    *,
    before_id: uuid.UUID | None = None,
    after_id: uuid.UUID | None = None,
    moving: uuid.UUID | None = None,
    position_hint: float | None = None,
) -> float:
    """A position before a row, after a row, or last."""
    all_rows = DatabaseRow.id.in_(_rows_of(database_id))
    others = all_rows if moving is None else all_rows & (DatabaseRow.id != moving)
    if moving is not None or before_id is not None or after_id is not None:
        await _fill_positions(session, database_id)
    if before_id is None and after_id is None:
        highest = await session.scalar(
            select(func.max(DatabaseRow.position)).where(
                others if position_hint is not None else all_rows
            )
        )
        if position_hint is not None and (highest is None or position_hint > highest):
            return position_hint
        return (highest or 0) + 1
    for attempt in range(2):
        anchor_query = (
            select(*ROW_ORDER)
            .join(Page, Page.id == DatabaseRow.id)
            .where(
                others,
                DatabaseRow.id == (before_id or after_id),
                reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
            )
        )
        key = (await session.execute(anchor_query)).one_or_none()
        if key is None:
            raise not_found("Row to place this one next to")
        anchor = key[0]
        candidates = select(DatabaseRow.position).join(Page, Page.id == DatabaseRow.id)
        neighbour = await session.scalar(
            _adjacent_row(candidates.where(others), tuple_(*key), before=before_id is not None)
        )
        if before_id is not None:
            lower, upper = neighbour, anchor
        else:
            lower, upper = anchor, neighbour
        # Keep the saved position if it still fits, including its order relative
        # to cards that may later come back from the trash.
        if position_hint is not None and (
            (lower is None or lower < position_hint) and (upper is None or position_hint < upper)
        ):
            return position_hint
        position = _midpoint(lower, upper)
        if position not in (anchor, neighbour) or attempt:
            return position
        row_ids = _rows_of(database_id)
        await _renumber(session, row_ids if moving is None else row_ids.where(Page.id != moving))
    raise AssertionError("unreachable")


def _midpoint(lower: float | None, upper: float | None) -> float:
    if lower is None:
        return 1 if upper is None else upper - 1
    if upper is None:
        return lower + 1
    return lower / 2 + upper / 2


ROW_RECIPIENTS = "database_rows"


async def _row_readers(
    session: AsyncSession, recipients: realtime.Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    """Who may hear of these rows of a database now (``recipients.ids``): the readers of
    every one as it is at delivery, or the database's readers for an event with no row ids.

    Resolved at every delivery, replay and recheck of a waiting frame, never with the
    level or project a row had when the event was published.
    """
    if recipients.workspace_id is None or recipients.id is None:
        return ()
    wanted = set(recipients.ids)
    rows = (
        await session.execute(
            select(Page.id, Page.project_id, Page.level_rank, Page.audience_id).where(
                Page.id.in_(wanted),
                Page.kind == PageKind.ROW,
                Page.parent_id == recipients.id,
                Page.workspace_id == recipients.workspace_id,
            )
        )
    ).all()
    # A purged row no longer has a scope to check.
    if len(rows) != len(wanted):
        return ()
    scopes = {(row.project_id, row.level_rank, row.audience_id) for row in rows}
    database = (
        await session.execute(
            select(Page.project_id, Page.level_rank, Page.audience_id).where(
                Page.id == recipients.id,
                Page.kind == PageKind.DATABASE,
                Page.workspace_id == recipients.workspace_id,
            )
        )
    ).one_or_none()
    if database is None:
        return ()
    scopes.add((database.project_id, database.level_rank, database.audience_id))
    allowed = set(user_ids)
    for project_id, level_rank, audience_id in scopes:
        if not allowed:
            break
        if audience_id is not None:
            allowed &= await list_audience_members(session, audience_id)
        allowed = await permissions.readers_of(
            session, recipients.workspace_id, project_id, level_rank, allowed
        )
    return allowed


realtime.register_recipients(ROW_RECIPIENTS, _row_readers)


def to_rows(
    workspace_id: uuid.UUID, database_id: uuid.UUID, row_ids: Iterable[uuid.UUID]
) -> realtime.Recipients:
    """Who can read every one of these rows when the event is delivered."""
    return realtime.to_recipients(
        ROW_RECIPIENTS, database_id, workspace_id=workspace_id, ids=row_ids
    )


async def _announce(
    session: AsyncSession,
    type: str,
    row_ids: Sequence[uuid.UUID],
    *,
    links: Collection[uuid.UUID] | None = None,
) -> None:
    """Tell the people who can read these rows, live, that they changed (see the module notes).

    One event per row with its database, id and version and nothing of its
    content, addressed to the readers of the row as it is when the event is
    delivered (:func:`_row_readers`); with ``links``, only to who reads one of those pull
    requests (:func:`_link_readers`).
    """
    if not row_ids:
        return
    records = await session.execute(
        select(
            Page.id,
            Page.parent_id,
            Page.workspace_id,
            func.coalesce(DatabaseRow.version, 0).label("version"),
        )
        .outerjoin(DatabaseRow, DatabaseRow.id == Page.id)
        .where(Page.id.in_(row_ids), Page.kind == PageKind.ROW, Page.parent_id.is_not(None))
    )
    found = {record.id: record for record in records}
    for row_id in dict.fromkeys(row_ids):
        record = found.get(row_id)
        if record is None:
            continue
        await realtime.publish(
            session,
            type,
            {"database_id": record.parent_id, "row_id": record.id, "version": record.version},
            to_rows(record.workspace_id, record.parent_id, [record.id])
            if links is None
            else realtime.to_recipients(
                LINK_RECIPIENTS,
                record.parent_id,
                workspace_id=record.workspace_id,
                ids=[record.id, *sorted(links)],
            ),
        )


async def announce_automation_change(session: AsyncSession, row_id: uuid.UUID) -> None:
    await _announce(session, "database_row.automation_changed", [row_id])


async def _link_readers(
    session: AsyncSession, recipients: realtime.Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    """Who may hear that the pull requests of a row changed: its readers who read one of
    those (``recipients.ids``: the row, then the pull requests), also of one now removed."""
    row_id, *item_ids = recipients.ids
    readers = set(await _row_readers(session, replace(recipients, ids=(row_id,)), user_ids))
    scopes = await session.execute(
        select(MemoryItem.project_id, MemoryItem.level_rank, MemoryItem.audience_id)
        .where(MemoryItem.id.in_(item_ids), MemoryItem.workspace_id == recipients.workspace_id)
        .distinct()
    )
    allowed: set[uuid.UUID] = set()
    for project_id, level_rank, audience_id in scopes.all():
        waiting = readers - allowed
        if audience_id is not None:
            waiting &= await list_audience_members(session, audience_id)
        if waiting and recipients.workspace_id is not None:
            allowed |= set(
                await permissions.readers_of(
                    session, recipients.workspace_id, project_id, level_rank, waiting
                )
            )
    return allowed


LINK_RECIPIENTS = "database_row_links"
realtime.register_recipients(LINK_RECIPIENTS, _link_readers)


async def announce_links_change(
    session: AsyncSession, changed: Mapping[uuid.UUID, Collection[uuid.UUID]]
) -> None:
    """The pull requests of these rows changed (``changed``: those of each row): who shows
    them reads them again. The others do not hear that there is anything to read."""
    for row_id in sorted(changed):
        await _announce(session, "database_row.links_changed", [row_id], links=changed[row_id])


async def _announce_page_rename(session: AsyncSession, event: events.Event) -> None:
    # A rename through the page endpoint moves the row version on.
    if event.target_id is not None:
        await _announce(session, "page.renamed", [uuid.UUID(event.target_id)])


events.subscribe(_announce_page_rename, actions=["page.rename"])


async def _announce_page_cover(session: AsyncSession, event: events.Event) -> None:
    # Gallery cards can show the cover of a row's page.
    if event.target_id is not None:
        await _announce(session, "database_row.cover_changed", [uuid.UUID(event.target_id)])


events.subscribe(_announce_page_cover, actions=["page.change_cover"])


async def announce_batch(
    session: AsyncSession, found: DatabaseAccess, row_ids: Sequence[uuid.UUID]
) -> None:
    """One live event for rows created together, for who reads every one of them when it
    is delivered (its count is then theirs). Past ``DATABASE_ROWS_EVENT_MAX`` rows it only
    asks the readers of the database to load the view again, with no count."""
    if not row_ids:
        return
    workspace_id = found.page.workspace_id
    if len(row_ids) > limits.DATABASE_ROWS_EVENT_MAX:
        await realtime.publish(
            session,
            "database_rows.changed",
            {"database_id": found.id},
            to_rows(workspace_id, found.id, []),
        )
        return
    await realtime.publish(
        session,
        "database_rows.created",
        {"database_id": found.id, "count": len(row_ids)},
        to_rows(workspace_id, found.id, row_ids),
    )


# --- Rows -------------------------------------------------------------------


async def create_row(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    *,
    title: str = "",
    icon: str | None = None,
    values: Mapping[str, Any] | None = None,
    level_rank: int | None = None,
    template_id: uuid.UUID | None = None,
    body: str | None = None,
    before_id: uuid.UUID | None = None,
    after_id: uuid.UUID | None = None,
    full_width: bool | None = None,
    author_id: uuid.UUID | None = None,
    public_form_submission: bool = False,
    apply_status_defaults: bool = True,
    copied: bool = False,
    related: dict[uuid.UUID, int] | None = None,
    settled: bool = False,
    mover: status_rules.Mover | None = None,
) -> uuid.UUID:
    """Create a row; returns its id.

    ``values`` are keyed by property id (or exact name). A template gives the
    defaults for the title, icon, values and body; what is passed wins. The row
    takes the level of the database unless a higher one is given. ``copied`` values are
    those stored in a row being copied: their links, checked again, are taken past the
    limit of what one chooses at a time, like those a template gives. The rows a two-way
    relation changes are noted in ``related`` when given (see :func:`_sync_two_way`).

    The rules of a status say where the row may start, for ``mover`` when it is not the caller
    who answers for it. ``settled`` is for a row that exists as it is in a database or a
    template being copied: it does not start again.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    if found.page.trashed_at is not None:
        raise conflict("This database is in the trash")
    ensure_adds_rows(Schema(found.database.properties))
    template = None
    state: bytes | None = None
    if template_id is not None:
        await pages.lock_tree(session, found.page.project_id)
        await session.execute(select(Page.id).where(Page.id == found.id).with_for_update(read=True))
        found = await get_database(session, principal, found.id, Role.EDITOR)
        template = await get_template(session, found, template_id)
        title = title or template.title
        icon = icon or template.icon
        if body is None:
            body = template.body
            state = await template_state(session, template.id)

    async def new_values(schema: Schema) -> tuple[dict[str, Any], str | None]:
        raw: dict[str, Any] = {}
        if template is not None:
            # A link of the template the caller cannot read is left out of the new row.
            shown = await visible_values(
                session,
                Reader(principal),
                schema,
                template.values,
                project_id=found.page.project_id,
            )
            raw.update(clean_input(schema, shown, skip_unknown=True, stored=True)[0])
        cleaned, value_title = clean_input(schema, values or {}, stored=copied)
        return {**raw, **cleaned}, value_title

    # The title is known before the page exists; the values are checked again below.
    _, value_title = await new_values(Schema(found.database.properties))
    title = clean_value(Property(TITLE_ID, "Title", T.TITLE), title or value_title or "")

    # Placed before the page exists: placing fills in the positions of the other rows.
    position = await _position(
        session, found.id, Reader(principal), before_id=before_id, after_id=after_id
    )
    page = await pages.create_page(
        session,
        principal,
        found.access,
        title=title,
        kind=PageKind.ROW,
        with_values=True,
        icon=icon,
        parent_id=found.id,
        level_rank=level_rank,
        full_width=full_width,
        author_id=author_id,
        anonymous_author=public_form_submission,
    )
    if template is not None:
        await dependencies.inherit(session, found.page, page.id)
    # After the page (the lock of the tree), before the row: see the module notes.
    database = await lock_with_partners(session, found.id, exclusive=True)
    schema = Schema(database.properties)
    raw, _ = await new_values(schema)
    await check_references(
        session,
        principal,
        found.page.workspace_id,
        schema,
        raw,
        project_id=found.page.project_id,
        # What a template or the row copied already names.
        held=(values or {}) if copied else template.values if template is not None else None,
    )
    moves = None
    if not settled:
        moves = await Moves.load(session, principal, found.access, schema, mover=mover)
    creator_id = author_id or (None if public_form_submission else principal.user_id)
    _start(moves, schema, raw, title, creator_id, defaults=apply_status_defaults)
    number = database.next_number
    database.next_number = number + 1
    stored = {key: value for key, value in raw.items() if not is_empty(value)}
    session.add(
        DatabaseRow(
            id=page.id,
            values=stored,
            version=0,
            position=position,
            number=number,
            public_form_submission=public_form_submission,
        )
    )
    await session.flush()
    await _sync_two_way(session, schema, page.id, {}, stored, related)
    if state is not None:
        await _store_state(session, page.id, state, found.access.user_id)
    elif body:
        await _store_body(session, page.id, body, found.access.user_id)
    await events.emit(
        session,
        "database_row.create",
        workspace_id=page.workspace_id,
        target_type="database_row",
        target_id=page.id,
        metadata={"database_id": found.id},
        payload={"database_id": found.id, "title": title, "values": stored, "version": 0},
        audit=False,
    )
    await _announce(session, "database_row.created", [page.id])
    return page.id


async def create_rows(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    entries: Sequence[tuple[str, Mapping[str, Any]]],
    *,
    defer_mirror: bool = False,
    announce: bool = True,
    keep_null_status: bool = False,
    related: dict[uuid.UUID, int] | None = None,
) -> list[uuid.UUID]:
    """Create rows ``(title, values)`` after the others, in a few writes; returns their ids.

    With ``keep_null_status`` a status given as null stays empty instead of
    taking the default option.

    Every row goes through the checks of :func:`create_row` (values against the
    schema, people, files and related rows), but the locks, the level and the
    place are settled once, the pages and the rows are inserted together and
    each row emits the same events. With ``defer_mirror`` the rows are marked
    for the memory mirror instead of being mirrored one by one, which the
    sweeper then does (the import of a CSV). A caller that still writes after the
    rows passes ``announce=False`` and calls :func:`announce_batch` as its last step. The
    rows a two-way relation changes are noted in ``related`` when given.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    if found.page.trashed_at is not None:
        raise conflict("This database is in the trash")
    if not entries:
        return []
    ensure_adds_rows(Schema(found.database.properties))
    # The order of create_row: the tree, then the schema (and its partners), then the rows.
    await pages.lock_tree(session, found.page.project_id)
    database = await lock_with_partners(session, found.id, exclusive=True)
    schema = Schema(database.properties)
    title_prop = Property(TITLE_ID, "Title", T.TITLE)
    titles: list[str] = []
    cleaned_rows: list[dict[str, Any]] = []
    for title, values in entries:
        cleaned, value_title = clean_input(schema, values)
        titles.append(clean_value(title_prop, title or value_title or ""))
        cleaned_rows.append(cleaned)
    await check_all_references(
        session,
        principal,
        found.page.workspace_id,
        schema,
        cleaned_rows,
        project_id=found.page.project_id,
    )
    highest = await session.scalar(
        select(func.max(DatabaseRow.position)).where(DatabaseRow.database_id == found.id)
    )
    created = await pages.create_pages(
        session,
        principal,
        found.access,
        entries=[(title, None) for title in titles],
        kind=PageKind.ROW,
        with_values=True,
        parent_id=found.id,
        level_rank=None,
        defer_mirror=defer_mirror,
    )
    moves = await Moves.load(session, principal, found.access, schema)
    stored_rows: list[dict[str, Any]] = []
    for index, (page, raw) in enumerate(zip(created, cleaned_rows, strict=True)):
        _start(moves, schema, raw, page.title, principal.user_id, keep_null=keep_null_status)
        stored = {key: value for key, value in raw.items() if not is_empty(value)}
        stored_rows.append(stored)
        session.add(
            DatabaseRow(
                id=page.id,
                values=stored,
                version=0,
                position=(highest or 0) + 1 + index,
                number=database.next_number,
            )
        )
        database.next_number += 1
    await session.flush()
    if database.restricted_by is not None or database.restricted_to is not None:
        await row_access.sync(session, found.id, [page.id for page in created])
    for page, stored in zip(created, stored_rows, strict=True):
        await _sync_two_way(session, schema, page.id, {}, stored, related)
        await events.emit(
            session,
            "database_row.create",
            workspace_id=page.workspace_id,
            target_type="database_row",
            target_id=page.id,
            metadata={"database_id": found.id},
            payload={
                "database_id": found.id,
                "title": page.title,
                "values": stored,
                "version": 0,
                "readers_set": True,
                **({"defer_mirror": True} if defer_mirror else {}),
            },
            audit=False,
        )
    if defer_mirror:
        await page_mirror.mark_for_sync(session, [page.id for page in created])
    ids = [page.id for page in created]
    if announce:
        await announce_batch(session, found, ids)
    return ids


def require_files_property(schema: Schema, property_id: str) -> Property:
    prop = schema.require(property_id)
    if prop.type is not T.FILES:
        raise invalid(f"{prop.name}: expected a files property")
    return prop


@dataclass(frozen=True, slots=True)
class RowBefore:
    """What :func:`update_row` changed in a row, as it was before."""

    row_id: uuid.UUID
    values: dict[str, Any]
    # None when the title stayed.
    title: str | None


# A list in ``session.info`` that takes a :class:`RowBefore` for each row :func:`update_row`
# changes in the transaction, those a dependency moves included: for who may have to go back.
ROWS_BEFORE = "database_rows_before"


async def update_row(
    session: AsyncSession,
    principal: Principal,
    found: RowAccess,
    *,
    values: Mapping[str, Any] | None = None,
    title: str | None = None,
    icon: str | None = _UNSET,
    base_version: int | None = None,
    base_schema_version: int | None = None,
    file_upload: tuple[str, Callable[[], Awaitable[uuid.UUID]]] | None = None,
    related: dict[uuid.UUID, int] | None = None,
    shift: bool = True,
    batch: Collection[uuid.UUID] = (),
) -> DatabaseRowRevision:
    """Change values, the title or the icon of a row; returns the previous revision.

    With ``base_version``, the write is refused (409) when the row changed since
    that version. Values are keyed by property id (or exact name); ``None``
    empties a value. A file upload runs after locking and validating the destination cell.
    The rows a two-way relation changes are noted in ``related`` when given.

    A new date moves the rows that wait for this one, as their dependency says, unless
    ``shift`` is off; the rows of the same ``batch`` go where the batch puts them.
    """
    permissions.ensure_role(found.access, Role.EDITOR)
    if found.page.trashed_at is not None:
        raise conflict("This row is in the trash")
    await _relock(session, found.page_access, "Row")
    database = await lock_with_partners(session, found.database_id)
    schema = Schema(database.properties)
    row = await _lock_row(session, found.id)
    if base_schema_version is not None and base_schema_version != database.schema_version:
        raise conflict("The database settings changed. Read the row again before writing.")
    if base_version is not None and base_version != row.version:
        raise conflict(
            f"The row changed since version {base_version}: it is now at version "
            f"{row.version}. Read it again before writing."
        )
    cleaned, value_title = clean_input(schema, values or {})
    if title is None:
        title = value_title
    await check_references(
        session,
        principal,
        found.page.workspace_id,
        schema,
        cleaned,
        project_id=found.page.project_id,
        held=row.values,
    )
    readable = await readable_references(
        session, Reader(principal), schema, [row.values], project_id=found.page.project_id
    )
    before = dict(row.values)
    after = merge(schema, before, cleaned, readable)
    if file_upload is not None:
        property_id, upload = file_upload
        prop = require_files_property(schema, property_id)
        existing = _ids(before.get(property_id))
        if len(existing) >= MAX_LIST:
            raise invalid(f"{prop.name}: at most {MAX_LIST} items")
        attachment_id = await upload()
        cleaned[property_id] = [str(attachment_id)]
        await check_references(
            session,
            principal,
            found.page.workspace_id,
            schema,
            {property_id: cleaned[property_id]},
            project_id=found.page.project_id,
        )
        after[property_id] = [*existing, str(attachment_id)]

    previous = await _lock_revision(session, row)
    previous_title = found.page.title
    page_changes: dict[str, Any] = {}
    if title is not None:
        title = clean_value(schema.require(TITLE_ID), title)
        if title != found.page.title:
            ensure_own(schema.require(TITLE_ID))
            page_changes["title"] = title
    if icon is not _UNSET and icon != found.page.icon:
        page_changes["icon"] = icon
    if moves := await Moves.load(session, principal, found.access, schema):
        change = RowChange(
            before,
            after,
            page_changes.get("title", previous_title),
            found.page.created_by_id,
            row.id,
            readable | _given(cleaned),
        )
        written = moves.check(change)
        status_rules.merge(after, written)
        cleaned |= written
    changed = [key for key in cleaned if before.get(key) != after.get(key)]
    if not changed and not page_changes:
        return previous

    if (noted := session.info.get(ROWS_BEFORE)) is not None:
        noted.append(
            RowBefore(
                row.id,
                {key: before.get(key) for key in changed},
                previous_title if "title" in page_changes else None,
            )
        )
    row.values = after
    row.version += 1
    await session.flush()
    await _sync_two_way(session, schema, row.id, before, after, related)
    # Before a rename: the mirror it refreshes then shows the row as it is left.
    await _touch(session, [row.id], found.access.user_id, found.page.level_rank)
    if page_changes:
        # The version moved on above, once for the values and the title together.
        await pages.update_page(session, found.page_access, page_changes, advance_row_version=False)
    version = await session.scalar(select(DatabaseRow.version).where(DatabaseRow.id == row.id))
    await events.emit(
        session,
        "database_row.update",
        workspace_id=found.page.workspace_id,
        target_type="database_row",
        target_id=row.id,
        metadata={"database_id": found.database_id, "changed": changed},
        payload={
            "database_id": found.database_id,
            "version": version,
            "values": {key: after.get(key) for key in changed},
            "before": {key: before.get(key) for key in changed}
            | ({"title": previous_title} if "title" in page_changes else {}),
            **page_changes,
        },
        audit=False,
    )
    await _announce(session, "database_row.updated", [row.id])
    if shift:
        await _shift_following(
            session, principal, found.database_id, schema, row.id, before, after, batch, related
        )
    return previous


async def _shift_following(
    session: AsyncSession,
    principal: Principal,
    database_id: uuid.UUID,
    schema: Schema,
    row_id: uuid.UUID,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    batch: Collection[uuid.UUID],
    related: dict[uuid.UUID, int] | None,
) -> None:
    """Move the dates of the rows that wait for a row whose date changed."""
    moves = await shifting.following_dates(
        session, Reader(principal), database_id, schema, row_id, before, after, staying=batch
    )
    for following_id, values in moves.items():
        following = await get_row(session, principal, following_id, Role.EDITOR)
        if related is not None:
            related.setdefault(following_id, following.row.version)
        await update_row(session, principal, following, values=values, shift=False)


async def row_neighbours(session: AsyncSession, found: RowAccess) -> DatabaseRowMove:
    """Read the neighbours in the same order as the database view."""
    visible = _readable_row_ids(found.database_id, Reader(found.principal)).where(
        Page.trashed_at.is_(None)
    )
    candidates = visible.outerjoin(DatabaseRow, Page.id == DatabaseRow.id)
    key = tuple_(
        *(
            await session.execute(
                candidates.with_only_columns(*ROW_ORDER).where(Page.id == found.id)
            )
        ).one()
    )
    return DatabaseRowMove(
        before_id=await session.scalar(_adjacent_row(candidates, key, before=False)),
        after_id=await session.scalar(_adjacent_row(candidates, key, before=True)),
    )


async def placement_anchors(
    session: AsyncSession, found: RowAccess, placement: DatabaseRowMove
) -> change_history.PlacementAnchors:
    ids = [id_ for id_ in (placement.after_id, placement.before_id) if id_ is not None]
    if not ids:
        return None, None
    candidates = (
        _readable_row_ids(found.database_id, Reader(found.principal))
        .outerjoin(DatabaseRow, Page.id == DatabaseRow.id)
        .where(Page.trashed_at.is_(None), Page.id.in_(ids))
    )
    anchors = {
        id_: change_history.PlacementAnchor(id=id_, position=position, sequence=sequence)
        for id_, position, sequence in await session.execute(
            candidates.add_columns(DatabaseRow.position, DatabaseRow.change_seq)
        )
    }
    return anchors.get(placement.after_id), anchors.get(placement.before_id)


async def _replay_position(
    session: AsyncSession,
    found: RowAccess,
    replay: change_history.Replay,
    receipt: change_history.Receipt,
) -> float:
    anchors = receipt.visible_anchors
    if anchors is None:
        raise change_history.changed()
    if receipt.visible_neighbours is not None:
        neighbours = await row_neighbours(session, found)
        if (neighbours.after_id, neighbours.before_id) != receipt.visible_neighbours:
            raise change_history.changed()
    previous, following = anchors
    readable = _readable_row_ids(found.database_id, Reader(found.principal)).where(
        Page.id != found.id
    )
    visible = readable.where(Page.trashed_at.is_(None))
    candidates = visible.outerjoin(DatabaseRow, Page.id == DatabaseRow.id)
    positions = {}
    changed = {}
    expected = {}
    key = None
    for anchor in filter(None, anchors):
        row = (
            await session.execute(
                candidates.with_only_columns(
                    *ROW_ORDER, DatabaseRow.position, DatabaseRow.change_seq
                ).where(Page.id == anchor.id)
            )
        ).one_or_none()
        if row is None:
            raise change_history.changed()
        positions[anchor.id] = row[-2]
        if anchor == previous:
            key = tuple_(*row[:3])
        if row[-2] != anchor.position:
            revision = f"database_rows:{anchor.id}"
            changed[revision] = row[-1]
            expected[revision] = anchor.sequence
    next_id = await session.scalar(_adjacent_row(candidates, key, before=False))
    if next_id != (following.id if following else None):
        raise change_history.changed()
    if changed:
        # Another undo or redo in this history can restore the same gap at new positions.
        await replay.check(
            changed,
            change_history.digest(expected),
            receipt.checkpoint,
            recorded_at=receipt.expires - change_history.LIFETIME,
        )

    lower = positions.get(previous.id) if previous else None
    upper = positions.get(following.id) if following else None
    position = _midpoint(lower, upper)
    if (
        (previous is not None and lower is None)
        or (following is not None and upper is None)
        or position in (lower, upper)
        or not isfinite(position)
    ):
        await _renumber(session, visible)
        placement = DatabaseRowMove(
            after_id=previous.id if previous else None,
            before_id=following.id if following else None,
        )
        left, right = await placement_anchors(session, found, placement)
        lower = left.position if left else None
        upper = right.position if right else None
        position = _midpoint(lower, upper)

    # A readable row in the trash can return to this slot. Hidden ties use the
    # board's existing creation-time and ID ordering, regardless of who is in the gap.
    occupied = readable.join(DatabaseRow, Page.id == DatabaseRow.id).where(
        Page.trashed_at.is_not(None), DatabaseRow.position == position
    )
    if await session.scalar(select(occupied.exists())):
        shifted = nextafter(position, -inf)
        if isfinite(shifted) and (lower is None or shifted > lower):
            return shifted
    return position


async def move_row(
    session: AsyncSession,
    principal: Principal,
    found: RowAccess,
    *,
    before_id: uuid.UUID | None = None,
    after_id: uuid.UUID | None = None,
    position_hint: float | None = None,
    history: tuple[change_history.Replay, change_history.Receipt] | None = None,
) -> float:
    """Place a row before or after another one in the manual order, or last."""
    permissions.ensure_role(found.access, Role.EDITOR)
    if history is None and found.id in (before_id, after_id):
        raise invalid("A row cannot be placed next to itself")
    await _relock(session, found.page_access, "Row")
    await load_database(session, found.database_id, for_update=True)
    row = await _lock_row(session, found.id)
    if history is not None:
        position = await _replay_position(session, found, *history)
    else:
        position = await _position(
            session,
            found.database_id,
            Reader(principal),
            before_id=before_id,
            after_id=after_id,
            moving=found.id,
            position_hint=position_hint,
        )
    await set_row_position(session, found, row, position)
    return position


async def set_row_position(
    session: AsyncSession, found: RowAccess, row: DatabaseRow, position: float | None
) -> None:
    """Write a position while holding the row and database placement locks."""
    row.position = position
    await session.flush()
    await events.emit(
        session,
        "database_row.move",
        workspace_id=found.page.workspace_id,
        target_type="database_row",
        target_id=found.id,
        metadata={"database_id": found.database_id},
        payload={"database_id": found.database_id, "position": row.position},
        audit=False,
    )
    await _announce(session, "database_row.moved", [row.id])


async def copyable_values(
    session: AsyncSession,
    principal: Principal,
    schema: Schema,
    current: Mapping[str, Any],
    *,
    project_id: uuid.UUID,
) -> dict[str, Any]:
    """The values of a row that a copy of it takes, as the caller sees them: what is stored
    (not computed or automatic) and still fits, with the references the caller can read and,
    for pages, those of the project of the copy (``project_id``)."""
    readable = await readable_references(
        session, Reader(principal), schema, [dict(current)], project_id=project_id
    )
    values: dict[str, Any] = {}
    for key, value in current.items():
        prop = schema.get(key)
        if prop is None or prop.type in COMPUTED | AUTOMATIC or not fits(prop, value):
            continue
        if prop.type in REFERENCE_TYPES:
            value = [item for item in value if item in readable]
        values[key] = value
    return values


async def duplicate_row(
    session: AsyncSession,
    principal: Principal,
    found: RowAccess,
    database: DatabaseAccess,
    *,
    related: dict[uuid.UUID, int] | None = None,
) -> uuid.UUID:
    """Copy a row, as the caller sees it, right after the original: values, title, cover and
    body.

    References the caller cannot read are not copied. The rows a two-way relation changes
    are noted in ``related`` when given. Flush the realtime room
    of the source first so that its body is current. A row kept for who reads what it was made
    from is refused, as a private page is.
    """
    from syna.pages.duplicate import copy_cover

    await pages.lock_tree(session, found.page.project_id)
    await session.execute(select(Page.id).where(Page.id == found.id).with_for_update(read=True))
    found = await get_row(session, principal, found.id, Role.EDITOR)
    if await session.scalar(
        select(Page.id)
        .join(Database, Database.id == Page.parent_id)
        .where(Page.id == found.id, Database.restricted_by.is_(None), row_access.has_own_audience())
    ):
        # The copy would be read like its database.
        raise ApiError(
            status.HTTP_409_CONFLICT, "page.private_copy", "Private pages cannot be duplicated"
        )
    level = found.page.level_rank
    schema = Schema(database.database.properties)
    current = found.row.values if found.row is not None else {}
    values = await copyable_values(
        session, principal, schema, current, project_id=database.page.project_id
    )
    for prop in schema.active:
        partner = prop.config.get("related_property_id") if prop.type is T.RELATION else None
        if partner and values.get(prop.id) and await _is_single_partner(session, prop, partner):
            # They have one link, and it is to the row copied: its sub-items stay with it.
            del values[prop.id]
    if moves := await Moves.load(session, principal, database.access, schema):
        # A copy is a new row: with a status that a row cannot start in, it starts over.
        change = RowChange({}, values, found.page.title, principal.user_id)
        for prop in moves.properties:
            if prop.id in values and not moves.judge(prop, change, values[prop.id]).allowed:
                del values[prop.id]
    row_id = await create_row(
        session,
        principal,
        database,
        title=found.page.title,
        icon=found.page.icon,
        values=values,
        level_rank=level,
        after_id=found.id,
        copied=True,
        related=related,
    )
    # Creating the copy locked the tree: the source as it is now decides.
    now = await get_row(session, principal, found.id, Role.EDITOR)
    if now.page.level_rank != level:
        raise conflict("The row changed while it was copied: try again")
    copy = await session.get_one(Page, row_id)
    copy.full_width = now.page.full_width
    copy.show_subpages = now.page.show_subpages
    copy.show_backlinks = now.page.show_backlinks
    copy.page_layout = now.page.page_layout
    await copy_cover(session, database.access, now.page, copy)
    await pages.copy_content(session, found.id, row_id, editor_id=found.access.user_id)
    copy.has_inserted_answer = bool(
        await session.scalar(select(Page.has_inserted_answer).where(Page.id == found.id))
    )
    await events.emit(
        session,
        "database_row.duplicate",
        workspace_id=found.page.workspace_id,
        target_type="database_row",
        target_id=row_id,
        metadata={"source_row_id": found.id, "database_id": database.id},
    )
    return row_id


async def _readable_rows(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    row_ids: Sequence[uuid.UUID],
    *,
    trashed: bool = False,
) -> list[Page]:
    """The live (or, with ``trashed``, trashed) rows of the database among ``row_ids``.

    404 unless the caller can read all of them.
    """
    ids = list(dict.fromkeys(row_ids))
    if not ids or len(ids) > MAX_BULK:
        raise invalid(f"Pass from 1 to {MAX_BULK} rows")
    reader = Reader(principal)
    found = list(
        await session.scalars(
            select(Page)
            .where(
                Page.id.in_(ids),
                Page.parent_id == database.id,
                Page.kind == PageKind.ROW,
                Page.trashed_at.is_not(None) if trashed else Page.trashed_at.is_(None),
                reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
            )
            .order_by(Page.id)
            .execution_options(populate_existing=True)
        )
    )
    if len(found) != len(ids):
        raise not_found("Row")
    return found


async def bulk_update(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    row_ids: Sequence[uuid.UUID],
    values: Mapping[str, Any],
) -> list[uuid.UUID]:
    """Set the same values on many rows; returns the ids of the rows that changed."""
    permissions.ensure_role(database.access, Role.EDITOR)
    # The rows are in the project of the database: its lock covers them all.
    await _relock(session, database.page_access, "Database")
    schema = Schema((await lock_with_partners(session, database.id)).properties)
    rows_ = await _readable_rows(session, principal, database, row_ids)
    cleaned, title = clean_input(schema, values)
    if title is not None:
        raise invalid("Titles are changed one row at a time")
    if not cleaned:
        raise invalid("Pass at least one value")
    await check_references(
        session,
        principal,
        database.page.workspace_id,
        schema,
        cleaned,
        project_id=database.page.project_id,
    )
    locked = [await _lock_row(session, page.id) for page in rows_]
    readable = await readable_references(
        session,
        Reader(principal),
        schema,
        [row.values for row in locked],
        project_id=database.page.project_id,
    )
    moves = await Moves.load(session, principal, database.access, schema)
    changed = []
    by_level: dict[int, list[uuid.UUID]] = {}
    changed_properties: dict[str, list[str]] = {}
    previous_values: dict[str, dict[str, Any]] = {}
    next_values: dict[str, dict[str, Any]] = {}
    for row, page in zip(locked, rows_, strict=True):
        # A two-way relation inside the database may have changed it meanwhile.
        await session.refresh(row)
        before = dict(row.values)
        after = merge(schema, before, cleaned, readable)
        written: dict[str, Any] = {}
        if moves is not None:
            seen = readable | _given(cleaned)
            change = RowChange(before, after, page.title, page.created_by_id, page.id, seen)
            written = moves.check(change)
            status_rules.merge(after, written)
        if after == before:
            continue
        changed_properties[str(row.id)] = [
            key for key in cleaned | written if before.get(key) != after.get(key)
        ]
        previous_values[str(row.id)] = {
            key: before.get(key) for key in changed_properties[str(row.id)]
        }
        next_values[str(row.id)] = {key: after.get(key) for key in changed_properties[str(row.id)]}
        row.values = after
        row.version += 1
        await session.flush()
        await _sync_two_way(session, schema, row.id, before, after)
        changed.append(row.id)
        by_level.setdefault(page.level_rank, []).append(row.id)
    for level_rank, ids in by_level.items():
        await _touch(session, ids, database.access.user_id, level_rank)
    await events.emit(
        session,
        "database_row.bulk_update",
        workspace_id=database.page.workspace_id,
        target_type="database",
        target_id=database.id,
        metadata={"count": len(changed), "row_ids": changed, "property_ids": sorted(cleaned)},
        payload={
            "database_id": database.id,
            "row_ids": changed,
            "values": cleaned,
            "changed_properties": changed_properties,
            "previous_values": previous_values,
            "next_values": next_values,
        },
    )
    await _announce(session, "database_row.updated", changed)
    for row_id in changed:
        key = str(row_id)
        await _shift_following(
            session,
            principal,
            database.id,
            schema,
            row_id,
            previous_values[key],
            next_values[key],
            row_ids,
            None,
        )
    return changed


async def _trash_state(session: AsyncSession, found: RowAccess) -> change_history.Snapshot:
    return await change_history.snapshot(
        session,
        *branch_history.subtree(found.id),
        change_history.revisions(Page, Page.id == found.database_id),
        change_history.revisions(Database, Database.id == found.database_id),
    )


async def _begin_trash_history(
    replay: change_history.Replay,
    database: DatabaseAccess,
    pages_: list[Page],
    tokens: Mapping[uuid.UUID, str] | None,
    action: str,
) -> dict[uuid.UUID, change_history.Action]:
    if tokens is not None and tokens.keys() != {page.id for page in pages_}:
        raise invalid("Pass the history receipt for every row")
    return {
        page.id: await replay.start(
            await _trash_state(
                replay.session, RowAccess(page, database.access, None, database.principal)
            ),
            action,
            str(page.id),
            tokens[page.id] if tokens is not None else None,
            code=HISTORY_CHANGED,
        )
        for page in pages_
    }


async def _finish_trash_history(
    replay: change_history.Replay,
    principal: Principal,
    actions: Mapping[uuid.UUID, change_history.Action],
    inverse: str,
) -> None:
    for row_id, action in actions.items():
        found = await get_row(replay.session, principal, row_id, Role.EDITOR, in_trash=None)
        replay.finish(action, await _trash_state(replay.session, found), inverse, str(row_id))


async def bulk_trash(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    row_ids: Sequence[uuid.UUID],
    *,
    undo_tokens: Mapping[uuid.UUID, str] | None = None,
    replay: change_history.Replay | None = None,
) -> tuple[list[uuid.UUID], dict[uuid.UUID, datetime]]:
    """Move many rows to the trash; returns the ids of the pages trashed (rows and sub-pages)."""
    permissions.ensure_role(database.access, Role.EDITOR)
    project_id = database.page.project_id
    await pages.lock_tree(session, project_id)
    if replay is not None:
        await permissions.lock_membership(session, principal, database.page.workspace_id)
    database = await get_database(session, principal, database.id, Role.EDITOR)
    if database.page.project_id != project_id:
        raise conflict("The database moved: try again")
    rows_ = await _readable_rows(session, principal, database, row_ids)
    if replay is not None:
        await branch_history.lock_schemas(session, row_ids, containing=[database.id])
        actions = await _begin_trash_history(replay, database, rows_, undo_tokens, "row.trash")
    trashed: list[uuid.UUID] = []
    for page in rows_:
        trashed.extend(
            await pages.trash_page(
                session,
                PageAccess(page, database.access, False, principal),
                protect_branch=undo_tokens is not None,
            )
        )
    await events.emit(
        session,
        "database_row.bulk_trash",
        workspace_id=database.page.workspace_id,
        target_type="database",
        target_id=database.id,
        # The rows, so that the event is listed only to who can read every one of them.
        metadata={"count": len(rows_), "row_ids": [page.id for page in rows_]},
        payload={"database_id": database.id, "row_ids": [page.id for page in rows_]},
    )
    await _announce(session, "database_row.trashed", [page.id for page in rows_])
    timestamps = dict(
        (await session.execute(select(Page.id, Page.trashed_at).where(Page.id.in_(row_ids)))).all()
    )
    if replay is not None:
        await _finish_trash_history(replay, principal, actions, "row.restore")
    return trashed, timestamps


async def bulk_restore(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    row_ids: Sequence[uuid.UUID],
    *,
    expected_trashed_at: Mapping[uuid.UUID, datetime] | None = None,
    undo_tokens: Mapping[uuid.UUID, str] | None = None,
    replay: change_history.Replay | None = None,
) -> list[uuid.UUID]:
    """Take many rows out of the trash; returns the ids of the pages restored.

    Every row must be in the trash of this database and readable by the caller:
    otherwise nothing is restored and the answer is the same 404 for all of them.
    """
    permissions.ensure_role(database.access, Role.EDITOR)
    if expected_trashed_at is not None and expected_trashed_at.keys() != set(row_ids):
        raise invalid("Pass the trash timestamp for every row")
    project_id = database.page.project_id
    await pages.lock_tree(session, project_id)
    await permissions.lock_membership(session, principal, database.page.workspace_id)
    database = await get_database(session, principal, database.id, Role.EDITOR)
    if database.page.project_id != project_id:
        raise conflict("The database moved: try again")
    rows_ = await _readable_rows(session, principal, database, row_ids, trashed=True)
    if expected_trashed_at is not None and any(
        page.trashed_at != expected_trashed_at[page.id] for page in rows_
    ):
        raise not_found("Row")
    if replay is not None:
        await branch_history.lock_schemas(session, row_ids, containing=[database.id])
        actions = await _begin_trash_history(replay, database, rows_, undo_tokens, "row.restore")
    restored: list[uuid.UUID] = []
    for page in rows_:
        restored.extend(
            await pages.restore_page(
                session,
                PageAccess(page, database.access, False, principal),
                protect_branch=undo_tokens is not None,
            )
        )
    await events.emit(
        session,
        "database_row.bulk_restore",
        workspace_id=database.page.workspace_id,
        target_type="database",
        target_id=database.id,
        # The rows, so that the event is listed only to who can read every one of them.
        metadata={"count": len(rows_), "row_ids": [page.id for page in rows_]},
        payload={"database_id": database.id, "row_ids": [page.id for page in rows_]},
    )
    await _announce(session, "database_row.restored", [page.id for page in rows_])
    if replay is not None:
        await _finish_trash_history(replay, principal, actions, "row.trash")
    return restored


async def trash_row(
    session: AsyncSession,
    found: RowAccess,
    *,
    expected: DatabaseRowRevision | None = None,
    undo_token: str | None = None,
    replay: change_history.Replay | None = None,
) -> tuple[list[uuid.UUID], datetime | None]:
    permissions.ensure_role(found.access, Role.EDITOR)
    if replay is not None or expected is not None:
        # The lock also serializes creation and moves of children under this row.
        project_id = found.page.project_id
        await pages.lock_tree(session, project_id)
        await permissions.lock_membership(session, found.principal, found.page.workspace_id)
        current = await get_row(session, found.principal, found.id, Role.EDITOR)
        if current.page.project_id != project_id:
            raise conflict("The row changed and could not be moved to the trash")
        found = current
        if expected is not None:
            row = await _lock_row(session, current.id)
            if await _lock_revision(session, row) != expected or await pages.has_descendants(
                session, row.id
            ):
                raise conflict("The row changed and could not be moved to the trash")
        if replay is not None:
            await branch_history.lock_schemas(session, [found.id], containing=[found.database_id])
            action = await replay.start(
                await _trash_state(session, found),
                "row.trash",
                str(found.id),
                undo_token,
                code=HISTORY_CHANGED,
            )
    trashed = await pages.trash_page(
        session, found.page_access, protect_branch=undo_token is not None
    )
    await _announce(session, "database_row.trashed", [found.id])
    trashed_at = await session.scalar(select(Page.trashed_at).where(Page.id == found.id))
    if replay is not None:
        await _finish_trash_history(replay, found.principal, {found.id: action}, "row.restore")
    return trashed, trashed_at


async def restore_row(
    session: AsyncSession,
    found: RowAccess,
    *,
    expected_trashed_at: datetime | None = None,
    undo_token: str | None = None,
    replay: change_history.Replay | None = None,
) -> list[uuid.UUID]:
    """Take a row out of the trash; its database must not be in the trash."""
    permissions.ensure_role(found.access, Role.EDITOR)
    project_id = found.page.project_id
    await pages.lock_tree(session, project_id)
    await permissions.lock_membership(session, found.principal, found.page.workspace_id)
    found = await get_row(session, found.principal, found.id, Role.EDITOR, in_trash=None)
    if found.page.project_id != project_id:
        raise conflict("The row moved: try again")
    if expected_trashed_at is not None and found.page.trashed_at != expected_trashed_at:
        raise not_found("Row")
    if found.page.trashed_at is None:
        raise conflict("This row is not in the trash")
    database_trashed = await session.scalar(
        select(Page.trashed_at).where(Page.id == found.database_id)
    )
    if database_trashed is not None:
        raise conflict("The database of this row is in the trash: restore the database first")
    if replay is not None:
        await branch_history.lock_schemas(session, [found.id], containing=[found.database_id])
        action = await replay.start(
            await _trash_state(session, found),
            "row.restore",
            str(found.id),
            undo_token,
            code=HISTORY_CHANGED,
        )
    restored = await pages.restore_page(
        session, found.page_access, protect_branch=undo_token is not None
    )
    await _announce(session, "database_row.restored", [found.id])
    if replay is not None:
        await _finish_trash_history(replay, found.principal, {found.id: action}, "row.trash")
    return restored


async def purge_row(session: AsyncSession, found: RowAccess) -> list[uuid.UUID]:
    permissions.ensure_role(found.access, Role.ADMIN)
    return await pages.purge_page(session, found.page_access)


async def bulk_purge(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    row_ids: Sequence[uuid.UUID],
) -> None:
    """Purge only after every requested row is readable in this database's trash."""
    project_id = database.page.project_id
    await pages.lock_tree(session, project_id)
    database = await get_database(session, principal, database.id, Role.ADMIN, in_trash=None)
    if database.page.project_id != project_id:
        raise conflict("The database moved: try again")
    batch = await _readable_rows(session, principal, database, row_ids, trashed=True)
    for page in batch:
        await pages.purge_page(
            session, PageAccess(page, database.access, False, principal), trashed_only=True
        )


# --- Reading ----------------------------------------------------------------


async def imported_changes(
    session: AsyncSession, row_id: uuid.UUID, *, before: uuid.UUID | None, limit: int
) -> tuple[list[DatabaseRowChange], bool]:
    """The history a row came with, the latest first, and whether there is more."""
    change = DatabaseRowChange
    stmt = (
        select(change)
        .where(change.row_id == row_id)
        .order_by(change.changed_at.desc(), change.id.desc())
        .limit(limit + 1)
    )
    if before is not None:
        last = await session.scalar(
            select(change.changed_at).where(change.id == before, change.row_id == row_id)
        )
        if last is None:
            return [], False
        stmt = stmt.where(tuple_(change.changed_at, change.id) < (last, before))
    found = list(await session.scalars(stmt))
    return found[:limit], len(found) > limit


async def read_row(
    session: AsyncSession,
    principal: Principal,
    found: RowAccess,
    *,
    files: set[uuid.UUID] | None = None,
    used: Used | None = None,
    include_revision: bool = False,
) -> tuple[dict[str, Any], dict[str, str]]:
    """A row with its cells as the caller sees them, and the names of the people it shows.

    ``files`` receives the attachments the cells name, the related rows' ones included;
    ``used`` the rows the cells were made from (the row, related and rolled up ones)."""
    statement = rows_select().where(Page.id == found.id)
    if include_revision:
        statement = statement.add_columns(
            change_history.tree_sequence(Page).label("page_sequence"),
            DatabaseRow.change_seq.label("row_sequence"),
        )
    record = (await session.execute(statement)).one()
    row = row_from(record)
    database = await load_database(session, found.database_id)
    schema = Schema(database.properties)
    computer = Computer(session, Reader(principal))
    computer.use_schema(found.database_id, schema)
    computer.remember([row])
    await computer.prepare([row], schema)
    cells = await computer.cells(row, schema)
    if files is not None:
        files.update(computer.files_read())
    if used is not None:
        used.take(computer)
    result = row_json(row, cells)
    if include_revision:
        result["history_revision"] = change_history.stamp(
            "row", found.id, record.page_sequence, record.row_sequence
        )
    return result, {str(key): value for key, value in computer.users.items()}


async def row_detail(session: AsyncSession, found: RowAccess) -> DatabaseRowDetail:
    row, users = await read_row(session, found.principal, found, include_revision=True)
    waiting = await invited.invited_among(session, [uuid.UUID(user) for user in users])
    schema = Schema((await load_database(session, found.database_id)).properties)
    moves = await row_moves(
        session,
        found.principal,
        found.access,
        schema,
        [found.id],
        project_id=found.page.project_id,
    )
    return DatabaseRowDetail(
        **row,
        moves=None if moves is None else moves.get(found.id, []),
        role=found.access.role,
        users=[
            {"id": user, "name": name, "invited": uuid.UUID(user) in waiting}
            for user, name in users.items()
        ],
        has_changes=bool(
            await session.scalar(select(exists().where(DatabaseRowChange.row_id == found.id)))
        ),
    )


async def check_moves(
    session: AsyncSession,
    principal: Principal,
    found: RowAccess,
    schema: Schema,
    after: Mapping[str, Any],
) -> None:
    """Refuse what :func:`update_row` would, without writing: for a trial of a change."""
    moves = await Moves.load(session, principal, found.access, schema)
    if moves is None:
        return
    before = found.row.values if found.row is not None else {}
    title = after.get(TITLE_ID, found.page.title)
    moves.check(RowChange(before, after, title, found.page.created_by_id, found.id))


async def row_moves(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    schema: Schema,
    row_ids: Collection[uuid.UUID],
    *,
    project_id: uuid.UUID,
) -> dict[uuid.UUID, list[DatabaseStatusMove]] | None:
    """Where the caller may take each status with rules, in these rows of one database, which
    the caller reads. None when no status has any; who only reads a row moves nothing."""
    if not status_rules.ruled(schema):
        return None
    moves = await Moves.load(session, principal, access, schema)
    if moves is None or not access.role.at_least(Role.EDITOR):
        return {row_id: [] for row_id in row_ids}
    found = [
        row_from(record)
        for record in await session.execute(rows_select().where(matches_ids(Page.id, row_ids)))
    ]
    readable = await readable_references(
        session, Reader(principal), schema, [row.values for row in found], project_id=project_id
    )
    return {
        row.id: []
        if row.trashed_at is not None
        else _told(
            moves,
            RowChange(row.values, row.values, row.title, row.created_by_id, row.id, readable),
        )
        for row in found
    }


async def start_moves(
    session: AsyncSession, principal: Principal, access: ProjectAccess, schema: Schema
) -> list[DatabaseStatusMove] | None:
    """Where a new row may start when the caller adds it with nothing else filled in; None when
    no status has rules."""
    if not status_rules.ruled(schema):
        return None
    moves = await Moves.load(session, principal, access, schema)
    if moves is None or not access.role.at_least(Role.EDITOR):
        return []
    return _told(moves, RowChange({}, {}, "", principal.user_id))


def _told(moves: Moves, change: RowChange) -> list[DatabaseStatusMove]:
    return [
        DatabaseStatusMove(
            property_id=move.property_id,
            option_id=move.option_id,
            state=move.verdict.state,
            rule_id=move.verdict.rule["id"] if move.verdict.rule else None,
            rule=move.verdict.rule["name"] if move.verdict.rule else None,
            missing=list(move.verdict.missing),
        )
        for move in moves.options(change)
    ]


def reads_other_content(schema: Schema, prop: Property, seen: frozenset[str] = frozenset()) -> bool:
    """Whether a cell shows content of other rows, pages or files: relations, files, pages,
    rollups, and formulas that read one of them, directly or through other formulas."""
    if prop.type in (T.ROLLUP, T.SUB_PAGES, T.PULL_REQUESTS, *REFERENCE_TYPES):
        return True
    if prop.type is not T.FORMULA or prop.id in seen:
        return False
    try:
        node = formula.parse(prop.config.get("expression", ""))
    except formula.FormulaError:
        return False
    return any(
        (ref := schema.by_name(name)) is not None
        and reads_other_content(schema, ref, seen | {prop.id})
        for name in formula.references(node)
    )


async def row_text(
    session: AsyncSession,
    row_id: uuid.UUID,
    *,
    principal: Principal | None = None,
    shown_to: Sequence[Principal] = (),
) -> str:
    """The row as plain text: its title, then one ``Property: value`` line per non-empty value.

    With a principal, as that caller sees it. Without one (indexing, the memory
    mirror), only the row's own values: a cell that shows content of other rows
    or files (see :func:`reads_other_content`) is left out, because the mirror
    is not rewritten when that content is raised, moved or trashed. ``shown_to``: that
    same text, naming only the people all of these know of.
    """
    title, values = await row_values(session, row_id, principal=principal, shown_to=shown_to)
    return "\n".join([title, *(f"{name}: {value}" for name, value in values)])


async def row_values(
    session: AsyncSession,
    row_id: uuid.UUID,
    *,
    principal: Principal | None = None,
    shown_to: Sequence[Principal] = (),
    too_large: list[str] | None = None,
    used: Used | None = None,
) -> tuple[str, list[tuple[str, str]]]:
    """The title of the row and its non-empty values as ``(property name, text)``.

    Read for a principal or for the row's own audience, as :func:`row_text`. A
    computed cell that fails has no text; the names of those too large to
    compute are added to ``too_large`` for a caller that tells them from empty.
    ``used`` receives the rows the values were made from (related, rolled up).
    """
    if principal is not None:
        found = await get_row(session, principal, row_id, in_trash=None)
        reader = Reader(principal)
        page = found.page
    else:
        loaded = await session.get(Page, row_id)
        if loaded is None or loaded.kind is not PageKind.ROW:
            raise not_found("Row")
        page = loaded
        reader = Reader(project_id=page.project_id, level_rank=page.level_rank, shown_to=shown_to)
    record = (await session.execute(rows_select().where(Page.id == page.id))).one()
    row = row_from(record)
    schema = Schema((await load_database(session, row.database_id)).properties)
    computer = Computer(session, reader)
    computer.use_schema(row.database_id, schema)
    computer.remember([row])
    await computer.prepare([row], schema)
    values = []
    for prop in schema.active:
        if prop.type is T.TITLE:
            continue
        if principal is None and reads_other_content(schema, prop):
            continue
        value = await computer.text(row, schema, prop)
        # An unchecked box is the empty value of a checkbox.
        if value and not (prop.type is T.CHECKBOX and not fitting_value(row, prop)):
            values.append((prop.name, value))
        elif too_large is not None and prop.type in COMPUTED:
            try:
                await computer.value(row, schema, prop)
            except formula.FormulaError as error:
                if error.code == TOO_LARGE:
                    too_large.append(prop.name)
    if used is not None:
        used.take(computer)
    return title_line(row.title), values


_ANY_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


async def _with_ids(session: AsyncSession, row_ids: Collection[uuid.UUID]) -> list[tuple]:
    """The rows among these pages, each with every id it holds: its people are among them."""
    found = await session.execute(
        select(
            Page.id,
            Page.content_text,
            Page.memory_sync_requested_at,
            Page.created_by_id,
            Page.updated_by_id,
            DatabaseRow.values,
        )
        .outerjoin(DatabaseRow, DatabaseRow.id == Page.id)
        .where(matches_ids(Page.id, row_ids), Page.kind == PageKind.ROW)
    )
    return [
        (
            row,
            {uuid.UUID(value) for value in _ANY_ID.findall(json.dumps(row.values or {}))}
            | {row.created_by_id, row.updated_by_id} - {None},
        )
        for row in found.all()
    ]


async def texts_for(
    session: AsyncSession, principals: Sequence[Principal], row_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str | None]:
    """The text of the mirrors of these rows as external people read it: None where it is the
    one stored, and nothing at all for everybody else."""
    readers = await people.outside(session, principals) if row_ids else []
    if not readers:
        return {}
    named = await _with_ids(session, row_ids)
    unknown = await _unknown_to_any(session, readers, set().union(*(ids for _, ids in named)))
    texts: dict[uuid.UUID, str | None] = {}
    for row, ids in named:
        texts[row.id] = None
        # A mirror that waits may still hold who was there before.
        if ids & unknown or row.memory_sync_requested_at is not None:
            text = await row_text(session, row.id, shown_to=readers)
            texts[row.id] = "\n\n".join(part for part in (text, row.content_text) if part)
    return texts


async def _unknown_to_any(
    session: AsyncSession, readers: Sequence[Principal], ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    unknown: set[uuid.UUID] = set()
    for reader in readers:
        unknown |= await people.unknown(session, reader, ids)
    return unknown


# --- What was written from rows ----------------------------------------------


async def _pages_of(
    session: AsyncSession, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """The page behind each id, of a page or of an item of the memory."""
    mirrors = await session.execute(
        select(MemoryItem.id, MemoryItem.external_id).where(
            matches_ids(MemoryItem.id, ids),
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
        )
    )
    return {id_: id_ for id_ in ids} | {id_: uuid.UUID(page_id) for id_, page_id in mirrors}


async def with_people(
    session: AsyncSession, principals: Sequence[Principal], provenance: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The sources of a text (``syna.ask.provenance``), those that are rows with the people
    they name to these readers, and those they are said to have named before: what
    :func:`people_lost` compares later."""
    provenance = list(provenance)
    pages = await _pages_of(session, {uuid.UUID(entry["id"]) for entry in provenance})
    named = {row.id: ids for row, ids in await _with_ids(session, set(pages.values()))}
    if not named:
        return provenance
    readers = await people.outside(session, principals)
    ids = set(
        await session.scalars(select(User.id).where(User.id.in_(set().union(*named.values()))))
    )
    ids -= await _unknown_to_any(session, readers, ids)
    return [
        entry | {"people": sorted({*entry.get("people", ()), *map(str, named[page_id] & ids)})}
        if (page_id := pages[uuid.UUID(entry["id"])]) in named
        else entry
        for entry in provenance
    ]


async def people_lost(
    session: AsyncSession, principals: Sequence[Principal], provenance: Iterable[dict[str, Any]]
) -> set[uuid.UUID]:
    """The sources of a text (:func:`with_people`) that named somebody one of these readers
    may not know of now, or that do not say whom they named."""
    readers = await people.outside(session, principals)
    if not readers:
        return set()
    told: dict[uuid.UUID, set[uuid.UUID]] = {}
    silent: set[uuid.UUID] = set()
    for entry in provenance:
        if "people" in entry:
            told.setdefault(uuid.UUID(entry["id"]), set()).update(map(uuid.UUID, entry["people"]))
        else:
            silent.add(uuid.UUID(entry["id"]))
    pages = await _pages_of(session, silent)
    rows = {row.id for row, _ in await _with_ids(session, set(pages.values()))}
    unknown = await _unknown_to_any(session, readers, set().union(*told.values()))
    return {id_ for id_, ids in told.items() if ids & unknown} | {
        id_ for id_ in silent if pages[id_] in rows
    }


def title_line(title: str | None) -> str:
    """The title of a row as its text starts with it (:func:`row_text`)."""
    return title or "Untitled"


# --- Templates --------------------------------------------------------------


async def list_templates(session: AsyncSession, database_id: uuid.UUID) -> list[DatabaseTemplate]:
    templates = await session.scalars(
        select(DatabaseTemplate)
        .where(DatabaseTemplate.database_id == database_id)
        .order_by(DatabaseTemplate.position, DatabaseTemplate.created_at, DatabaseTemplate.id)
    )
    return list(templates)


async def get_template(
    session: AsyncSession, database: DatabaseAccess, template_id: uuid.UUID
) -> DatabaseTemplate:
    template = await session.get(DatabaseTemplate, template_id, populate_existing=True)
    if template is None or template.database_id != database.id:
        raise not_found("Template")
    return template


def _template_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned or len(cleaned) > 120:
        raise invalid("A template name has 1 to 120 characters")
    return cleaned


async def _template_values(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    schema: Schema,
    values: Mapping[str, Any],
    held: Mapping[str, Any],
) -> dict[str, Any]:
    cleaned, _ = clean_input(schema, values)
    await check_references(
        session,
        principal,
        database.page.workspace_id,
        schema,
        cleaned,
        project_id=database.page.project_id,
        held=held,
    )
    return {key: value for key, value in cleaned.items() if not is_empty(value)}


async def save_template(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    template: DatabaseTemplate | None,
    changes: Mapping[str, Any],
) -> DatabaseTemplate:
    """Create a template (``template`` is None) or change the fields given in ``changes``."""
    permissions.ensure_role(database.access, Role.EDITOR)
    if changes.get("values") is not None:
        locked = await load_database(session, database.id, for_share=True)
        schema = Schema(locked.properties)
        if template is not None:
            template = await get_template(session, database, template.id)
    if template is None:
        position = await session.scalar(
            select(func.coalesce(func.max(DatabaseTemplate.position), -1) + 1).where(
                DatabaseTemplate.database_id == database.id
            )
        )
        template = DatabaseTemplate(
            database_id=database.id, position=position or 0, created_by_id=database.access.user_id
        )
        template.name = _template_name(changes.get("name") or "")
        session.add(template)
    elif changes.get("name") is not None:
        template.name = _template_name(changes["name"])
    title_prop = Property(TITLE_ID, "Title", T.TITLE)
    if changes.get("title") is not None:
        template.title = clean_value(title_prop, changes["title"])
    if "icon" in changes:
        template.icon = changes["icon"]
    if changes.get("body") is not None:
        template.body = changes["body"]
    if changes.get("values") is not None:
        stored = template.values or {}
        values = await _template_values(
            session, principal, database, schema, changes["values"], stored
        )
        # The editor replaces what they see: links they cannot read stay as they were.
        shown = await visible_values(
            session, Reader(principal), schema, stored, project_id=database.page.project_id
        )
        for key, value in stored.items():
            prop = schema.get(key, deleted=True)
            if prop is None or prop.type not in REFERENCE_TYPES:
                continue
            hidden = [item for item in _ids(value) if item not in shown.get(key, [])]
            if hidden:
                values[key] = list(dict.fromkeys([*values.get(key, []), *hidden]))
        template.values = values
    await session.flush()
    await events.emit(
        session,
        "database_template.save",
        workspace_id=database.page.workspace_id,
        target_type="database_template",
        target_id=template.id,
        metadata={"database_id": database.id},
        payload={"name": template.name},
    )
    return template


async def save_row_as_template(
    session: AsyncSession,
    principal: Principal,
    found: RowAccess,
    database: DatabaseAccess,
    *,
    name: str | None = None,
    template_id: uuid.UUID | None = None,
) -> DatabaseTemplate:
    """Keep the page of a row as what the rows of a template start with: a new template, or
    ``template_id`` with its content replaced.

    Everyone who reads the database reads its templates and the rows made from them, so a
    row that fewer people read, or whose text depends on other sources, is refused. A view
    that belongs to the page of the row stays there: its block shows the database's own views.
    Flush the realtime room of the row first.
    """
    permissions.ensure_role(database.access, Role.EDITOR)
    await pages.lock_tree(session, found.page.project_id)
    await session.execute(select(Page.id).where(Page.id == found.id).with_for_update(read=True))
    found = await get_row(session, principal, found.id, Role.EDITOR)
    database = await get_database(session, principal, database.id, Role.EDITOR)
    if (
        found.page.level_rank > database.page.level_rank
        or found.page.audience_id != database.page.audience_id
    ):
        raise conflict("Fewer people can read this row than the database: it cannot be a template")
    if found.page.has_inserted_answer or await session.scalar(
        select(dependencies.has_inputs(found.id))
    ):
        raise conflict("The text of this row depends on other sources: it cannot be a template")
    if template_id is not None:
        template = await get_template(session, database, template_id)
        if name is not None:
            template.name = _template_name(name)
    else:
        template = await save_template(
            session, principal, database, None, {"name": name or "", "icon": found.page.icon}
        )
    state = await session.scalar(select(Page.state).where(Page.id == found.id))
    owned = await session.scalars(select(DatabaseView.id).where(DatabaseView.page_id == found.id))
    template.state = (
        document.for_copy(state, views={str(view_id): "" for view_id in owned}).get_update()
        if state
        else None
    )
    template.body = ""
    await session.flush()
    return template


async def delete_template(
    session: AsyncSession, database: DatabaseAccess, template: DatabaseTemplate
) -> None:
    permissions.ensure_role(database.access, Role.EDITOR)
    await hold.ensure_not_held(session, database.page.workspace_id)
    await events.emit(
        session,
        "database_template.delete",
        workspace_id=database.page.workspace_id,
        target_type="database_template",
        target_id=template.id,
        metadata={"database_id": database.id},
    )
    await session.delete(template)
    await session.flush()
