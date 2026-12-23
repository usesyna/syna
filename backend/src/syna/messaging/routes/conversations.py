"""Channels, direct conversations, their settings and members."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.messaging import conversations, guests, row_conversations
from syna.messaging.access import ConversationDep
from syna.messaging.schemas import (
    ChannelCreate,
    ConversationAudiencePreview,
    ConversationMemberOut,
    ConversationOut,
    ConversationUpdate,
    DirectOpen,
    MemberAdd,
    PreferencesUpdate,
    ReadersCheck,
    ReadersOut,
)
from syna.permissions import (
    ProjectAccess,
    Role,
    WorkspaceAccess,
    require_project_role,
    require_workspace_role,
)
from syna.realtime.hub import SNAPSHOT_RESPONSE, read_snapshot

router = APIRouter()

AsWorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
# Guests too: what they reach is decided by ``syna.messaging.access``.
AsWorkspaceGuest = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]
AsProjectEditor = Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))]


@router.post(
    "/projects/{project_id}/channels",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 422),
)
async def create_channel(
    payload: ChannelCreate, access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> ConversationOut:
    """Create a channel in a project, at a level within the caller's clearance."""
    created = await conversations.create_channel(session, principal, access, payload)
    await session.commit()
    return await conversations.describe(session, created)


@router.get("/rows/{row_id}/conversation", responses=responses(403, 404, 409))
async def get_row_conversation(
    row_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConversationOut | None:
    """The conversation of a database row, or null when nobody has started it."""
    found = await row_conversations.find(session, principal, row_id)
    if found is None:
        return None
    await session.commit()
    return await conversations.describe(session, found)


@router.post("/rows/{row_id}/conversation", responses=responses(403, 404, 409))
async def open_row_conversation(
    row_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ConversationOut:
    """Start the conversation of a database row, or return the one it has.

    Whoever can open the row reads it and writes in it, and nobody else.
    """
    found = await row_conversations.open_row(session, principal, row_id)
    await session.commit()
    return await conversations.describe(session, found)


@router.get(
    "/workspaces/{workspace_id}/conversations",
    dependencies=[Depends(read_snapshot)],
    responses=SNAPSHOT_RESPONSE,
)
async def list_conversations(
    access: AsWorkspaceGuest,
    principal: PrincipalDep,
    session: SessionDep,
    include_archived: bool = False,
) -> list[ConversationOut]:
    """The channels the caller joined and their direct conversations, with unread counts."""
    return await conversations.list_mine(
        session, principal, access.workspace_id, include_archived=include_archived
    )


@router.get("/workspaces/{workspace_id}/channels")
async def browse_channels(
    access: AsWorkspaceMember,
    principal: PrincipalDep,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=80, description="Part of the name.")] = None,
    project_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ConversationOut]:
    """The channels the caller can read, joined or not: public channels of their projects
    up to their clearance, and the private channels they are a member of."""
    return await conversations.browse_channels(
        session,
        principal,
        access.workspace_id,
        query=q,
        project_id=project_id,
        limit=limit,
        offset=offset,
    )


@router.post("/workspaces/{workspace_id}/direct-conversations", responses=responses(403, 404, 422))
async def open_direct_conversation(
    payload: DirectOpen,
    access: AsWorkspaceGuest,
    principal: PrincipalDep,
    session: SessionDep,
    response: Response,
) -> ConversationOut:
    """Open the direct or group conversation with these people: 201 when it is new."""
    opened, created = await conversations.open_direct(session, principal, access, payload.user_ids)
    await session.commit()
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return await conversations.describe(session, opened)


@router.get(
    "/conversations/{conversation_id}",
    dependencies=[Depends(read_snapshot)],
    responses=SNAPSHOT_RESPONSE,
)
async def get_conversation(access: ConversationDep, session: SessionDep) -> ConversationOut:
    return await conversations.describe(session, access)


@router.patch("/conversations/{conversation_id}", responses=responses(403, 409, 422))
async def update_conversation(
    payload: ConversationUpdate,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> ConversationOut:
    """Change the settings of a channel (managers). Lowering the level or making it public
    needs `confirm_widening`; those and putting it back into the memory need a browser
    session."""
    await conversations.update(session, principal, access, payload)
    await session.commit()
    return await conversations.describe(session, access)


@router.get("/conversations/{conversation_id}/audience-preview", responses=responses(403, 409))
async def preview_conversation_audience(
    access: ConversationDep,
    session: SessionDep,
    level_rank: Annotated[int | None, Query(ge=0)] = None,
    is_private: bool | None = None,
) -> ConversationAudiencePreview:
    """Who would gain or lose the channel with another level or visibility (managers)."""
    return await conversations.audience_preview(
        session, access, level_rank=level_rank, is_private=is_private
    )


@router.post("/conversations/{conversation_id}/archive", responses=responses(403, 409))
async def archive_conversation(access: ConversationDep, session: SessionDep) -> ConversationOut:
    await conversations.set_archived(session, access, True)
    await session.commit()
    return await conversations.describe(session, access)


@router.post("/conversations/{conversation_id}/unarchive", responses=responses(403, 409))
async def unarchive_conversation(access: ConversationDep, session: SessionDep) -> ConversationOut:
    await conversations.set_archived(session, access, False)
    await session.commit()
    return await conversations.describe(session, access)


@router.post("/conversations/{conversation_id}/join", responses=responses(409))
async def join_conversation(access: ConversationDep, session: SessionDep) -> ConversationOut:
    """Join a channel the caller can read."""
    joined = await conversations.ensure_member(session, access)
    await session.commit()
    return await conversations.describe(session, joined)


@router.post(
    "/conversations/{conversation_id}/leave",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409),
)
async def leave_conversation(access: ConversationDep, session: SessionDep) -> None:
    """Leave a channel or a group conversation (which keeps at least two people)."""
    await conversations.remove_member(session, access, access.user_id)
    await session.commit()


@router.get("/conversations/{conversation_id}/members")
async def list_conversation_members(
    access: ConversationDep, session: SessionDep
) -> list[ConversationMemberOut]:
    return await conversations.list_members(session, access.conversation)


@router.put(
    "/conversations/{conversation_id}/members/{user_id}", responses=responses(403, 404, 409, 422)
)
async def set_conversation_member(
    user_id: uuid.UUID,
    payload: MemberAdd,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> ConversationMemberOut:
    """Add a person to a channel or to a group conversation, or change whether they manage a
    channel.

    Adding someone to a private channel, adding a guest anywhere and making someone a
    manager need a browser session.
    So does adding someone to a group, where `confirm_widening` states that they read
    everything already said (without it: 409 `conversation.confirmation_required`, with the
    number of `messages`); a group has at most 9 people and anyone in it may add.
    """
    member = await conversations.set_member(
        session,
        principal,
        access,
        user_id,
        is_manager=payload.is_manager,
        confirm_widening=payload.confirm_widening,
    )
    await session.commit()
    return conversations.member_out(member)


@router.delete(
    "/conversations/{conversation_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 409),
)
async def remove_conversation_member(
    user_id: uuid.UUID, access: ConversationDep, session: SessionDep
) -> None:
    """Remove a person from a channel (its managers) or from a group conversation (who
    started it)."""
    await conversations.remove_member(session, access, user_id)
    await session.commit()


@router.post("/conversations/{conversation_id}/can-read")
async def check_conversation_readers(
    payload: ReadersCheck, access: ConversationDep, session: SessionDep
) -> ReadersOut:
    """Whether these people can read the conversation, to warn "they will not see this"
    before a mention is sent. Answers yes or no for the members of the workspace only;
    refused to a guest of the workspace (403 `permission.guest_not_allowed`)."""
    if await guests.is_guest(session, access.conversation.workspace_id, access.user_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.guest_not_allowed",
            "Guests cannot check who reads a conversation",
        )
    return await conversations.check_readers(session, access.conversation, payload.user_ids)


@router.patch("/conversations/{conversation_id}/preferences", responses=responses(409))
async def update_conversation_preferences(
    payload: PreferencesUpdate, access: ConversationDep, session: SessionDep
) -> ConversationOut:
    """What the caller is notified of in this conversation, and whether it is muted."""
    await conversations.set_preferences(
        session,
        access,
        notify=payload.notify,
        muted=payload.muted,
        muted_until=payload.muted_until,
        welcome_seen=payload.welcome_seen is True,
    )
    await session.commit()
    return await conversations.describe(session, access)
