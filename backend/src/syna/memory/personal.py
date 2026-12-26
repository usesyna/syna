"""Personal memory: what a person asked Syna to remember about themselves.

Each entry is a note of the person (a source item of type ``note`` with the source type
:data:`SOURCE_TYPE`) in the default project of a workspace, restricted to an audience of
one (someone who does not reach that project keeps theirs in one they reach, see
:func:`home`): only they read it, whatever anyone else's role (``permissions.audience_visible``), so
it never reaches anyone else's search, answers, exports or agent tools. Like the rest of
what is restricted to them (their direct conversations), it is read by their own tokens
only when those reach their audiences; managing it needs their browser session. It takes
the lowest level of the workspace (:func:`level`).

The person adds entries in Settings, or from the chat once they confirm what Ask proposed
(``remember_about_me``), and changes or deletes them in Settings; a deleted entry is purged.
Ask gives the entries of the one workspace that answers to its model with what it knows
about the person when they ask about themselves (``syna.ask.asker``), within that
workspace's processing ceiling.

Functions flush; the caller commits.
"""

import uuid

from fastapi import status
from sqlalchemy import Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.audiences import service as audiences
from syna.audiences.models import AudienceMember
from syna.auth.principal import Principal
from syna.errors import ApiError
from syna.memory import service
from syna.memory.access import PERSONAL_SOURCE_TYPE, readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.workspaces import hold
from syna.workspaces.models import ConfidentialityLevel, Project

__all__ = [
    "MAX_ENTRIES",
    "MAX_LENGTH",
    "SOURCE_TYPE",
    "add",
    "delete",
    "entries",
    "home",
    "level",
    "lock",
    "update",
]

SOURCE_TYPE = PERSONAL_SOURCE_TYPE
# Per person and workspace.
MAX_ENTRIES = 50
MAX_LENGTH = 500


def _of(principal: Principal, workspace_id: uuid.UUID | None = None) -> Select[tuple[MemoryItem]]:
    """The person's entries they can read: written by them, for an audience of them alone."""
    others = (
        select(AudienceMember.id)
        .where(
            AudienceMember.audience_id == MemoryItem.audience_id,
            AudienceMember.user_id != principal.user_id,
        )
        .exists()
    )
    return readable_items(principal, workspace_id=workspace_id).where(
        and_(
            MemoryItem.kind == MemoryKind.SOURCE,
            MemoryItem.source_type == SOURCE_TYPE,
            MemoryItem.created_by_user_id == principal.user_id,
            MemoryItem.audience_id.is_not(None),
            ~others,
        )
    )


def _not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND, "memory.personal_not_found", "This memory does not exist"
    )


def _text(text: str) -> str:
    cleaned = text.strip()
    if not cleaned or len(cleaned) > MAX_LENGTH:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "memory.personal_invalid",
            f"A memory is between 1 and {MAX_LENGTH} characters",
            params={"max_length": MAX_LENGTH},
        )
    return cleaned


async def entries(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None = None
) -> list[MemoryItem]:
    """The person's entries, oldest first, in one workspace or in all of theirs."""
    stmt = _of(principal, workspace_id).order_by(MemoryItem.created_at, MemoryItem.id)
    return list(await session.scalars(stmt))


async def _entry(session: AsyncSession, principal: Principal, item_id: uuid.UUID) -> MemoryItem:
    item = await session.scalar(
        _of(principal).where(MemoryItem.id == item_id).with_for_update(of=MemoryItem)
    )
    if item is None:
        raise _not_found()
    return item


async def home(session: AsyncSession, principal: Principal, workspace_id: uuid.UUID) -> Project:
    """Where the person's entries are kept: the default project of the workspace, or for
    someone who does not reach it the first project they do."""
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    project = await session.scalar(
        select(Project)
        .join(scope, scope.c.project_id == Project.id)
        .order_by(Project.is_default.desc(), Project.created_at, Project.id)
        .limit(1)
    )
    if project is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "memory.personal_unavailable",
            "Syna cannot remember things about you in this workspace",
        )
    return project


async def level(session: AsyncSession, project: Project) -> int:
    """The level an entry takes: the lowest of the workspace. It is the person's own words, not
    the organisation's content, and it is read by them alone: at that level every reader of
    the workspace may hold it, and it goes to the workspace's model whenever anything does."""
    rank = await session.scalar(
        select(func.min(ConfidentialityLevel.rank)).where(
            ConfidentialityLevel.workspace_id == project.workspace_id
        )
    )
    assert rank is not None
    return rank


async def lock(session: AsyncSession, principal: Principal, workspace_id: uuid.UUID) -> None:
    """One add at a time per person and workspace, so the count of :func:`add` holds until it
    commits. Taken before any lock on the workspace or its projects, by whatever adds an entry
    with other locks (a confirmed proposal of Ask), so that two adds never wait on each other."""
    key = f"personal-memory:{principal.user_id}:{workspace_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


async def add(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, text: str
) -> MemoryItem:
    """Remember ``text`` about the person in ``workspace_id``."""
    body = _text(text)
    await lock(session, principal, workspace_id)
    # Their access, checked once it is held: suspended or removed while this waited, they
    # add nothing.
    await permissions.lock_membership(session, principal, workspace_id)
    project = await home(session, principal, workspace_id)
    level_rank = await level(session, project)
    if not await permissions.lock_active_tenancy(session, workspace_id, project.id):
        raise _not_found()
    if len(await entries(session, principal, workspace_id)) >= MAX_ENTRIES:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "memory.personal_full",
            f"Syna remembers at most {MAX_ENTRIES} things about you in a workspace",
            params={"max_entries": MAX_ENTRIES},
        )
    audience = await audiences.create_audience(session, workspace_id, [principal.user_id])
    item = MemoryItem(
        kind=MemoryKind.SOURCE,
        workspace_id=workspace_id,
        project_id=project.id,
        level_rank=level_rank,
        audience_id=audience.id,
        source_type=SOURCE_TYPE,
        item_type="note",
        title=None,
        body=body,
        body_format="text",
        labels=[],
        label_origins={},
        meta={},
        author_name=await service._user_name(session, principal.user_id),
        author_user_id=principal.user_id,
        created_by_user_id=principal.user_id,
        created_by_token_id=principal.token_id,
    )
    item.content_hash = service._item_hash(item)
    session.add(item)
    await session.flush()
    await service._emit(session, "create", item, item_type=item.item_type)
    return item


async def update(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID, text: str
) -> MemoryItem:
    item = await _entry(session, principal, item_id)
    body = _text(text)
    if body != item.body:
        item.body = body
        item.content_hash = service._item_hash(item)
        await session.flush()
        await service._refresh_evidence_changed(session, [item.id])
        await service._emit(session, "update", item, changed=["body"])
    return item


async def delete(session: AsyncSession, principal: Principal, item_id: uuid.UUID) -> None:
    """Forget an entry for good, with the audience that kept it private."""
    item = await _entry(session, principal, item_id)
    await hold.ensure_not_held(session, item.workspace_id)
    audience_id = item.audience_id
    await service.purge_item(session, item.id, reason="manual")
    if audience_id is not None:
        await audiences.delete_audience(session, audience_id)


async def _follow(session: AsyncSession, event: events.Event) -> None:
    """Move the entries left in a project their person no longer reaches to one they do, so
    that what they asked Syna to remember is not lost when their projects change."""
    if event.workspace_id is None:
        return
    reached = permissions.workspace_access_overview(event.workspace_id).cte("reached")
    there = (
        select(reached.c.user_id)
        .where(
            reached.c.user_id == MemoryItem.created_by_user_id,
            reached.c.project_id == MemoryItem.project_id,
        )
        .exists()
    )
    target = (
        select(Project.id)
        .join(reached, reached.c.project_id == Project.id)
        .where(reached.c.user_id == MemoryItem.created_by_user_id)
        .order_by(Project.is_default.desc(), Project.created_at, Project.id)
        .limit(1)
        .correlate(MemoryItem)
        .scalar_subquery()
    )
    moves: dict[tuple[uuid.UUID, uuid.UUID], dict[uuid.UUID, int]] = {}
    for item_id, source, destination, rank in await session.execute(
        select(MemoryItem.id, MemoryItem.project_id, target, MemoryItem.level_rank).where(
            MemoryItem.workspace_id == event.workspace_id,
            MemoryItem.kind == MemoryKind.SOURCE,
            MemoryItem.source_type == SOURCE_TYPE,
            MemoryItem.audience_id.is_not(None),
            ~there,
        )
    ):
        if destination is not None:
            moves.setdefault((source, destination), {})[item_id] = rank
    for (source, destination), levels in moves.items():
        moved = await service.move_project_items(session, source, destination, item_levels=levels)
        await service.publish_project_move(session, moved, source)


events.subscribe(
    _follow,
    actions=[
        "member.change_access",
        "member.change_projects",
        "member.change_role",
        "project_member.add",
        "project_member.remove",
    ],
)
