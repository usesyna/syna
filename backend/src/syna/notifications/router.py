"""The notification centre and the notification settings of the caller."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.notifications import channels, preferences, service
from syna.notifications.preferences import NotificationSettingsOut, NotificationSettingsUpdate
from syna.notifications.service import NotificationCounts, NotificationItem, NotificationList

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationReadUpdate(BaseModel):
    read: bool


class NotificationReadFilter(BaseModel):
    """Which unread notifications to mark as read: all of them without any filter."""

    workspace_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = Field(
        default=None, description="Everything about a conversation."
    )
    page_id: uuid.UUID | None = Field(default=None, description="Everything about a page.")
    thread_id: uuid.UUID | None = Field(
        default=None,
        description="Everything about a thread (its first message, or a comment thread), for "
        "when the person opens it.",
    )
    target_id: uuid.UUID | None = Field(
        default=None, description="Everything about one message or comment."
    )


class NotificationReadCount(BaseModel):
    updated: int


@router.get("", responses=responses(404))
async def list_notification_centre(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    unread: Annotated[bool, Query(description="Only the unread ones.")] = False,
    before: Annotated[
        uuid.UUID | None, Query(description="Notifications older than this one.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> NotificationList:
    """The caller's notifications, newest first, as they may read them now."""
    return await service.list_notifications(
        session,
        principal,
        workspace_id=workspace_id,
        unread_only=unread,
        before=before,
        limit=limit,
    )


@router.get("/counts")
async def count_notifications(principal: PrincipalDep, session: SessionDep) -> NotificationCounts:
    """Unread notifications in total and per workspace."""
    return await service.counts(session, principal)


@router.post("/read")
async def mark_centre_notifications_read(
    payload: NotificationReadFilter, principal: PrincipalDep, session: SessionDep
) -> NotificationReadCount:
    source_type, source_id = None, None
    if payload.conversation_id is not None:
        source_type, source_id = "conversation", payload.conversation_id
    elif payload.page_id is not None:
        source_type, source_id = "page", payload.page_id
    updated = await service.mark_read(
        session,
        principal,
        workspace_id=payload.workspace_id,
        source_type=source_type,
        source_id=source_id,
        thread_id=payload.thread_id,
        target_id=payload.target_id,
    )
    await session.commit()
    return NotificationReadCount(updated=updated)


@router.get("/settings")
async def get_notification_settings(
    principal: PrincipalDep, session: SessionDep
) -> NotificationSettingsOut:
    found = await preferences.get_preferences(session, principal.user_id)
    return NotificationSettingsOut(**found.model_dump(), **channels.available())


@router.patch("/settings", responses=responses(422))
async def update_notification_settings(
    payload: NotificationSettingsUpdate, principal: PrincipalDep, session: SessionDep
) -> NotificationSettingsOut:
    """Change the settings present in the body; the others keep their value."""
    updated = await preferences.update_preferences(session, principal.user_id, payload)
    await session.commit()
    return NotificationSettingsOut(**updated.model_dump(), **channels.available())


@router.patch("/{notification_id}", responses=responses(404))
async def update_centre_notification(
    notification_id: uuid.UUID,
    payload: NotificationReadUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> NotificationItem:
    """Mark one notification as read or unread."""
    notification = await service.set_read(session, principal, notification_id, payload.read)
    await session.commit()
    return notification
