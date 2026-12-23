"""Guests: invitations to channels, the people a guest sees, becoming a member."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from syna.auth import router as auth_routes
from syna.auth.principal import SessionPrincipalDep, allow_guests, endpoints_of
from syna.db import SessionDep
from syna.errors import responses
from syna.instance import router as instance_routes
from syna.messaging import guests
from syna.messaging.guests import (
    Contact,
    GuestConversion,
    GuestConversionPreview,
    GuestInvite,
    MemberRole,
)
from syna.messaging.routes import (
    assistant,
    bots,
    commands,
    conversations,
    emoji,
    messages,
    presence,
    previews,
    reads,
    scheduled,
)
from syna.notifications import router as notification_routes
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.realtime.hub import SNAPSHOT_RESPONSE, read_snapshot
from syna.workspaces import router as workspace_routes
from syna.workspaces.schemas import InviteBulkResult

router = APIRouter()

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]
AsGuest = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]


@router.post(
    "/workspaces/{workspace_id}/guests",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 422),
)
async def invite_guests(
    payload: GuestInvite, access: AsMember, principal: SessionPrincipalDep, session: SessionDep
) -> InviteBulkResult:
    """Invite people as guests of some channels: admins, or channel managers when the workspace
    setting `guests` is `managers`, from a browser session. Each invitation link is shown
    once."""
    result = await guests.invite_guests(session, principal, access, payload)
    await session.commit()
    return result


@router.get(
    "/workspaces/{workspace_id}/contacts",
    dependencies=[Depends(read_snapshot)],
    responses=SNAPSHOT_RESPONSE,
)
async def list_contacts(access: AsGuest, session: SessionDep) -> list[Contact]:
    """The people the caller shares a conversation with, with presence and status. For a
    guest, these are the only people of the workspace they see."""
    return await guests.contacts(session, access.workspace_id, access.user_id)


@router.get("/workspaces/{workspace_id}/guests/{user_id}/conversion", responses=responses(404))
async def preview_guest_conversion(
    user_id: uuid.UUID,
    access: AsAdmin,
    session: SessionDep,
    role: Annotated[MemberRole, Query()],
    clearance_rank: Annotated[int, Query()],
) -> GuestConversionPreview:
    """What a guest would read as a member with this role and clearance."""
    return await guests.conversion_preview(
        session, access, user_id, role=role, clearance_rank=clearance_rank
    )


@router.post(
    "/workspaces/{workspace_id}/guests/{user_id}/conversion", responses=responses(404, 409)
)
async def convert_guest(
    user_id: uuid.UUID,
    payload: GuestConversion,
    access: AsAdmin,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> GuestConversionPreview:
    """Make a guest a member of the workspace. Requires `confirm`, after the preview, and a
    browser session."""
    gain = await guests.convert(session, principal, access, user_id, payload)
    await session.commit()
    return gain


# What an account that is only a guest may call: authentication and their own account, the
# instance description, their workspaces, the conversations they were added to, the
# notifications. Everything else answers 403 ``permission.guest_not_allowed``; these
# handlers still decide what a guest reaches. Not here on purpose: adding or removing bots,
# webhooks, creating or browsing channels, search, presence lists, emoji management.
allow_guests(
    *endpoints_of(auth_routes.router),
    *endpoints_of(notification_routes.router),
    instance_routes.get_instance,
    workspace_routes.list_workspaces,
    workspace_routes.get_workspace,
    list_contacts,
    conversations.list_conversations,
    conversations.open_direct_conversation,
    conversations.get_conversation,
    conversations.update_conversation,
    conversations.preview_conversation_audience,
    conversations.archive_conversation,
    conversations.unarchive_conversation,
    conversations.join_conversation,
    conversations.leave_conversation,
    conversations.list_conversation_members,
    conversations.set_conversation_member,
    conversations.remove_conversation_member,
    conversations.update_conversation_preferences,
    messages.post_message,
    messages.list_messages,
    messages.list_pinned_messages,
    messages.list_conversation_files,
    messages.upload_message_attachment,
    messages.download_message_attachment,
    messages.get_message,
    messages.edit_message,
    messages.delete_message,
    messages.list_message_revisions,
    messages.get_thread,
    messages.add_reaction,
    messages.remove_reaction,
    messages.post_poll,
    messages.vote_in_poll,
    messages.close_poll,
    messages.pin_message,
    messages.unpin_message,
    messages.save_message,
    messages.unsave_message,
    messages.follow_thread,
    messages.unfollow_thread,
    messages.list_saved_messages,
    reads.mark_conversation_read,
    reads.mark_conversation_unread,
    reads.list_notifications,
    reads.update_notification,
    reads.mark_notifications_read,
    presence.get_my_status,
    presence.set_my_status,
    presence.clear_my_status,
    presence.set_my_away,
    presence.send_typing,
    scheduled.schedule_message,
    scheduled.list_conversation_scheduled_messages,
    scheduled.list_scheduled_messages,
    scheduled.get_scheduled_message,
    scheduled.update_scheduled_message,
    scheduled.cancel_scheduled_message,
    scheduled.send_scheduled_message_now,
    emoji.list_custom_emoji,
    emoji.get_custom_emoji_image,
    # Who is in their conversations includes its bots; the commands of those bots work for
    # a guest as for a member who can post there.
    bots.list_conversation_bots,
    commands.list_conversation_commands,
    commands.invoke_command,
    assistant.get_message_references,
    previews.remove_link_preview,
)
