"""The caller's own sidebar layout in a workspace: read, replace, reset."""

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from syna import events, permissions
from syna.auth.models import User
from syna.auth.principal import PrincipalDep, SessionPrincipalDep, allow_guests
from syna.db import ONLY_READS, SessionDep
from syna.errors import ApiError, responses
from syna.favourites.models import Favourite
from syna.favourites.router import FavouriteOut, sidebar_favourites
from syna.limits import SIDEBAR_LAYOUT_MAX_BYTES, SIDEBAR_LIST_MAX
from syna.messaging.access import readable_conversations
from syna.messaging.conversations import list_mine
from syna.messaging.models import Conversation, ConversationMember
from syna.messaging.schemas import ConversationOut
from syna.permissions import WorkspaceAccess, ensure_browser_session, require_workspace_role
from syna.sidebar.models import SidebarLayout, UnifiedSidebarLayout
from syna.workspaces.models import MembershipStatus, Role, WorkspaceMember
from syna.workspaces.schemas import ProjectOut
from syna.workspaces.service import list_projects

router = APIRouter(tags=["sidebar"])

# Guests too: their sidebar is the conversations they were added to.
AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]

SectionKey = Literal["tools", "favourites", "conversations", "projects", "sources"]
# The key of a tool entry or of a group of conversations, chosen by the web app.
EntryKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]{0,59}$")]
ConversationView = Literal["threads", "saved", "scheduled"]


def _list(description: str) -> Any:
    return Field(default_factory=list, max_length=SIDEBAR_LIST_MAX, description=description)


class ProjectPlacement(BaseModel):
    id: uuid.UUID
    anchor: uuid.UUID
    side: Literal["before", "after"]


class ConversationSection(BaseModel):
    """A section the person made inside their conversations; nobody else sees it."""

    model_config = ConfigDict(extra="forbid")

    id: EntryKey = Field(description="Also the key of its group in ``conversation_groups``.")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    ids: list[uuid.UUID] = _list("The conversations put in it.")


class SidebarLayoutData(BaseModel):
    """The order and the hidden entries of a sidebar. An empty list keeps the default."""

    model_config = ConfigDict(extra="forbid")

    sections: list[SectionKey] = _list("The sections in their order.")
    tools: list[EntryKey] = _list("The tool entries in their order.")
    hidden_tools: list[EntryKey] = _list("Hidden tool entries.")
    hidden_sections: list[SectionKey] = _list("Hidden sections.")
    projects: list[uuid.UUID] = _list("Projects in their order.")
    project_sort: Literal["name", "workspace", "recent"] | None = None
    project_moves: list[ProjectPlacement] = Field(default_factory=list)
    hidden_projects: list[uuid.UUID] = _list("Hidden projects.")
    conversations: list[uuid.UUID] = _list("Conversations in their order.")
    hidden_conversations: list[uuid.UUID] = _list("Hidden conversations.")
    conversation_groups: list[EntryKey] = _list(
        "The groups inside the conversations section in their order."
    )
    conversation_sections: list[ConversationSection] = Field(
        default_factory=list, max_length=50, description="The sections the person made."
    )
    conversation_views: list[ConversationView] = _list(
        "The views at the top of the conversations section in their order."
    )
    hidden_conversation_views: list[ConversationView] = _list("Hidden conversation views.")


def _stored(layout: dict[str, Any]) -> SidebarLayoutData:
    """A layout as saved; a view saved before only the known ones were accepted is dropped."""
    for name in ("conversation_views", "hidden_conversation_views"):
        if isinstance(layout.get(name), list):
            layout[name] = [view for view in layout[name] if view in get_args(ConversationView)]
    return SidebarLayoutData.model_validate(layout)


class SidebarLayoutUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layout: SidebarLayoutData
    expected_updated_at: datetime | None = Field(
        default=None, description="Require this revision; null requires the default layout."
    )


class SidebarLayoutOut(BaseModel):
    layout: SidebarLayoutData
    updated_at: datetime | None = Field(description="None while the default sidebar is in use.")


def _validated_layout(payload: SidebarLayoutUpdate) -> dict[str, Any]:
    stored = payload.layout.model_dump(mode="json")
    if len(json.dumps(stored, separators=(",", ":"))) > SIDEBAR_LAYOUT_MAX_BYTES:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "sidebar.layout_too_large",
            "The sidebar layout is too large",
            params={"max_bytes": SIDEBAR_LAYOUT_MAX_BYTES},
        )
    return stored


async def _replace_layout(
    session: SessionDep,
    model: type[SidebarLayout] | type[UnifiedSidebarLayout],
    payload: SidebarLayoutUpdate,
    **identity: Any,
) -> datetime:
    stored = _validated_layout(payload)
    upsert = insert(model).values(**identity, layout=stored)
    if "expected_updated_at" not in payload.model_fields_set:
        stmt = upsert.on_conflict_do_update(
            index_elements=list(identity),
            set_={"layout": upsert.excluded.layout, "updated_at": func.clock_timestamp()},
        )
    elif payload.expected_updated_at is None:
        stmt = upsert.on_conflict_do_nothing(index_elements=list(identity))
    else:
        stmt = (
            update(model)
            .where(
                *(getattr(model, key) == value for key, value in identity.items()),
                model.updated_at == payload.expected_updated_at,
            )
            .values(layout=stored, updated_at=func.clock_timestamp())
        )
    updated_at = await session.scalar(stmt.returning(model.updated_at))
    if updated_at is None:
        raise ApiError(409, "sidebar.layout_changed", "The sidebar layout has changed")
    return updated_at


@router.get("/workspaces/{workspace_id}/sidebar", dependencies=ONLY_READS)
async def get_sidebar_layout(access: AsMember, session: SessionDep) -> SidebarLayoutOut:
    """The caller's layout as they saved it, or an empty one."""
    found = (
        await session.execute(
            select(SidebarLayout.layout, SidebarLayout.updated_at).where(
                SidebarLayout.workspace_id == access.workspace_id,
                SidebarLayout.user_id == access.user_id,
            )
        )
    ).one_or_none()
    if found is None:
        return SidebarLayoutOut(layout=SidebarLayoutData(), updated_at=None)
    return SidebarLayoutOut(layout=_stored(dict(found.layout)), updated_at=found.updated_at)


@router.put("/workspaces/{workspace_id}/sidebar", responses=responses(409, 422))
async def replace_sidebar_layout(
    payload: SidebarLayoutUpdate, access: AsMember, session: SessionDep
) -> SidebarLayoutOut:
    """Replace the caller's layout as a whole."""
    updated_at = await _replace_layout(
        session, SidebarLayout, payload, workspace_id=access.workspace_id, user_id=access.user_id
    )
    await events.emit(
        session,
        "sidebar.updated",
        workspace_id=access.workspace_id,
        target_type="user",
        target_id=access.user_id,
    )
    await session.commit()
    return SidebarLayoutOut(layout=payload.layout, updated_at=updated_at)


async def _reset_layout(
    session: SessionDep,
    model: type[SidebarLayout] | type[UnifiedSidebarLayout],
    expected_updated_at: datetime | None,
    **identity: Any,
) -> None:
    stmt = delete(model).where(*(getattr(model, key) == value for key, value in identity.items()))
    if expected_updated_at is None:
        await session.execute(stmt)
        return
    removed = await session.scalar(
        stmt.where(model.updated_at == expected_updated_at).returning(model.user_id)
    )
    if removed is None:
        raise ApiError(409, "sidebar.layout_changed", "The sidebar layout has changed")


@router.delete(
    "/workspaces/{workspace_id}/sidebar",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(409),
)
async def reset_sidebar_layout(
    access: AsMember, session: SessionDep, expected_updated_at: datetime | None = None
) -> None:
    """Back to the default sidebar."""
    await _reset_layout(
        session,
        SidebarLayout,
        expected_updated_at,
        workspace_id=access.workspace_id,
        user_id=access.user_id,
    )
    await events.emit(
        session,
        "sidebar.reset",
        workspace_id=access.workspace_id,
        target_type="user",
        target_id=access.user_id,
    )
    await session.commit()


allow_guests(get_sidebar_layout, replace_sidebar_layout, reset_sidebar_layout)


def _account_id(principal: PrincipalDep) -> uuid.UUID:
    ensure_browser_session(principal)
    return principal.user_id


AccountId = Annotated[uuid.UUID, Depends(_account_id)]


@router.get("/me/sidebar")
async def get_unified_sidebar(account_id: AccountId, session: SessionDep) -> SidebarLayoutOut:
    found = await session.scalar(
        select(UnifiedSidebarLayout).where(UnifiedSidebarLayout.user_id == account_id)
    )
    if found is None:
        return SidebarLayoutOut(layout=SidebarLayoutData(), updated_at=None)
    return SidebarLayoutOut(layout=_stored(dict(found.layout)), updated_at=found.updated_at)


@router.put("/me/sidebar", responses=responses(409, 422))
async def replace_unified_sidebar(
    payload: SidebarLayoutUpdate, account_id: AccountId, session: SessionDep
) -> SidebarLayoutOut:
    updated_at = await _replace_layout(session, UnifiedSidebarLayout, payload, user_id=account_id)
    await events.emit(session, "sidebar.updated", target_type="user", target_id=account_id)
    await session.commit()
    return SidebarLayoutOut(layout=payload.layout, updated_at=updated_at)


@router.delete("/me/sidebar", status_code=status.HTTP_204_NO_CONTENT, responses=responses(409))
async def reset_unified_sidebar(
    account_id: AccountId, session: SessionDep, expected_updated_at: datetime | None = None
) -> None:
    await _reset_layout(session, UnifiedSidebarLayout, expected_updated_at, user_id=account_id)
    await events.emit(session, "sidebar.reset", target_type="user", target_id=account_id)
    await session.commit()


allow_guests(get_unified_sidebar, replace_unified_sidebar, reset_unified_sidebar)


class SidebarParticipant(BaseModel):
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    name: str


class SidebarContents(BaseModel):
    projects: list[ProjectOut]
    favourites: list[FavouriteOut]
    conversations: list[ConversationOut]
    participants: list[SidebarParticipant]


@router.get("/me/sidebar/contents")
async def sidebar_contents(
    principal: SessionPrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    section: Literal["all", "navigation", "conversations"] = "all",
) -> SidebarContents:
    projects = []
    favourites = []
    if section != "conversations":
        projects = await list_projects(session, principal, workspace_id)
        favourites = await sidebar_favourites(session, principal, workspace_id)
    if section == "navigation":
        return SidebarContents(
            projects=projects, favourites=favourites, conversations=[], participants=[]
        )
    if section == "conversations":
        spaces = permissions.workspace_scope(
            principal, workspace_id=workspace_id, guests=True
        ).subquery()
        shown = set(
            await session.scalars(
                select(Favourite.conversation_id).where(
                    Favourite.user_id == principal.user_id,
                    Favourite.workspace_id.in_(select(spaces.c.workspace_id)),
                    Favourite.conversation_id.is_not(None),
                )
            )
        )
    else:
        shown = {item.target_id for item in favourites if item.kind == "conversation"}
    if conversation_id is not None:
        shown.add(conversation_id)
    conversations = await list_mine(session, principal, None, sidebar_ids=shown)
    peers = {
        uid for c in conversations for uid in c.participant_ids or [] if uid != principal.user_id
    }
    participants = []
    if peers:
        spaces = permissions.workspace_scope(principal, guests=True).subquery()
        readable = readable_conversations(principal).with_only_columns(Conversation.id)
        shared = (
            select(1)
            .select_from(ConversationMember)
            .where(
                ConversationMember.workspace_id == WorkspaceMember.workspace_id,
                ConversationMember.user_id == WorkspaceMember.user_id,
                ConversationMember.conversation_id.in_(readable),
            )
            .correlate(WorkspaceMember)
            .exists()
        )
        stmt = (
            select(WorkspaceMember.workspace_id, WorkspaceMember.user_id, User.name)
            .join(User, User.id == WorkspaceMember.user_id)
            .join(spaces, spaces.c.workspace_id == WorkspaceMember.workspace_id)
            .where(
                WorkspaceMember.user_id.in_(peers),
                User.is_active,
                WorkspaceMember.status == MembershipStatus.ACTIVE,
                or_(spaces.c.role != Role.GUEST, shared),
            )
        )
        participants = [
            SidebarParticipant(**row) for row in (await session.execute(stmt)).mappings()
        ]
    return SidebarContents(
        projects=projects,
        favourites=favourites,
        conversations=conversations,
        participants=participants,
    )


allow_guests(sidebar_contents)
