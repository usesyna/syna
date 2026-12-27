"""The notification centre and the notification settings of the caller."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from syna import events, mail, permissions
from syna.auth.models import User
from syna.auth.principal import PrincipalDep
from syna.db import ONLY_READS, SessionDep
from syna.errors import ApiError, responses
from syna.messaging import presence, throttle
from syna.notifications import channels, email, preferences, push, service
from syna.notifications.preferences import NotificationSettingsOut, NotificationSettingsUpdate
from syna.notifications.service import NotificationCounts, NotificationItem, NotificationList
from syna.permissions import Principal, require_instance_admin
from syna.workspaces.schemas import Email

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


@router.get("/counts", dependencies=ONLY_READS)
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
    """The caller's settings. Among the projects the briefing leaves out, only those the
    caller reaches now are listed. A token limited to a workspace or to projects sees no
    `keywords`."""
    found = await preferences.get_preferences(session, principal.user_id)
    found = await preferences.shown_to(session, principal, found)
    return NotificationSettingsOut(**found.model_dump(), **await channels.available(session))


@router.patch("/settings", responses=responses(403, 422, 429))
async def update_notification_settings(
    payload: NotificationSettingsUpdate, principal: PrincipalDep, session: SessionDep
) -> NotificationSettingsOut:
    """Change the settings present in the body; the others keep their value.

    `push_enabled` and `message_text` decide what leaves the server towards devices,
    `paused_until` who is interrupted, and `briefing_hidden_projects` and `keywords` span
    every workspace: a browser session only (403 `auth.session_required` for an access
    token). Among the projects the briefing leaves out, only those the caller reaches now are
    listed. A change of `paused_until` is shown to the people who see the caller
    (`status.changed`) and counts towards the changes of status (429
    `status.rate_limited`)."""
    if payload.model_fields_set & preferences.SESSION_ONLY:
        # Before anything is counted or announced.
        permissions.ensure_browser_session(principal)
    before = await preferences.get_preferences(session, principal.user_id)
    pausing = "paused_until" in payload.model_fields_set
    if pausing and payload.paused_until != before.paused_until:
        throttle.admit_status_change(principal.user_id)
    updated = await preferences.update_preferences(
        session, principal.user_id, payload, principal=principal
    )
    if pausing and updated.paused_until != before.paused_until:
        await presence.announce(session, principal.user_id)
    await session.commit()
    updated = await preferences.shown_to(session, principal, updated)
    return NotificationSettingsOut(**updated.model_dump(), **await channels.available(session))


# --- E-mail -------------------------------------------------------------------------------


class EmailTest(BaseModel):
    to: Email | None = Field(default=None, description="The caller's own address by default.")


class EmailTestResult(BaseModel):
    sent: bool
    detail: str


@router.post("/email/unsubscribe", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404))
async def unsubscribe_from_emails(
    session: SessionDep, token: Annotated[str, Query(max_length=200)]
) -> None:
    """Public: the one-click link of a notification e-mail turns them off for its person.

    Also the target of `List-Unsubscribe-Post` (RFC 8058)."""
    if not await email.turn_off(session, token):
        raise ApiError(status.HTTP_404_NOT_FOUND, "email.invalid_link", "This link is not valid")
    await session.commit()


@router.post("/email/test", responses=responses(409, 422))
async def send_sample_email(
    payload: EmailTest,
    principal: Annotated[Principal, Depends(require_instance_admin)],
    session: SessionDep,
) -> EmailTestResult:
    """Instance admins: send a test e-mail now, to check the SMTP settings. `sent` false
    comes with what the SMTP server answered."""
    if not mail.configured():
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "email.not_configured",
            "E-mail is off on this instance: set SYNA_SMTP_HOST and the other SMTP settings",
        )
    me = await session.get(User, principal.user_id)
    to = payload.to or (me.email if me else "")
    if not mail.deliverable(to):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "email.undeliverable",
            "This address is reserved and never receives e-mail",
        )
    await events.emit(session, "email.test", target_type="instance", metadata={"to": to})
    await session.commit()
    try:
        await mail.send(mail.test_message(to, mail.language_of(me.language if me else None)))
    except mail.MailError as error:
        return EmailTestResult(sent=False, detail=f"The e-mail could not be sent: {error}")
    return EmailTestResult(sent=True, detail=f"Sent to {to}")


# --- Push ---------------------------------------------------------------------------------


@router.post(
    "/push/subscriptions", status_code=status.HTTP_201_CREATED, responses=responses(403, 409, 422)
)
async def subscribe_to_push(
    payload: push.SubscriptionCreate, principal: PrincipalDep, session: SessionDep
) -> push.SubscriptionOut:
    """Register this device (the browser's push subscription) for the caller. A browser
    session only (403 `auth.session_required`); the device is removed when that session
    ends."""
    row = await push.subscribe(session, principal, payload)
    await session.commit()
    return push.subscription_out(row)


@router.get("/push/subscriptions")
async def list_push_subscriptions(
    principal: PrincipalDep, session: SessionDep
) -> list[push.SubscriptionOut]:
    """The caller's devices that receive push notifications."""
    return await push.list_subscriptions(session, principal.user_id)


@router.delete(
    "/push/subscriptions/{subscription_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def remove_push_subscription(
    subscription_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    row = await push.get_own(session, principal.user_id, subscription_id)
    await session.delete(row)
    await session.commit()


@router.post("/push/subscriptions/{subscription_id}/test", responses=responses(404, 409))
async def test_push_subscription(
    subscription_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> push.PushTestResult:
    """Send a test notification to this device now."""
    row = await push.get_own(session, principal.user_id, subscription_id)
    result = await push.send_test(session, row)
    await session.commit()
    return result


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
