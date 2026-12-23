"""Calls: starting one in a conversation, and the person's own meeting link."""

import uuid

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from syna.auth.principal import SessionPrincipalDep, allow_guests
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import call_rows, calls, messages
from syna.messaging.access import lock_person, require_access
from syna.messaging.models import Message
from syna.messaging.schemas import MessageOut
from syna.permissions import Role, require_workspace_access
from syna.workspaces.models import Workspace

router = APIRouter()


class CallCreate(BaseModel):
    thread_root_id: uuid.UUID | None = Field(
        default=None, description="Start the call in this thread of the conversation."
    )


class MeetingLinkOut(BaseModel):
    url: str | None = Field(description="The caller's own meeting link, or null.")
    host: str | None = Field(description="Where it leads (`zoom.us`).")


class MeetingLinkUpdate(BaseModel):
    url: str = Field(min_length=1, max_length=calls.LINK_MAX_LENGTH)
    workspace_id: uuid.UUID | None = Field(
        default=None,
        description="The workspace where the link is about to be used: it is also checked "
        "against the hosts that workspace allows.",
    )


def _link_out(url: str | None) -> MeetingLinkOut:
    return MeetingLinkOut(url=url, host=calls.host_of(url) if url else None)


@router.post(
    "/conversations/{conversation_id}/calls",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 422, 429, 502),
)
async def start_call(
    conversation_id: uuid.UUID,
    payload: CallCreate,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> MessageOut:
    """Post a call message: its "Join" opens the service the workspace uses for calls
    (setting `calls`) in a new tab. A browser session only; the rules of posting a
    message apply. 409 `call.off` when calls are off, `call.link_required` when the
    caller must save their own meeting link first, `call.google_required` when Google Meet
    calls need the caller to connect their Google account (or save their own link) first,
    `call.google_reconnect` when Google no longer accepts that connection,
    `call.google_not_allowed` when Google refuses for a reason connecting again cannot fix
    (the Meet API is off for the instance, a policy of the Google organisation); 422
    `call.host_not_allowed` when the workspace does not allow the host of that link; 502
    `call.google_failed` when Google could not create the meeting."""
    # Like posting: a 404 for whoever cannot read it, then the person's lock, then access
    # read again under it (and once more under the conversation's lock).
    access = await require_access(session, principal, conversation_id)
    await lock_person(session, principal.user_id, access.conversation.workspace_id)
    access = await require_access(session, principal, conversation_id)
    message = await calls.start_call(session, principal, access, payload.thread_root_id)
    message_id = message.id
    await session.commit()
    await call_rows.record(session, principal, message_id)
    message = await session.get_one(Message, message_id)
    return await messages.serialize_one(session, message, principal)


@router.get("/auth/me/meeting-link", tags=["auth"], responses=responses(403))
async def get_meeting_link(principal: SessionPrincipalDep, session: SessionDep) -> MeetingLinkOut:
    """The caller's own meeting link, which starting a call posts where calls use it."""
    return _link_out(await calls.saved_link(session, principal.user_id))


@router.put("/auth/me/meeting-link", tags=["auth"], responses=responses(403, 404, 422))
async def set_meeting_link(
    payload: MeetingLinkUpdate, principal: SessionPrincipalDep, session: SessionDep
) -> MeetingLinkOut:
    """Save the caller's own meeting link: https only, stored without credentials."""
    workspace = None
    if payload.workspace_id is not None:
        await require_workspace_access(session, principal, payload.workspace_id, Role.GUEST)
        workspace = await session.get_one(Workspace, payload.workspace_id)
    link = await calls.save_link(session, principal.user_id, payload.url, workspace)
    await session.commit()
    return _link_out(link)


@router.delete(
    "/auth/me/meeting-link",
    tags=["auth"],
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403),
)
async def clear_meeting_link(principal: SessionPrincipalDep, session: SessionDep) -> None:
    await calls.clear_link(session, principal.user_id)
    await session.commit()


allow_guests(start_call, get_meeting_link, set_meeting_link, clear_meeting_link)
