"""The caller's own favourites in a workspace: list, add, remove, reorder.

Favourites are a person's shortcuts in the web app: an access token reads them
(as far as it reaches) but only a browser session adds, removes or reorders them.
"""

import uuid
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.auth.principal import Principal, PrincipalDep, allow_guests
from syna.crypto import DecryptionError, decrypt, encrypt
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.favourites.models import Favourite
from syna.limits import FAVOURITES_MAX
from syna.messaging.access import active_conversation, readable_conversations, shown_in
from syna.messaging.models import Conversation, ConversationMember
from syna.pages.models import Page
from syna.pages.service import paths_to
from syna.permissions import WorkspaceAccess, require_workspace_role
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project, Role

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


class ExpectedFavourite(FavouriteTarget):
    favourite_id: uuid.UUID


class FavouriteOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FavouriteTarget] = Field(
        max_length=FAVOURITES_MAX,
        description="The favourites in their new order. Those left out follow, as they were.",
    )

    expected_items: list[ExpectedFavourite] | None = Field(
        default=None,
        max_length=FAVOURITES_MAX,
        description="Require this order of the favourites the caller can currently open.",
    )


class FavouriteProject(BaseModel):
    id: uuid.UUID
    name: str
    slug: str


class FavouriteOut(BaseModel):
    level_rank: int | None = Field(default=None, exclude=True)
    favourite_id: uuid.UUID | None = None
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


class RemovalReceipt(BaseModel):
    actor: uuid.UUID
    workspace: uuid.UUID
    item: ExpectedFavourite
    position: int
    created_at: datetime
    before_id: uuid.UUID | None
    remaining: str
    expires_at: datetime


class FavouriteRestore(BaseModel):
    undo_token: str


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


async def _lock(session: AsyncSession, access: WorkspaceAccess, principal: Principal) -> None:
    """Take the caller's membership row until the commit: one change of their favourites
    at a time, so two additions at once cannot both pass the limit."""
    await permissions.lock_membership(session, principal, access.workspace_id, write=True)
    await permissions.require_workspace_access(session, principal, access.workspace_id, Role.GUEST)


async def _lock_target(
    session: AsyncSession, principal: Principal, kind: FavouriteKind, target_id: uuid.UUID
) -> None:
    """Keep a conversation readable as resolved until the commit: it and the caller's
    membership of it are locked as a removal locks them, before readability is resolved."""
    if kind != "conversation":
        return
    await session.execute(
        select(Conversation.id).where(Conversation.id == target_id).with_for_update(key_share=True)
    )
    await session.execute(
        select(ConversationMember.id)
        .where(
            ConversationMember.conversation_id == target_id,
            ConversationMember.user_id == principal.user_id,
        )
        .with_for_update(read=True)
    )


async def _rows(session: AsyncSession, access: WorkspaceAccess) -> list[Favourite]:
    return list(
        await session.scalars(
            select(Favourite)
            .where(*_mine(access))
            .order_by(Favourite.position, Favourite.created_at, Favourite.id)
        )
    )


def _list_state(items: list[FavouriteOut]) -> str:
    return sha256(repr([item.favourite_id for item in items]).encode()).hexdigest()


async def _set_order(session: AsyncSession, ordered: list[Favourite]) -> None:
    for position, row in enumerate(ordered):
        if row.position != position:
            await session.execute(
                update(Favourite).where(Favourite.id == row.id).values(position=position)
            )


async def resolve_targets(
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
                level_rank=page.level_rank,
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
                level_rank=board.level_rank,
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
                level_rank=conversation.level_rank,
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
    wanted = {(_kind_of(row), _target_of(row)): row for row in rows}
    shown = await resolve_targets(session, principal, workspace_id, list(wanted))
    for item in shown:
        if item.workspace_id is None:
            item.workspace_id = wanted[item.kind, item.target_id].workspace_id
        item.favourite_id = wanted[item.kind, item.target_id].id
    return shown


async def _list(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess
) -> FavouritesOut:
    rows = await _rows(session, access)
    wanted = {(_kind_of(row), _target_of(row)): row.id for row in rows}
    shown = await resolve_targets(session, principal, access.workspace_id, list(wanted))
    for item in shown:
        item.favourite_id = wanted[item.kind, item.target_id]
    return FavouritesOut(items=shown)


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
            active_conversation(Favourite.conversation_id, limited=True),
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
        for item in await resolve_targets(session, principal, access.workspace_id, wanted)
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
    favourite, added = await add_pin(session, principal, access, payload)
    if added:
        await session.commit()
    else:
        response.status_code = status.HTTP_200_OK
    return favourite


async def add_pin(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess, payload: FavouriteTarget
) -> tuple[FavouriteOut, bool]:
    permissions.ensure_browser_session(principal)
    await _lock(session, access, principal)
    await _lock_target(session, principal, payload.kind, payload.target_id)
    resolved = await resolve_targets(
        session, principal, access.workspace_id, [(payload.kind, payload.target_id)]
    )
    if not resolved:
        raise _not_found()
    column = _COLUMN[payload.kind]
    existing = await session.scalar(
        select(Favourite.id).where(*_mine(access), column == payload.target_id)
    )
    if existing is not None:
        resolved[0].favourite_id = existing
        return resolved[0], False
    count, last = await _count_and_last(session, access)
    if count >= FAVOURITES_MAX and principal.workspace_id is None:
        # A principal scoped to one workspace (the assistant) cannot tell what is stale from
        # what lies outside its scope, so it never lets go of a pin.
        await _let_go_of_stale(session, principal, access)
        count, last = await _count_and_last(session, access)
    if count >= FAVOURITES_MAX:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "favourite.limit_reached",
            "You have as many favourites as you can keep. Remove one to add another",
            params={"max": FAVOURITES_MAX},
        )
    resolved[0].favourite_id = await session.scalar(
        insert(Favourite)
        .values(
            workspace_id=access.workspace_id,
            user_id=access.user_id,
            position=(last + 1) if last is not None else 0,
            **{column.key: payload.target_id},
        )
        .on_conflict_do_nothing()
        .returning(Favourite.id)
    )
    return resolved[0], True


@router.delete(
    "/{kind}/{target_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        **responses(403, 409),
        204: {"headers": {"X-Undo-Token": {"schema": {"type": "string"}}}},
    },
)
async def remove_favourite(
    kind: FavouriteKind,
    target_id: uuid.UUID,
    access: AsMember,
    principal: PrincipalDep,
    session: SessionDep,
    response: Response,
    remember: bool = False,
    expected_favourite_id: uuid.UUID | None = None,
) -> None:
    """Remove a favourite of the caller. Removing what is not one changes nothing.

    A browser session only (403 `auth.session_required`).
    """
    receipt = await remove_pin(
        session,
        principal,
        access,
        kind,
        target_id,
        remember=remember,
        expected_favourite_id=expected_favourite_id,
    )
    if receipt is not None:
        response.headers["X-Undo-Token"] = receipt
    await session.commit()


async def remove_pin(
    session: AsyncSession,
    principal: Principal,
    access: WorkspaceAccess,
    kind: FavouriteKind,
    target_id: uuid.UUID,
    *,
    remember: bool = False,
    expected_favourite_id: uuid.UUID | None = None,
) -> str | None:
    permissions.ensure_browser_session(principal)
    await _lock(session, access, principal)
    row = await session.scalar(select(Favourite).where(*_mine(access), _COLUMN[kind] == target_id))
    if expected_favourite_id is not None and (row is None or row.id != expected_favourite_id):
        raise _order_changed()
    receipt = None
    if row is not None:
        visible = (await _list(session, principal, access)).items if remember else []
        if row.id in (ids := [item.favourite_id for item in visible]):
            following = ids[ids.index(row.id) + 1 :]
            receipt = encrypt(
                RemovalReceipt(
                    actor=access.user_id,
                    workspace=access.workspace_id,
                    item=ExpectedFavourite(kind=kind, target_id=target_id, favourite_id=row.id),
                    position=row.position,
                    created_at=row.created_at,
                    before_id=following[0] if following else None,
                    remaining=_list_state(
                        [item for item in visible if item.favourite_id != row.id]
                    ),
                    expires_at=datetime.now(UTC) + timedelta(minutes=10),
                ).model_dump_json()
            )
        await session.delete(row)
    return receipt


def _order_changed() -> ApiError:
    return ApiError(409, "favourite.order_changed", "The favourites have changed")


@router.post("/restore", responses=responses(403, 404, 409))
async def restore_favourite(
    payload: FavouriteRestore, access: AsMember, principal: PrincipalDep, session: SessionDep
) -> FavouritesOut:
    permissions.ensure_browser_session(principal)
    try:
        receipt = RemovalReceipt.model_validate_json(decrypt(payload.undo_token))
    except (DecryptionError, ValidationError) as error:
        raise _order_changed() from error
    if (
        receipt.actor != access.user_id
        or receipt.workspace != access.workspace_id
        or receipt.expires_at <= datetime.now(UTC)
    ):
        raise _order_changed()

    await _lock(session, access, principal)
    item = receipt.item
    await _lock_target(session, principal, item.kind, item.target_id)
    current = (await _list(session, principal, access)).items
    if _list_state(current) != receipt.remaining:
        raise _order_changed()
    if not await resolve_targets(
        session, principal, access.workspace_id, [(item.kind, item.target_id)]
    ):
        raise _not_found()
    count, _ = await _count_and_last(session, access)
    if count >= FAVOURITES_MAX:
        raise _order_changed()
    restored = await session.scalar(
        insert(Favourite)
        .values(
            id=item.favourite_id,
            workspace_id=access.workspace_id,
            user_id=access.user_id,
            position=receipt.position,
            created_at=receipt.created_at,
            **{_COLUMN[item.kind].key: item.target_id},
        )
        .on_conflict_do_nothing()
        .returning(Favourite.id)
    )
    if restored is None:
        raise _order_changed()
    visible_ids = {favourite.favourite_id for favourite in current}
    ordered = await _rows(session, access)
    index = next(index for index, row in enumerate(ordered) if row.id == restored)
    next_visible = next((row.id for row in ordered[index + 1 :] if row.id in visible_ids), None)
    if next_visible != receipt.before_id:
        row = ordered.pop(index)
        index = next(
            (index for index, row in enumerate(ordered) if row.id == receipt.before_id),
            len(ordered),
        )
        ordered.insert(index, row)
        await _set_order(session, ordered)
    result = await _list(session, principal, access)
    await session.commit()
    return result


@router.put("/order", responses=responses(403, 409))
async def reorder_favourites(
    payload: FavouriteOrder, access: AsMember, principal: PrincipalDep, session: SessionDep
) -> FavouritesOut:
    """Put the caller's favourites in a new order.

    The ones named come first, in the order given; the others follow as they
    were, so a favourite added meanwhile from another tab is never lost. Names
    that are not favourites of the caller are ignored. A browser session only
    (403 `auth.session_required`).
    """
    result = await reorder_pins(session, principal, access, payload)
    await session.commit()
    return result


async def reorder_pins(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess, payload: FavouriteOrder
) -> FavouritesOut:
    permissions.ensure_browser_session(principal)
    await _lock(session, access, principal)
    rows = await _rows(session, access)
    by_key = {(_kind_of(row), _target_of(row)): row for row in rows}
    if payload.expected_items is None:
        named: list[Favourite] = []
        for item in payload.items:
            row = by_key.get((item.kind, item.target_id))
            if row is not None and row not in named:
                named.append(row)
        ordered = named + [row for row in rows if row not in named]
    else:
        visible = await resolve_targets(session, principal, access.workspace_id, list(by_key))
        current = [(item.kind, item.target_id) for item in visible]
        expected = [(item.kind, item.target_id) for item in payload.expected_items]
        requested = [(item.kind, item.target_id) for item in payload.items]
        if (
            current != expected
            or any(
                by_key[key].id != item.favourite_id
                for key, item in zip(current, payload.expected_items, strict=True)
            )
            or len(requested) != len(current)
            or set(requested) != set(current)
        ):
            raise _order_changed()
        visible_rows = {by_key[key].id for key in current}
        replacements = iter(by_key[key] for key in requested)
        ordered = [next(replacements) if row.id in visible_rows else row for row in rows]
    await _set_order(session, ordered)
    await events.emit(
        session,
        "favourite.reorder",
        workspace_id=access.workspace_id,
        target_type="user",
        target_id=access.user_id,
    )
    return await _list(session, principal, access)


allow_guests(
    list_favourites, add_favourite, remove_favourite, restore_favourite, reorder_favourites
)
