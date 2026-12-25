"""Databases whose rows are read only by the people they are assigned to.

An admin of the project names the person properties that decide (``Database.restricted_by``).
Each row then has an audience of its own (``syna.audiences``), the one its page, its
sub-pages, its mirror in the memory and the files uploaded to it carry: the people in those
properties, who created the row and the admins of the project. The audience only narrows: the
project and the level of the row still have to allow the person.

The audience follows the row in the transaction of every change: of its values, of the
setting, and of who is in the workspace, in the project and with which role.
"""

import itertools
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable

from fastapi import status
from sqlalchemy import Text, and_, cast, delete, exists, func, insert, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions, realtime
from syna.audiences.models import Audience, AudienceMember
from syna.databases.access import DatabaseAccess, load_database
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import PropertyType, Schema, invalid
from syna.errors import ApiError
from syna.memory import service as memory
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages.models import PRIVATE_PAGE_KINDS, Page, PageKind, PageReference, ReferenceTarget
from syna.storage.models import Attachment, AttachmentPurpose
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import ProjectMember, Role, WorkspaceMember

MAX_PROPERTIES = 10
_BATCH = 500
# Files uploaded to a row, as opposed to the project's own files a row may point to.
_ROW_FILES = (AttachmentPurpose.PAGE, AttachmentPurpose.COVER, AttachmentPurpose.IMPORT_ASSET)


async def set_restricted(
    session: AsyncSession, found: DatabaseAccess, property_ids: list[str] | None
) -> None:
    """Limit the rows to the people in these properties, or open them again with ``None``."""
    permissions.ensure_browser_session(found.principal)
    permissions.ensure_role(found.access, Role.ADMIN)
    database = await load_database(session, found.id, for_update=True)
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
    await sync(session, found.id)


def ensure_not_deciding(database: Database, property_id: str) -> None:
    """Deleting or converting a property that decides who reads the rows is refused."""
    if property_id in (database.restricted_by or []):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "database.property_decides_access",
            "This property decides who reads the rows: change the access to the rows first",
        )


def _tree(row_ids: Collection[uuid.UUID], *, private: bool = True):
    """``(id, row_id)`` of the rows and of everything below them; without ``private``, not
    the pages somebody keeps for themselves or for some people."""
    tree = select(Page.id, Page.id.label("row_id")).where(Page.id.in_(row_ids)).cte(recursive=True)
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
    session: AsyncSession, database_id: uuid.UUID, row_ids: Iterable[uuid.UUID] | None = None
) -> None:
    """Give the rows (all of them without ``row_ids``) the readers they have now."""
    await session.flush()
    restricted_by = await session.scalar(
        select(Database.restricted_by).where(Database.id == database_id)
    )
    chosen = select(Page.id).where(Page.parent_id == database_id, Page.kind == PageKind.ROW)
    if restricted_by is None:
        # Nothing to do for the rows of a database that never limited them.
        chosen = chosen.where(Page.audience_id.is_not(None))
    if row_ids is not None:
        chosen = chosen.where(Page.id.in_(list(row_ids)))
    ids = list(await session.scalars(chosen.order_by(Page.id)))
    if not ids:
        return
    database = await session.get_one(Page, database_id)
    if restricted_by is None:
        for batch in itertools.batched(ids, _BATCH):
            await _open(session, database, batch)
        return
    admins = await _admins(session, database)
    for batch in itertools.batched(ids, _BATCH):
        await _restrict(session, database, batch, restricted_by, admins)


async def _restrict(
    session: AsyncSession,
    database: Page,
    row_ids: tuple[uuid.UUID, ...],
    restricted_by: list[str],
    admins: set[uuid.UUID],
) -> None:
    rows = (
        await session.execute(
            select(Page.id, Page.created_by_id, Page.audience_id, DatabaseRow.values)
            .outerjoin(DatabaseRow, DatabaseRow.id == Page.id)
            .where(Page.id.in_(row_ids))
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
    # Guests and people who left are in no audience, whatever a cell still names.
    everyone = set().union(*wanted.values())
    members = set(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == database.workspace_id,
                WorkspaceMember.user_id.in_(everyone),
                WorkspaceMember.role != Role.GUEST,
            )
        )
    )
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
    added, removed, narrowed, touched = [], [], [], set()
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
        if gone or row_id in new:
            narrowed.append(row_id)
        if row_id not in new:
            touched |= now ^ then
    if added:
        await session.execute(insert(AudienceMember), added)
    if removed:
        await session.execute(delete(AudienceMember).where(or_(*removed)))
    if new:
        await _carry(session, {row_id: audience_of[row_id] for row_id in new})
    await _align_files(session, audience_of)
    for row_id in narrowed:
        await _announce(session, database, row_id, private=True)
    await _refresh(session, database, None if new else touched)


async def _open(session: AsyncSession, database: Page, row_ids: tuple[uuid.UUID, ...]) -> None:
    old = list(await session.scalars(select(Audience.id).where(Audience.row_id.in_(row_ids))))
    await _carry(session, dict.fromkeys(row_ids))
    # A page moved out of its row kept the readers of the row.
    await session.execute(update(Page).where(Page.audience_id.in_(old)).values(audience_id=None))
    await session.execute(
        update(Attachment)
        .where(Attachment.audience_id.in_(old))
        .values(audience_id=None)
        .execution_options(synchronize_session=False)
    )
    items = await session.scalars(select(MemoryItem.id).where(MemoryItem.audience_id.in_(old)))
    await memory.set_audience(session, list(items), None, retire_conflicts=True)
    await session.execute(delete(Audience).where(Audience.id.in_(old)))
    for row_id in row_ids:
        await _announce(session, database, row_id, private=False)
    await _refresh(session, database, None)


async def _carry(session: AsyncSession, audience_of: dict[uuid.UUID, uuid.UUID | None]) -> None:
    """Put the pages of the rows, their conversations and what the memory keeps of them in
    the audience. A page somebody keeps private below a row stays as it is."""
    from syna.messaging.models import Conversation

    tree = _tree(list(audience_of), private=False)
    pages: dict[uuid.UUID | None, list[uuid.UUID]] = defaultdict(list)
    for page_id, row_id in await session.execute(select(tree.c.id, tree.c.row_id)):
        pages[audience_of[row_id]].append(page_id)
    for audience_id, ids in pages.items():
        await session.execute(update(Page).where(Page.id.in_(ids)).values(audience_id=audience_id))
        await session.execute(
            update(Conversation)
            .where(Conversation.page_id.in_(ids))
            .values(audience_id=audience_id)
        )
        mirrors = list(
            await session.scalars(
                select(MemoryItem.id).where(
                    MemoryItem.kind == MemoryKind.PAGE,
                    MemoryItem.external_id.in_([str(page_id) for page_id in ids]),
                )
            )
        )
        if mirrors:
            await memory.set_audience(session, mirrors, audience_id, retire_conflicts=True)


async def _align_files(session: AsyncSession, audience_of: dict[uuid.UUID, uuid.UUID]) -> None:
    """The files uploaded to a row are read by who reads the row. One that another page shows
    too, or of the project's own files, stays as it is."""
    item = func.jsonb_each(DatabaseRow.values).table_valued("key", "value").lateral()
    in_values = (
        select(DatabaseRow.id, Attachment.id)
        .select_from(DatabaseRow)
        .join(item, true())
        .join(Attachment, item.c.value.op("@>")(func.to_jsonb(cast(Attachment.id, Text))))
    )
    row_ids = list(audience_of)
    files: dict[uuid.UUID, uuid.UUID] = {}
    candidates = [
        in_values.where(
            DatabaseRow.id.in_(row_ids),
            func.jsonb_typeof(item.c.value) == "array",
            Attachment.workspace_id
            == select(Page.workspace_id).where(Page.id == DatabaseRow.id).scalar_subquery(),
            Attachment.audience_id.is_(None),
            Attachment.purpose.in_(_ROW_FILES),
        ),
        select(PageReference.page_id, Attachment.id)
        .join(Attachment, Attachment.id == PageReference.target_id)
        .where(
            PageReference.page_id.in_(row_ids),
            PageReference.target_type == ReferenceTarget.ATTACHMENT,
            Attachment.audience_id.is_(None),
            Attachment.purpose.in_(_ROW_FILES),
        ),
        select(Page.id, Attachment.id)
        .join(Attachment, Attachment.id == Page.cover_attachment_id)
        .where(Page.id.in_(row_ids), Attachment.audience_id.is_(None)),
    ]
    for statement in candidates:
        for row_id, file_id in await session.execute(statement):
            files.setdefault(file_id, row_id)
    if not files:
        return
    shared = set(
        await session.scalars(
            select(PageReference.target_id).where(
                PageReference.target_type == ReferenceTarget.ATTACHMENT,
                PageReference.target_id.in_(files),
                PageReference.page_id.not_in(row_ids),
            )
        )
    )
    for file_id, row_id in files.items():
        if file_id not in shared:
            await session.execute(
                update(Attachment)
                .where(Attachment.id == file_id)
                .values(audience_id=audience_of[row_id])
                .execution_options(synchronize_session=False)
            )


async def _announce(
    session: AsyncSession, database: Page, row_id: uuid.UUID, *, private: bool
) -> None:
    """What was derived from the row, its open editors and its links follow the change."""
    await events.emit(
        session,
        "page.change_privacy",
        workspace_id=database.workspace_id,
        target_type="page",
        target_id=row_id,
        metadata={"private": private, "page_ids": [row_id]},
        payload={"page_ids": [row_id]},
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
    if database is None or database.restricted_by is None:
        return
    ids = event.payload.get("row_ids") or [event.target_id]
    await sync(session, database.id, [uuid.UUID(str(row_id)) for row_id in ids])


async def _on_page(session: AsyncSession, event: events.Event) -> None:
    """A row made as a page of its database, without values yet."""
    if event.metadata.get("kind") != PageKind.ROW or event.payload.get("with_values"):
        return
    await sync(session, uuid.UUID(str(event.metadata["parent_id"])), [uuid.UUID(event.target_id)])


async def _on_people(session: AsyncSession, event: events.Event) -> None:
    for database_id in list(
        await session.scalars(
            select(Database.id)
            .join(Page, Page.id == Database.id)
            .where(Page.workspace_id == event.workspace_id, Database.restricted_by.is_not(None))
            .order_by(Database.id)
        )
    ):
        await sync(session, database_id)


events.subscribe(
    _on_rows,
    actions=["database_row.create", "database_row.update", "database_row.bulk_update"],
)
events.subscribe(_on_page, actions=["page.create"])
events.subscribe(
    _on_people,
    actions=[
        "invite.accept",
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
