"""Read positions and the notifications list."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import reads
from syna.messaging.access import ConversationDep
from syna.messaging.schemas import (
    NotificationOut,
    NotificationPage,
    ReadPosition,
    ReadStateOut,
    UnreadFrom,
)

router = APIRouter()


class NotificationUpdate(BaseModel):
    read: bool


class NotificationsRead(BaseModel):
    """Which unread notifications to mark as read: all of them without any filter."""

    workspace_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    thread_root_id: uuid.UUID | None = Field(
        default=None, description="The ones about a thread, for when the person opens it."
    )
    message_id: uuid.UUID | None = None


class NotificationsMarked(BaseModel):
    updated: int


@router.post("/conversations/{conversation_id}/read", responses=responses(404, 409))
async def mark_conversation_read(
    payload: ReadPosition, access: ConversationDep, session: SessionDep
) -> ReadStateOut:
    """Mark the conversation as read up to a message, the newest one by default."""
    state = await reads.set_read_position(session, access, read_up_to=payload.message_id)
    await session.commit()
    return state


@router.post("/conversations/{conversation_id}/unread", responses=responses(404, 409))
async def mark_conversation_unread(
    payload: UnreadFrom, access: ConversationDep, session: SessionDep
) -> ReadStateOut:
    """Mark a message and everything after it as unread."""
    state = await reads.set_read_position(session, access, unread_from=payload.message_id)
    await session.commit()
    return state


# The first notifications list, a view of the notification centre limited to messages:
# deprecated for ``/notifications``, kept while the web app moves to it.


@router.get("/messaging/notifications", responses=responses(404), deprecated=True)
async def list_notifications(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    unread: Annotated[bool, Query(description="Only the unread ones.")] = False,
    before: Annotated[
        uuid.UUID | None, Query(description="Notifications older than this one.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> NotificationPage:
    """Mentions, direct messages and replies in followed threads, newest first.

    Deprecated: `GET /notifications` lists the same notifications and the others."""
    return await reads.list_notifications(
        session,
        principal,
        workspace_id=workspace_id,
        unread_only=unread,
        before=before,
        limit=limit,
    )


@router.patch(
    "/messaging/notifications/{notification_id}", responses=responses(404), deprecated=True
)
async def update_notification(
    notification_id: uuid.UUID,
    payload: NotificationUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> NotificationOut:
    """Mark one notification as read or unread. Deprecated: `PATCH /notifications/{id}`."""
    notification = await reads.set_notification_read(
        session, principal, notification_id, payload.read
    )
    await session.commit()
    return notification


@router.post("/messaging/notifications/read", deprecated=True)
async def mark_notifications_read(
    payload: NotificationsRead, principal: PrincipalDep, session: SessionDep
) -> NotificationsMarked:
    """Deprecated: `POST /notifications/read`, which also reads the other notifications."""
    updated = await reads.mark_notifications_read(
        session,
        principal,
        workspace_id=payload.workspace_id,
        conversation_id=payload.conversation_id,
        thread_root_id=payload.thread_root_id,
        message_id=payload.message_id,
    )
    await session.commit()
    return NotificationsMarked(updated=updated)
