"""Databases kept for some people of the project, and rows for who they are assigned to.

An admin of the project names the person properties that decide (``Database.restricted_by``).
Each row then has an audience of its own (``syna.audiences``), the one its page, its
sub-pages, its mirror in the memory and the files uploaded to it carry: the people in those
properties, who created the row and the admins of the project. The audience only narrows: the
project and the level of the row still have to allow the person.

An admin can also keep the whole database for some people (``Database.restricted_to``), them
and the admins of the project. Its page then has an audience too, which its rows and what is
in them carry when no property decides; when one does, only people of both read a row. A row
starts in the audience of its database, so that it is never open for lack of a change here.

The audience follows the row in the transaction of every change: of its values, of the
setting, and of who is in the workspace, in the project and with which role.
"""

import itertools
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import dataclass

from fastapi import status
from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    and_,
    case,
    cast,
    delete,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions, realtime
from syna.audiences.models import Audience, AudienceMember
from syna.audiences.service import list_audience_members
from syna.databases.access import DatabaseAccess, load_database
from syna.databases.models import Database, DatabaseRow, DatabaseTemplate
from syna.databases.properties import PropertyType, Schema, invalid
from syna.db import matches_ids
from syna.errors import ApiError
from syna.memory import service as memory
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import service as pages
from syna.pages.models import PRIVATE_PAGE_KINDS, Page, PageKind, PageReference, ReferenceTarget
from syna.storage.models import Attachment, AttachmentPurpose
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import ProjectMember, Role, WorkspaceMember

MAX_PROPERTIES = 10
_BATCH = 500
# How far down what is in a page is looked for.
_DEEPEST = 200
# How many pages one event says are read by other people.
_ANNOUNCED = 5000
# Files uploaded to a row, as opposed to the project's own files a row may point to.
_ROW_FILES = (AttachmentPurpose.PAGE, AttachmentPurpose.COVER, AttachmentPurpose.IMPORT_ASSET)


async def set_restricted(
    session: AsyncSession, found: DatabaseAccess, property_ids: list[str] | None
) -> None:
    """Limit the rows to the people in these properties, or open them again with ``None``."""
    permissions.ensure_browser_session(found.principal)
    permissions.ensure_role(found.access, Role.ADMIN)
    database = await load_database(session, found.id, for_update=True)
    await _hold_kept(session, found.page.workspace_id)
    if property_ids is not None:
        schema = Schema(database.properties)
        property_ids = list(dict.fromkeys(property_ids))
        if not 0 < len(property_ids) <= MAX_PROPERTIES:
            raise invalid(f"Choose from 1 to {MAX_PROPERTIES} person properties")
        for property_id in property_ids:
            prop = schema.get(property_id)
            if prop is None or prop.deleted_at or prop.type is not PropertyType.PERSON:
                raise invalid("Only a person property decides who reads a row")
        await _ensure_restrictable(session, found.id)
    if property_ids == database.restricted_by:
        return
    database.restricted_by = property_ids
    database.schema_version += 1
    await session.flush()
    await events.emit(
        session,
        "database.change_row_access",
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        metadata={"private": property_ids is not None},
    )
    await sync(session, found.id, reopen=property_ids is None)
    if property_ids is None:
        await _check_opened(session, found.page)


async def set_people(
    session: AsyncSession, found: DatabaseAccess, user_ids: Collection[uuid.UUID] | None
) -> None:
    """Keep the database for these people and the admins, or open it again with ``None``."""
    permissions.ensure_browser_session(found.principal)
    permissions.ensure_role(found.access, Role.ADMIN)
    # No page is made in the database, or moved, until its readers are settled.
    await pages.lock_tree(session, found.page.project_id)
    database = await load_database(session, found.id, for_update=True)
    await _hold_kept(session, found.page.workspace_id)
    page = await session.get_one(Page, found.id, populate_existing=True)
    people = None if user_ids is None else sorted(str(user_id) for user_id in set(user_ids))
    if people == database.restricted_to:
        return
    if user_ids is not None:
        if page.audience_id is not None and database.restricted_to is None:
            raise ApiError(status.HTTP_409_CONFLICT, "page.private", "This database is private")
        readers = await permissions.readers_of(
            session, page.workspace_id, page.project_id, page.level_rank, set(user_ids)
        )
        if not set(user_ids) <= readers:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "page.private_ineligible",
                "Everyone selected must have project access and sufficient clearance",
            )
        await _ensure_restrictable(session, found.id)
        for refuse in given_away:
            await refuse(session, found.id)
    before = database.restricted_to
    database.restricted_to = people
    database.schema_version += 1
    await session.flush()
    await events.emit(
        session,
        "database.change_people",
        workspace_id=page.workspace_id,
        target_type="database",
        target_id=page.id,
        metadata={
            "private": people is not None,
            "people": None if people is None else len(people),
            "people_before": None if before is None else len(before),
        },
    )
    await sync_people(session, page.id)
    if people is None:
        await _check_opened(session, page)


async def _hold_kept(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Before any row is locked: a change of people holds the pages kept for some first, and
    then works out the rows of the databases in them."""
    from syna.pages import new_readers

    await new_readers.hold(session, workspace_id)


async def _check_opened(session: AsyncSession, page: Page) -> None:
    """More people read the rows of the database: those made from content that some of them
    do not read are kept for the others (``syna.pages.new_readers``)."""
    from syna.pages import new_readers

    overview = permissions.workspace_access_overview(page.workspace_id).subquery()
    readers = await session.scalars(
        select(overview.c.user_id).where(overview.c.project_id == page.project_id)
    )
    await new_readers.recheck(session, page.workspace_id, set(readers))


# Refuse to keep for some people a database that was given to others (``syna.grants``).
given_away: list[Callable[[AsyncSession, uuid.UUID], Awaitable[None]]] = []


async def sync_people(session: AsyncSession, database_id: uuid.UUID) -> None:
    """Give the database, then its rows, the readers they have now."""
    await session.flush()
    restricted_to = await session.scalar(
        select(Database.restricted_to).where(Database.id == database_id)
    )
    page = await session.get_one(Page, database_id, populate_existing=True)
    if page.audience_id in set(await session.scalars(_withdrawn(page.workspace_id))):
        return
    old = await session.scalar(select(Audience.id).where(Audience.row_id == database_id))
    limit_id = await above(session, database_id)
    if restricted_to is None:
        if old is None:
            return
        carried = list(await session.scalars(select(Page.id).where(Page.audience_id == old)))
        await _release(session, [old], limit_id)
        # The rows a property limits get their files back.
        await sync(session, database_id)
        await _announce(session, page, carried, private=limit_id is not None)
        await _refresh(session, page, None)
        return
    wanted = await _members(
        session, page, {uuid.UUID(i) for i in restricted_to} | await _admins(session, page)
    )
    if limit_id is not None:
        wanted &= await list_audience_members(session, limit_id)
    audience_id = old
    if audience_id is None:
        audience_id = uuid.uuid4()
        await session.execute(
            insert(Audience).values(
                id=audience_id, workspace_id=page.workspace_id, row_id=database_id
            )
        )
    current = set(
        await session.scalars(
            select(AudienceMember.user_id).where(AudienceMember.audience_id == audience_id)
        )
    )
    if wanted - current:
        await session.execute(
            insert(AudienceMember),
            [
                {"workspace_id": page.workspace_id, "audience_id": audience_id, "user_id": user_id}
                for user_id in wanted - current
            ],
        )
    if current - wanted:
        await session.execute(
            delete(AudienceMember).where(
                AudienceMember.audience_id == audience_id,
                AudienceMember.user_id.in_(current - wanted),
            )
        )
    placed = page.audience_id == audience_id
    if not placed:
        await _place(session, [database_id], audience_id)
        await _align_files(session, {database_id: audience_id}, database_id)
    await sync(session, database_id, files=not placed)
    if old is None:
        await _announce(session, page, [database_id], private=True)
    elif current - wanted:
        # What carries the audience of the database loses the same readers.
        carried = await session.scalars(select(Page.id).where(Page.audience_id == audience_id))
        await _announce(session, page, list(carried), private=True)
    if old is None or current != wanted:
        await _refresh(session, page, None if old is None else current ^ wanted)


def has_own_audience() -> ColumnElement[bool]:
    """Whether ``Page`` is read by people of its own. In a database that no property limits,
    such a row is kept for who reads what it was made from (``syna.pages.new_readers``), or,
    brought in from another product, for who read it there: rows with the same readers share
    that audience, which is not the one of their database."""
    database = aliased(Page)
    limit = (
        select(database.audience_id)
        .where(database.id == Page.parent_id)
        # Two levels down, the page is not found by itself.
        .correlate(Page)
        .scalar_subquery()
    )
    return exists().where(
        Audience.id == Page.audience_id,
        or_(
            Audience.row_id == Page.id,
            and_(
                Audience.row_id.is_(None),
                Audience.closed_at.is_(None),
                Page.audience_id.is_distinct_from(limit),
            ),
        ),
    )


def _withdrawn(workspace_id: uuid.UUID):
    """The audiences of what was closed to everyone (``syna.pages.privacy``): it stays closed."""
    return select(Audience.id).where(
        Audience.workspace_id == workspace_id, Audience.closed_at.is_not(None)
    )


async def _limit(
    session: AsyncSession, database_id: uuid.UUID
) -> tuple[uuid.UUID | None, set[uuid.UUID] | None]:
    """The audience of the database and who is in it, when it is kept for some people."""
    audience_id = await session.scalar(select(Page.audience_id).where(Page.id == database_id))
    if audience_id is None:
        return None, None
    return audience_id, set(
        await session.scalars(
            select(AudienceMember.user_id).where(AudienceMember.audience_id == audience_id)
        )
    )


def ensure_not_deciding(database: Database, property_id: str) -> None:
    """Deleting or converting a property that decides who reads the rows is refused."""
    if property_id in (database.restricted_by or []):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "database.property_decides_access",
            "This property decides who reads the rows: change the access to the rows first",
        )


def _tree(row_ids: Collection[uuid.UUID] | Select, *, private: bool = True):
    """``(id, row_id)`` of the rows and of everything below them; without ``private``, not
    the pages somebody keeps for themselves or for some people."""
    tree = (
        select(Page.id, Page.id.label("row_id"))
        .where(matches_ids(Page.id, row_ids))
        .cte(recursive=True)
    )
    child = aliased(Page)
    below = select(child.id, tree.c.row_id).where(child.parent_id == tree.c.id)
    if not private:
        below = below.where(
            or_(
                child.audience_id.is_(None),
                child.audience_id.in_(select(Audience.id).where(Audience.row_id.is_not(None))),
            )
        )
    return tree.union(below)


async def _ensure_restrictable(session: AsyncSession, database_id: uuid.UUID) -> None:
    rows = select(Page.id).where(Page.parent_id == database_id, Page.kind == PageKind.ROW)
    tree = _tree(rows)
    if await session.scalar(
        select(
            or_(
                exists()
                .where(Page.id == tree.c.id, tree.c.id != tree.c.row_id)
                .where(Page.kind.not_in(PRIVATE_PAGE_KINDS)),
                exists().where(Whiteboard.parent_page_id == tree.c.id),
            )
        )
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "database.rows_hold_shared",
            "Some rows hold whiteboards or databases, which stay open to the project: "
            "move them out of the rows first",
        )
    # Kept for who reads what they were made from (``syna.pages.new_readers``).
    if await session.scalar(
        select(Page.id)
        .join(Database, Database.id == Page.parent_id)
        .where(
            Database.id == database_id,
            Database.restricted_by.is_(None),
            Page.kind == PageKind.ROW,
            has_own_audience(),
        )
        .limit(1)
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "content.source_audience",
            "Some rows were made from content that not everyone here can read",
        )


async def _admins(session: AsyncSession, page: Page) -> set[uuid.UUID]:
    """Who administers the project, suspended or not: the audience only narrows."""
    manager = WorkspaceMember.role.in_((Role.OWNER, Role.ADMIN))
    return set(
        await session.scalars(
            select(WorkspaceMember.user_id)
            .outerjoin(
                ProjectMember,
                and_(
                    ProjectMember.project_id == page.project_id,
                    ProjectMember.user_id == WorkspaceMember.user_id,
                ),
            )
            .where(
                WorkspaceMember.workspace_id == page.workspace_id,
                or_(manager, ProjectMember.role.in_((Role.OWNER, Role.ADMIN))),
            )
        )
    )


async def sync(
    session: AsyncSession,
    database_id: uuid.UUID,
    row_ids: Iterable[uuid.UUID] | None = None,
    *,
    files: bool = True,
    reopen: bool = False,
) -> None:
    """Give the rows (all of them without ``row_ids``) the readers they have now. Without
    ``files``, for a change of people only, those of a row that has its audience already are
    not looked for. Where no property decides, a row with an audience of its own is kept for
    who reads what it was made from (``syna.pages.new_readers``) and stays so: ``reopen`` is
    for the rows a property limited until now."""
    await session.flush()
    restricted_by = await session.scalar(
        select(Database.restricted_by).where(Database.id == database_id)
    )
    limit_id, limit = await _limit(session, database_id)
    chosen = select(Page.id).where(
        Page.parent_id == database_id,
        Page.kind == PageKind.ROW,
        or_(
            Page.audience_id.is_(None),
            Page.audience_id.not_in(
                select(Audience.id).where(
                    Audience.id == Page.audience_id, Audience.closed_at.is_not(None)
                )
            ),
        ),
    )
    if restricted_by is None:
        # Nothing to do for the rows that are read like their database.
        chosen = chosen.where(Page.audience_id.is_distinct_from(limit_id))
        if not reopen:
            chosen = chosen.where(~has_own_audience())
    if row_ids is not None:
        row_ids = list(row_ids)
        chosen = chosen.where(matches_ids(Page.id, row_ids))
        if restricted_by is None and limit_id is not None:
            # Written: they may show files that were not in them yet.
            await _align_written(session, database_id, row_ids, limit_id)
    ids = list(await session.scalars(chosen.order_by(Page.id)))
    if not ids:
        return
    database = await session.get_one(Page, database_id)
    if restricted_by is None:
        opened: list[uuid.UUID] = []
        for batch in itertools.batched(ids, _BATCH):
            opened += await _open(session, database, batch, limit_id)
        await _announce(session, database, opened, private=limit_id is not None)
        await _refresh(session, database, None)
        return
    admins = await _admins(session, database)
    people: set[uuid.UUID] | None = set()
    narrowed: list[uuid.UUID] = []
    for batch in itertools.batched(ids, _BATCH):
        fewer, touched = await _restrict(
            session, database, batch, restricted_by, admins, limit_id, limit, files=files
        )
        narrowed += fewer
        people = None if people is None or touched is None else people | touched
    await _announce(session, database, narrowed, private=True)
    await _refresh(session, database, people)


async def _align_written(
    session: AsyncSession, database_id: uuid.UUID, row_ids: list[uuid.UUID], limit_id: uuid.UUID
) -> None:
    for batch in itertools.batched(row_ids, _BATCH):
        placed = await session.scalars(
            select(Page.id).where(matches_ids(Page.id, batch), Page.audience_id == limit_id)
        )
        if written := dict.fromkeys(placed, limit_id):
            await _align_files(session, written, database_id)


async def _restrict(
    session: AsyncSession,
    database: Page,
    row_ids: tuple[uuid.UUID, ...],
    restricted_by: list[str],
    admins: set[uuid.UUID],
    limit_id: uuid.UUID | None,
    limit: set[uuid.UUID] | None,
    *,
    files: bool,
) -> tuple[list[uuid.UUID], set[uuid.UUID] | None]:
    """Returns the pages fewer people read, and who reads other rows than before: ``None`` for
    everyone in the project."""
    rows = (
        await session.execute(
            select(
                Page.id,
                Page.created_by_id,
                # Its own: a new row still carries the audience of the database, if any.
                Audience.id.label("audience_id"),
                DatabaseRow.values,
            )
            .outerjoin(DatabaseRow, DatabaseRow.id == Page.id)
            .outerjoin(Audience, and_(Audience.id == Page.audience_id, Audience.row_id == Page.id))
            .where(matches_ids(Page.id, row_ids))
            .order_by(Page.id)
            .with_for_update(of=Page)
        )
    ).all()
    wanted: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row in rows:
        people = {
            uuid.UUID(person)
            for property_id in restricted_by
            for person in (row.values or {}).get(property_id) or []
        }
        wanted[row.id] = people | admins | ({row.created_by_id} if row.created_by_id else set())
        if limit is not None:
            wanted[row.id] &= limit
    members = await _members(session, database, set().union(*wanted.values()))
    new = {row.id: uuid.uuid4() for row in rows if row.audience_id is None}
    if new:
        await session.execute(
            insert(Audience),
            [
                {"id": audience_id, "workspace_id": database.workspace_id, "row_id": row_id}
                for row_id, audience_id in new.items()
            ],
        )
    audience_of = {row.id: row.audience_id or new[row.id] for row in rows}
    current: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for audience_id, user_id in await session.execute(
        select(AudienceMember.audience_id, AudienceMember.user_id).where(
            AudienceMember.audience_id.in_(audience_of.values())
        )
    ):
        current[audience_id].add(user_id)
    added, removed, touched = [], [], set()
    lost: dict[uuid.UUID, uuid.UUID | None] = {}
    for row_id, audience_id in audience_of.items():
        now, then = wanted[row_id] & members, current[audience_id]
        added += [
            {"workspace_id": database.workspace_id, "audience_id": audience_id, "user_id": user_id}
            for user_id in now - then
        ]
        gone = then - now
        removed += [
            (AudienceMember.audience_id == audience_id) & AudienceMember.user_id.in_(gone)
        ] * bool(gone)
        if gone:
            lost[row_id] = audience_id
        if row_id not in new:
            touched |= now ^ then
    if added:
        await session.execute(insert(AudienceMember), added)
    if removed:
        await session.execute(delete(AudienceMember).where(or_(*removed)))
    narrowed = list(await _inside(session, lost)) if lost else []
    if new:
        inside = await _inside(session, {row_id: audience_of[row_id] for row_id in new})
        await _carry(session, inside)
        narrowed += inside
    aligned = audience_of if files else {row_id: audience_of[row_id] for row_id in new}
    if aligned:
        await _align_files(session, await _inside(session, aligned), database.id, limit_id)
    return narrowed, None if new else touched


async def _members(
    session: AsyncSession, page: Page, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Guests and people who left are in no audience, whatever still names them."""
    return set(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == page.workspace_id,
                WorkspaceMember.user_id.in_(user_ids),
                WorkspaceMember.role != Role.GUEST,
            )
        )
    )


async def _open(
    session: AsyncSession,
    database: Page,
    row_ids: tuple[uuid.UUID, ...],
    limit_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """Have the rows read like their database: by the project, or by who it is kept for.
    Returns them with the pages in them."""
    old = list(
        await session.scalars(select(Audience.id).where(matches_ids(Audience.row_id, row_ids)))
    )
    audience_of = dict.fromkeys(row_ids, limit_id)
    inside = await _inside(session, audience_of)
    await _carry(session, inside)
    if limit_id is not None:
        await _align_files(session, inside, database.id)
    await _release(session, old, limit_id)
    return list(inside)


async def _release(
    session: AsyncSession, old: list[uuid.UUID], audience_id: uuid.UUID | None
) -> None:
    """Put what is still in these audiences in the other one, and end them."""
    from syna.messaging.models import Conversation

    # A page moved out of its row kept the readers of the row.
    await session.execute(
        update(Page).where(matches_ids(Page.audience_id, old)).values(audience_id=audience_id)
    )
    for model in (Attachment, Conversation):
        await session.execute(
            update(model)
            .where(matches_ids(model.audience_id, old))
            .values(audience_id=audience_id)
            .execution_options(synchronize_session=False)
        )
    await memory.set_audience_at_once(
        session, matches_ids(MemoryItem.audience_id, old), audience_id
    )
    await session.execute(delete(Audience).where(matches_ids(Audience.id, old)))


async def _inside(
    session: AsyncSession, audience_of: dict[uuid.UUID, uuid.UUID | None]
) -> dict[uuid.UUID, uuid.UUID | None]:
    """The rows and the pages in them, each with the audience of its row."""
    tree = _tree(list(audience_of), private=False)
    return {
        page_id: audience_of[row_id]
        for page_id, row_id in await session.execute(select(tree.c.id, tree.c.row_id))
    }


async def _carry(session: AsyncSession, inside: dict[uuid.UUID, uuid.UUID | None]) -> None:
    """Put the pages of the rows (``_inside``), their conversations and what the memory keeps
    of them in the audience. A page somebody keeps private below a row stays as it is."""
    carried: dict[uuid.UUID | None, list[uuid.UUID]] = defaultdict(list)
    for page_id, audience_id in inside.items():
        carried[audience_id].append(page_id)
    for audience_id, ids in carried.items():
        await _place(session, ids, audience_id)


async def carry(session: AsyncSession, page: Page, audience_id: uuid.UUID) -> list[uuid.UUID]:
    """Put a page and what is read like it in an audience. Returns them. What has readers of
    its own, with what is in it, keeps them: a row limited to its people, a page kept for
    others. ``inside`` finds it, to take from it who does not read the page."""
    tree = select(Page.id).where(Page.id == page.id).cte(recursive=True)
    child = aliased(Page)
    tree = tree.union(
        select(child.id).where(
            child.parent_id == tree.c.id,
            child.audience_id.is_not_distinct_from(page.audience_id),
        )
    )
    inside = list(await session.scalars(select(tree.c.id)))
    await _carry(session, dict.fromkeys(inside, audience_id))
    return inside


@dataclass(frozen=True, slots=True)
class Own:
    """A page read by people of its own, or whose rows are, below others that are kept."""

    id: uuid.UUID
    # Kept for some people, by who administers the database (``Database.restricted_to``).
    limited_to: bool
    # A property limits its rows (``Database.restricted_by``).
    limited_by: bool


async def inside(session: AsyncSession, audience_ids: Collection[uuid.UUID]) -> list[Own]:
    """What has readers of its own among the pages of these audiences and all that is in them,
    each after what it is in."""
    tree = (
        select(Page.id, literal(0).label("depth"))
        .where(matches_ids(Page.audience_id, audience_ids))
        .cte(recursive=True)
    )
    child, parent = aliased(Page), aliased(Database)
    tree = tree.union(
        select(child.id, tree.c.depth + 1).where(
            child.parent_id == tree.c.id, tree.c.depth < _DEEPEST
        )
    )
    rows = await session.execute(
        select(
            Page.id,
            func.coalesce(func.bool_or(Database.restricted_to.is_not(None)), False),
            func.coalesce(func.bool_or(Database.restricted_by.is_not(None)), False),
        )
        .join(tree, tree.c.id == Page.id)
        .outerjoin(Database, Database.id == Page.id)
        .outerjoin(Audience, Audience.id == Page.audience_id)
        .outerjoin(parent, parent.id == Page.parent_id)
        .where(
            Audience.closed_at.is_(None),
            # The rows a property limits are worked out with their database.
            parent.restricted_by.is_(None),
            or_(
                Audience.row_id == Page.id,
                Database.restricted_to.is_not(None),
                Database.restricted_by.is_not(None),
            ),
        )
        .group_by(Page.id)
        .order_by(func.max(tree.c.depth), Page.id)
    )
    return [Own(*row) for row in rows]


async def above(session: AsyncSession, page_id: uuid.UUID) -> uuid.UUID | None:
    """The audience of what the page is in, when that is kept for some people: nobody else
    reads the page."""
    parent = aliased(Page)
    return await session.scalar(
        select(Audience.id)
        .join(parent, parent.audience_id == Audience.id)
        .join(Page, Page.parent_id == parent.id)
        .where(Page.id == page_id, Audience.row_id.is_not(None), Audience.closed_at.is_(None))
    )


async def _place(
    session: AsyncSession, ids: list[uuid.UUID], audience_id: uuid.UUID | None
) -> None:
    from syna.messaging.models import Conversation

    await session.execute(
        update(Page).where(matches_ids(Page.id, ids)).values(audience_id=audience_id)
    )
    await session.execute(
        update(Conversation)
        .where(matches_ids(Conversation.page_id, ids))
        .values(audience_id=audience_id)
    )
    await memory.set_audience_at_once(
        session,
        and_(
            MemoryItem.kind == MemoryKind.PAGE,
            matches_ids(MemoryItem.external_id, [str(page_id) for page_id in ids]),
        ),
        audience_id,
    )


async def _align_files(
    session: AsyncSession,
    audience_of: Mapping[uuid.UUID, uuid.UUID | None],
    database_id: uuid.UUID,
    limit_id: uuid.UUID | None = None,
) -> None:
    """The files uploaded to a row, or to a page in it, are read by who reads the row. One that
    a page outside the database shows too, or of the project's own files, stays as it is; so
    does one that several rows show, unless the database is kept for some people."""
    from syna.sharing.content import attachment_ids

    limited = await session.scalar(select(Page.audience_id).where(Page.id == database_id))
    unplaced = or_(Attachment.audience_id.is_(None), Attachment.audience_id == limit_id)
    item = func.jsonb_each(DatabaseRow.values).table_valued("key", "value").lateral()
    held = func.jsonb_each(DatabaseTemplate.values).table_valued("key", "value").lateral()
    in_values = (
        select(DatabaseRow.id, Attachment.id)
        .select_from(DatabaseRow)
        .join(item, true())
        .join(Attachment, item.c.value.op("@>")(func.to_jsonb(cast(Attachment.id, Text))))
    )
    row_ids = list(audience_of)
    files: dict[uuid.UUID, dict[uuid.UUID | None, None]] = defaultdict(dict)
    candidates = [
        in_values.where(
            matches_ids(DatabaseRow.id, row_ids),
            func.jsonb_typeof(item.c.value) == "array",
            Attachment.workspace_id
            == select(Page.workspace_id).where(Page.id == DatabaseRow.id).scalar_subquery(),
            unplaced,
            Attachment.purpose.in_(_ROW_FILES),
        ),
        select(PageReference.page_id, Attachment.id)
        .join(Attachment, Attachment.id == PageReference.target_id)
        .where(
            matches_ids(PageReference.page_id, row_ids),
            PageReference.target_type == ReferenceTarget.ATTACHMENT,
            unplaced,
            Attachment.purpose.in_(_ROW_FILES),
        ),
        select(Page.id, Attachment.id)
        .join(Attachment, Attachment.id == Page.cover_attachment_id)
        .where(matches_ids(Page.id, row_ids), unplaced),
        # What the templates of the database give to new rows.
        select(DatabaseTemplate.database_id, Attachment.id)
        .select_from(DatabaseTemplate)
        .join(held, true())
        .join(Attachment, held.c.value.op("@>")(func.to_jsonb(cast(Attachment.id, Text))))
        .where(
            matches_ids(DatabaseTemplate.database_id, row_ids),
            func.jsonb_typeof(held.c.value) == "array",
            Attachment.workspace_id
            == select(Page.workspace_id)
            .where(Page.id == DatabaseTemplate.database_id)
            .scalar_subquery(),
            unplaced,
            Attachment.purpose.in_(_ROW_FILES),
        ),
    ]
    for statement in candidates:
        for row_id, file_id in await session.execute(statement):
            files[file_id][audience_of[row_id]] = None
    # The references of a page are kept by a job: its content says what was added just now.
    shown: dict[uuid.UUID, set[uuid.UUID]] = {
        page_id: attachment_ids(content)
        for page_id, content in await session.execute(
            select(Page.id, Page.content_json).where(
                matches_ids(Page.id, row_ids),
                cast(Page.content_json, Text).contains("/attachments/"),
            )
        )
    }
    placeable = set(
        await session.scalars(
            select(Attachment.id).where(
                matches_ids(Attachment.id, set().union(*shown.values())),
                unplaced,
                Attachment.purpose.in_(_ROW_FILES),
            )
        )
    )
    for page_id, file_ids in shown.items():
        for file_id in file_ids & placeable:
            files[file_id][audience_of[page_id]] = None
    if not files:
        return
    tree = _tree([database_id])
    elsewhere: dict[uuid.UUID, set[bool]] = defaultdict(set)
    for file_id, here in await session.execute(
        select(PageReference.target_id, PageReference.page_id.in_(select(tree.c.id))).where(
            PageReference.target_type == ReferenceTarget.ATTACHMENT,
            PageReference.target_id.in_(files),
            PageReference.page_id.not_in(row_ids),
        )
    ):
        elsewhere[file_id].add(here)
    for file_id, audiences in files.items():
        if False in elsewhere[file_id] or (elsewhere[file_id] and limited is None):
            continue
        # Shown by several rows: whoever the database is kept for.
        several = limited is not None and (elsewhere[file_id] or len(audiences) > 1)
        await session.execute(
            update(Attachment)
            .where(Attachment.id == file_id)
            .values(audience_id=limited if several else next(iter(audiences)))
            .execution_options(synchronize_session=False)
        )


async def _announce(
    session: AsyncSession, database: Page, page_ids: Collection[uuid.UUID], *, private: bool
) -> None:
    """What was derived from these pages, their open editors and their links follow the change:
    said once for many, so that a large database does not hold the project up."""
    for batch in itertools.batched(page_ids, _ANNOUNCED):
        await events.emit(
            session,
            "page.change_privacy",
            workspace_id=database.workspace_id,
            target_type="page",
            target_id=batch[0],
            metadata={"private": private, "page_ids": batch},
            # Their mirrors have the audience already (``_place``), and say the same as before.
            payload={"page_ids": list(batch), "defer_mirror": True},
            audit=False,
        )


async def _refresh(session: AsyncSession, database: Page, people: set[uuid.UUID] | None) -> None:
    """Have the open pages of these people, or of everyone in the project, read again."""
    if people is None:
        overview = permissions.workspace_access_overview(database.workspace_id).subquery()
        people = set(
            await session.scalars(
                select(overview.c.user_id).where(overview.c.project_id == database.project_id)
            )
        )
    for batch in itertools.batched(sorted(people), 100):
        await realtime.publish_ephemeral(
            session,
            "access.changed",
            {"workspace_id": database.workspace_id},
            realtime.to_users(list(batch), workspace_id=database.workspace_id),
        )


async def _on_rows(session: AsyncSession, event: events.Event) -> None:
    if event.payload.get("readers_set"):
        return
    # Whoever writes a row holds the lock of its database: the one in the session is current.
    database = await session.get(Database, uuid.UUID(str(event.payload["database_id"])))
    if database is None or (database.restricted_by is None and database.restricted_to is None):
        return
    ids = event.payload.get("row_ids") or [event.target_id]
    await sync(session, database.id, [uuid.UUID(str(row_id)) for row_id in ids])


async def _on_page(session: AsyncSession, event: events.Event) -> None:
    """A row made as a page of its database, without values yet."""
    if event.metadata.get("kind") != PageKind.ROW or event.payload.get("with_values"):
        return
    await sync(session, uuid.UUID(str(event.metadata["parent_id"])), [uuid.UUID(event.target_id)])


async def _on_template(session: AsyncSession, event: events.Event) -> None:
    database_id = uuid.UUID(str(event.metadata["database_id"]))
    limit_id, _ = await _limit(session, database_id)
    if limit_id is not None:
        await _align_files(session, {database_id: limit_id}, database_id)


async def _on_content(session: AsyncSession, event: events.Event) -> None:
    """A file added to the text of a row, or of a page in it, is read by who reads the row."""
    page_id = uuid.UUID(event.target_id)
    owner, database = aliased(Page), aliased(Page)
    held = (
        await session.execute(
            select(Audience.id, database.id, database.audience_id)
            .join(Page, Page.audience_id == Audience.id)
            .join(owner, owner.id == Audience.row_id)
            .join(
                database,
                database.id == case((owner.kind == PageKind.ROW, owner.parent_id), else_=owner.id),
            )
            .where(Page.id == page_id, Audience.closed_at.is_(None))
        )
    ).first()
    if held is not None:
        audience_id, database_id, limit_id = held
        await _align_files(session, {page_id: audience_id}, database_id, limit_id)


async def _on_people(session: AsyncSession, event: events.Event) -> None:
    # Who reads changes, not what the rows hold: their files stay where they are.
    await _hold_kept(session, event.workspace_id)
    for database_id, limited in (
        await session.execute(
            select(Database.id, Database.restricted_to.is_not(None))
            .join(Page, Page.id == Database.id)
            .where(
                Page.workspace_id == event.workspace_id,
                or_(Database.restricted_by.is_not(None), Database.restricted_to.is_not(None)),
            )
            .order_by(Database.id)
        )
    ).all():
        if limited:
            await sync_people(session, database_id)
        else:
            await sync(session, database_id, files=False)


events.subscribe(
    _on_rows,
    actions=["database_row.create", "database_row.update", "database_row.bulk_update"],
)
events.subscribe(_on_page, actions=["page.create"])
events.subscribe(_on_template, actions=["database_template.save"])
events.subscribe(_on_content, actions=["page.change_content"])
events.subscribe(
    _on_people,
    actions=[
        "invite.accept",
        "member.change_access",
        "member.change_role",
        "member.change_projects",
        "member.convert_guest",
        "member.remove",
        "project_member.add",
        "project_member.change_role",
        "project_member.remove",
        "project.merged_into",
    ],
)
