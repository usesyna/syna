"""The caller's own favourites in a workspace: list, add, remove, reorder.

Favourites are a person's shortcuts in the web app: an access token reads them
(as far as it reaches) but only a browser session adds, removes or reorders them.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.principal import Principal, PrincipalDep, allow_guests
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.favourites.models import Favourite
from syna.limits import FAVOURITES_MAX
from syna.messaging.access import active_conversation, readable_conversations, shown_in
from syna.messaging.models import Conversation
from syna.pages.models import Page
from syna.pages.service import paths_to
from syna.permissions import WorkspaceAccess, require_workspace_role
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project, Role, WorkspaceMember

router = APIRouter(prefix="/workspaces/{workspace_id}/favourites", tags=["favourites"])

# Like the sidebar: every member, guests too (they reach only their conversations).
AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]

FavouriteKind = Literal["project", "page", "whiteboard", "conversation"]

_COLUMN = {
    "project": Favourite.project_id,
    "page": Favourite.page_id,
    "whiteboard": Favourite.whiteboard_id,
    "conversation": Favourite.conversation_id,
}


class FavouriteTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: FavouriteKind
    target_id: uuid.UUID


class FavouriteOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FavouriteTarget] = Field(
        max_length=FAVOURITES_MAX,
        description="The favourites in their new order. Those left out follow, as they were.",
    )


class FavouriteProject(BaseModel):
    id: uuid.UUID
    name: str
    slug: str


class FavouriteOut(BaseModel):
    kind: FavouriteKind
    target_id: uuid.UUID
    title: str = Field(description="Empty for a direct or group conversation: named by its people.")
    icon: str | None = Field(
        default=None, description="The own icon of the page or project, if it has one."
    )
    page_kind: Literal["doc", "database", "whiteboard", "row"] | None = None
    conversation_kind: Literal["channel", "direct", "group"] | None = None
    is_private: bool | None = Field(default=None, description="For a page or conversation.")
    project: FavouriteProject | None = Field(
        default=None,
        description="Where it lives (a project: itself); None for a direct conversation, "
        "and for a channel whose project the caller cannot open.",
    )
    path: list[str] = Field(
        default_factory=list,
        description="The titles of the pages above it that the caller can open, from the root.",
    )
    workspace_id: uuid.UUID | None = Field(
        default=None,
        description="For a conversation of another workspace listed in this one (a direct "
        "conversation, a channel shown in all workspaces): the workspace it belongs to.",
    )


class FavouritesOut(BaseModel):
    items: list[FavouriteOut]


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "favourite.not_found", "Nothing to add was found")


def _kind_of(row: Favourite) -> FavouriteKind:
    for kind, column in _COLUMN.items():
        if getattr(row, column.key) is not None:
            return kind  # type: ignore[return-value]
    raise AssertionError("a favourite without a target")


def _target_of(row: Favourite) -> uuid.UUID:
    return getattr(row, _COLUMN[_kind_of(row)].key)


def _mine(access: WorkspaceAccess) -> list[ColumnElement[bool]]:
    return [Favourite.workspace_id == access.workspace_id, Favourite.user_id == access.user_id]


async def _lock(session: AsyncSession, access: WorkspaceAccess) -> None:
    """Take the caller's membership row until the commit: one change of their favourites
    at a time, so two additions at once cannot both pass the limit."""
    await session.execute(
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.workspace_id == access.workspace_id,
            WorkspaceMember.user_id == access.user_id,
        )
        .with_for_update(key_share=True)
    )


async def _rows(session: AsyncSession, access: WorkspaceAccess) -> list[Favourite]:
    return list(
        await session.scalars(
            select(Favourite)
            .where(*_mine(access))
            .order_by(Favourite.position, Favourite.created_at, Favourite.id)
        )
    )


async def _resolve(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID | None,
    wanted: list[tuple[FavouriteKind, uuid.UUID]],
) -> list[FavouriteOut]:
    """What of ``wanted`` the caller can open right now, in the same order."""
    ids: dict[str, set[uuid.UUID]] = {kind: set() for kind in _COLUMN}
    for kind, target in wanted:
        ids[kind].add(target)
    found: dict[tuple[str, uuid.UUID], FavouriteOut] = {}

    parents = {}
    if ids["project"]:
        scope = permissions.access_scope(principal, workspace_id=workspace_id).subquery()
        for project in await session.scalars(
            select(Project).where(
                Project.id.in_(ids["project"]), Project.id.in_(select(scope.c.project_id))
            )
        ):
            found["project", project.id] = FavouriteOut(
                kind="project",
                target_id=project.id,
                title=project.name,
                icon=project.icon,
                project=FavouriteProject(id=project.id, name=project.name, slug=project.slug),
            )

    if ids["page"]:
        scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
        rows = await session.execute(
            select(Page, Project.name, Project.slug)
            .select_from(Page)
            .join(
                scope,
                permissions.content_visible(
                    principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
                ),
            )
            .join(Project, Project.id == Page.project_id)
            .where(Page.id.in_(ids["page"]), Page.trashed_at.is_(None))
        )
        for page, name, slug in rows:
            if page.parent_id:
                parents["page", page.id] = (page.project_id, page.parent_id)
            found["page", page.id] = FavouriteOut(
                kind="page",
                target_id=page.id,
                title=page.title,
                is_private=page.audience_id is not None,
                icon=page.icon,
                page_kind=page.kind.value,
                project=FavouriteProject(id=page.project_id, name=name, slug=slug),
            )

    if ids["whiteboard"]:
        scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
        rows = await session.execute(
            select(Whiteboard, Whiteboard.icon, Project.name, Project.slug)
            .join(
                scope,
                permissions.content_visible(
                    principal, scope, Whiteboard.project_id, Whiteboard.level_rank
                ),
            )
            .join(Project, Project.id == Whiteboard.project_id)
            .where(Whiteboard.id.in_(ids["whiteboard"]), Whiteboard.trashed_at.is_(None))
        )
        for board, icon, name, slug in rows:
            if board.parent_page_id:
                parents["whiteboard", board.id] = (board.project_id, board.parent_page_id)
            found["whiteboard", board.id] = FavouriteOut(
                kind="whiteboard",
                target_id=board.id,
                title=board.title,
                icon=icon,
                project=FavouriteProject(id=board.project_id, name=name, slug=slug),
            )

    paths = await paths_to(session, principal, set(parents.values()))
    for key, (_, parent_id) in parents.items():
        found[key].path = [crumb.title for crumb in paths.get(parent_id, [])]

    if ids["conversation"]:
        # What the sidebar of the workspace lists, read with the access of each
        # conversation's own workspace.
        readable = (
            readable_conversations(principal)
            .with_only_columns(Conversation.id)
            .where(
                Conversation.id.in_(ids["conversation"]),
                Conversation.archived_at.is_(None),
                *([shown_in(workspace_id)] if workspace_id is not None else []),
            )
        )
        # Reading a channel does not open its project (a guest opens none): its project
        # is named only to who can open it.
        scope = permissions.access_scope(principal, workspace_id=workspace_id).subquery()
        rows = await session.execute(
            select(Conversation, Project.name, Project.slug)
            .where(Conversation.id.in_(readable))
            .outerjoin(
                Project,
                and_(
                    Project.id == Conversation.project_id,
                    Project.id.in_(select(scope.c.project_id)),
                ),
            )
        )
        for conversation, name, slug in rows:
            channel = conversation.project_id is not None
            found["conversation", conversation.id] = FavouriteOut(
                kind="conversation",
                target_id=conversation.id,
                title=conversation.name or "",
                conversation_kind=conversation.kind.value,
                is_private=conversation.is_private,
                project=(
                    FavouriteProject(id=conversation.project_id, name=name, slug=slug)
                    if channel and name is not None
                    else None
                ),
                workspace_id=(
                    conversation.workspace_id if conversation.workspace_id != workspace_id else None
                ),
            )

    return [found[key] for key in wanted if key in found]


async def sidebar_favourites(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None
) -> list[FavouriteOut]:
    spaces = permissions.workspace_scope(
        principal, workspace_id=workspace_id, guests=True
    ).subquery()
    rows = list(
        await session.scalars(
            select(Favourite)
            .where(
                Favourite.user_id == principal.user_id,
                Favourite.workspace_id.in_(select(spaces.c.workspace_id)),
            )
            .order_by(
                Favourite.workspace_id, Favourite.position, Favourite.created_at, Favourite.id
            )
        )
    )
    wanted = {(_kind_of(row), _target_of(row)): row.workspace_id for row in rows}
    shown = await _resolve(session, principal, workspace_id, list(wanted))
    for item in shown:
        if item.workspace_id is None:
            item.workspace_id = wanted[item.kind, item.target_id]
    return shown


async def _list(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess
) -> FavouritesOut:
    rows = await _rows(session, access)
    wanted = [(_kind_of(row), _target_of(row)) for row in rows]
    return FavouritesOut(items=await _resolve(session, principal, access.workspace_id, wanted))


@router.get("")
async def list_favourites(
    access: AsMember, principal: PrincipalDep, session: SessionDep
) -> FavouritesOut:
    """The caller's favourites in their order, as far as the caller can open them now."""
    return await _list(session, principal, access)


def _target_is_live() -> ColumnElement[bool]:
    return and_(
        or_(Favourite.project_id.is_(None), permissions.active_project(Favourite.project_id)),
        or_(
            Favourite.page_id.is_(None),
            Favourite.page_id.in_(
                select(Page.id).where(permissions.active_project(Page.project_id))
            ),
        ),
        or_(
            Favourite.whiteboard_id.is_(None),
            Favourite.whiteboard_id.in_(
                select(Whiteboard.id).where(permissions.active_project(Whiteboard.project_id))
            ),
        ),
        or_(
            Favourite.conversation_id.is_(None),
            active_conversation(Favourite.conversation_id),
        ),
    )


async def _let_go_of_stale(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess
) -> None:
    """Delete the caller's favourites they can no longer open (trashed, raised above them,
    a channel they left): kept otherwise, they would hold places nobody can see or free."""
    rows = await _rows(session, access)
    wanted = [(_kind_of(row), _target_of(row)) for row in rows]
    shown = {
        (item.kind, item.target_id)
        for item in await _resolve(session, principal, access.workspace_id, wanted)
    }
    stale = [row.id for row, key in zip(rows, wanted, strict=True) if key not in shown]
    if stale:
        # Keep shortcuts to a temporarily hidden workspace or project in their original order.
        await session.execute(
            delete(Favourite).where(
                Favourite.id.in_(stale),
                _target_is_live(),
            )
        )


async def _count_and_last(session: AsyncSession, access: WorkspaceAccess) -> tuple[int, int | None]:
    count, last = (
        await session.execute(
            select(func.count().filter(_target_is_live()), func.max(Favourite.position)).where(
                *_mine(access)
            )
        )
    ).one()
    return count, last


@router.post("", status_code=status.HTTP_201_CREATED, responses=responses(403, 404, 409))
async def add_favourite(
    payload: FavouriteTarget,
    access: AsMember,
    principal: PrincipalDep,
    session: SessionDep,
    response: Response,
) -> FavouriteOut:
    """Add something the caller can open at the end of their favourites.

    Adding what is already a favourite changes nothing and answers 200. At the
    limit, the favourites the caller can no longer open are deleted first to make
    room. A browser session only (403 `auth.session_required`).
    """
    permissions.ensure_browser_session(principal)
    await _lock(session, access)
    resolved = await _resolve(
        session, principal, access.workspace_id, [(payload.kind, payload.target_id)]
    )
    if not resolved:
        raise _not_found()
    column = _COLUMN[payload.kind]
    existing = await session.scalar(
        select(Favourite.id).where(*_mine(access), column == payload.target_id)
    )
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return resolved[0]
    count, last = await _count_and_last(session, access)
    if count >= FAVOURITES_MAX:
        await _let_go_of_stale(session, principal, access)
        count, last = await _count_and_last(session, access)
    if count >= FAVOURITES_MAX:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "favourite.limit_reached",
            "You have as many favourites as you can keep. Remove one to add another",
            params={"max": FAVOURITES_MAX},
        )
    await session.execute(
        insert(Favourite)
        .values(
            workspace_id=access.workspace_id,
            user_id=access.user_id,
            position=(last + 1) if last is not None else 0,
            **{column.key: payload.target_id},
        )
        .on_conflict_do_nothing()
    )
    await session.commit()
    return resolved[0]


@router.delete(
    "/{kind}/{target_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(403)
)
async def remove_favourite(
    kind: FavouriteKind,
    target_id: uuid.UUID,
    access: AsMember,
    principal: PrincipalDep,
    session: SessionDep,
) -> None:
    """Remove a favourite of the caller. Removing what is not one changes nothing.

    A browser session only (403 `auth.session_required`).
    """
    permissions.ensure_browser_session(principal)
    await session.execute(delete(Favourite).where(*_mine(access), _COLUMN[kind] == target_id))
    await session.commit()


@router.put("/order", responses=responses(403))
async def reorder_favourites(
    payload: FavouriteOrder, access: AsMember, principal: PrincipalDep, session: SessionDep
) -> FavouritesOut:
    """Put the caller's favourites in a new order.

    The ones named come first, in the order given; the others follow as they
    were, so a favourite added meanwhile from another tab is never lost. Names
    that are not favourites of the caller are ignored. A browser session only
    (403 `auth.session_required`).
    """
    permissions.ensure_browser_session(principal)
    await _lock(session, access)
    rows = await _rows(session, access)
    by_key = {(_kind_of(row), _target_of(row)): row for row in rows}
    named: list[Favourite] = []
    for item in payload.items:
        row = by_key.get((item.kind, item.target_id))
        if row is not None and row not in named:
            named.append(row)
    ordered = named + [row for row in rows if row not in named]
    for position, row in enumerate(ordered):
        if row.position != position:
            await session.execute(
                update(Favourite).where(Favourite.id == row.id).values(position=position)
            )
    await session.commit()
    return await _list(session, principal, access)


allow_guests(list_favourites, add_favourite, remove_favourite, reorder_favourites)
