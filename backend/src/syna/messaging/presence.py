"""Custom status, away by hand, paused notifications, typing indicators and the
presence of the people of a workspace.

Presence itself (online, away, offline) is derived by ``syna.realtime`` from
the live connections and from who set themselves as away. What a person shows
(status, away, notifications paused) reaches exactly the people who see them:
the members of their workspaces, and the guests who share with them a
conversation the guest can read now (``realtime.to_person``, resolved here).
These events are ephemeral: a client that reconnects loads the presence of its
workspace again.

A status is something a person typed for their colleagues: it is never sent to
a model, never mirrored into the memory or the search index, never put in an
e-mail, and the agent server does not return it.
"""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions, realtime
from syna.auth.models import User
from syna.blocks import service as blocks
from syna.errors import ApiError
from syna.messaging import conversations, throttle
from syna.messaging.access import ConversationAccess, recipients, require_access
from syna.messaging.models import UserStatus
from syna.messaging.schemas import MyStatus, PresenceOut, StatusOut, StatusUpdate, TypingIn
from syna.notifications.models import NotificationSettings
from syna.permissions import Principal
from syna.realtime.recipients import PERSON, Recipients
from syna.workspaces import people
from syna.workspaces.models import WorkspaceMember

_CURRENT = or_(UserStatus.expires_at.is_(None), UserStatus.expires_at > func.now())


def _status_out(row: UserStatus) -> StatusOut:
    return StatusOut(text=row.text, emoji=row.emoji, expires_at=row.expires_at)


async def availability(
    session: AsyncSession, user_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, PresenceOut]:
    """Presence, current status and pause of notifications of these people.

    What has ended (a status, a pause) is absent from the moment it ends.
    """
    presence = await realtime.presence_of(session, user_ids)
    statuses = {
        row.user_id: _status_out(row)
        for row in await session.scalars(
            select(UserStatus).where(UserStatus.user_id.in_(user_ids), _CURRENT)
        )
    }
    paused = dict(
        (
            await session.execute(
                select(NotificationSettings.user_id, NotificationSettings.paused_until).where(
                    NotificationSettings.user_id.in_(user_ids),
                    NotificationSettings.paused_until > func.now(),
                )
            )
        ).all()
    )
    zones = dict(
        (await session.execute(select(User.id, User.time_zone).where(User.id.in_(user_ids)))).all()
    )
    return {
        user_id: PresenceOut(
            user_id=user_id,
            presence=presence[user_id],
            status=statuses.get(user_id),
            notifications_paused_until=paused.get(user_id),
            time_zone=zones.get(user_id),
        )
        for user_id in user_ids
    }


async def my_status(session: AsyncSession, user_id: uuid.UUID) -> MyStatus:
    """What the person shows; a status past its end is removed on the way."""
    await session.execute(delete(UserStatus).where(UserStatus.user_id == user_id, ~_CURRENT))
    shown = (await availability(session, [user_id]))[user_id]
    away = await session.scalar(select(User.away).where(User.id == user_id))
    return MyStatus(
        status=shown.status,
        away=bool(away),
        notifications_paused_until=shown.notifications_paused_until,
    )


async def _people_who_see(
    session: AsyncSession, recipients: Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    """Among ``user_ids``: the members of the workspace with access who may know of
    the person, and its guests who share a conversation they can read now with them (or are
    the person)."""
    workspace_id, person = recipients.workspace_id, recipients.id
    if workspace_id is None or person is None:
        return ()
    members = await permissions.members_with_access(session, workspace_id, user_ids)
    guests = await permissions.members_with_access(
        session, workspace_id, set(user_ids) - members, guests=True
    )
    # What a guest reads decides whom they see: the same rule as their contacts.
    seeing = {
        guest
        for guest in guests
        if guest == person
        or person in await conversations.shared_with(session, workspace_id, guest)
    }
    return await people.who_know(session, workspace_id, person, members) | seeing


realtime.register_recipients(PERSON, _people_who_see)


async def announce(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Tell the people who see the person what they show now: ``status.changed``."""
    shown = (await availability(session, [user_id]))[user_id]
    data = {
        "user_id": user_id,
        "status": shown.status,
        "notifications_paused_until": shown.notifications_paused_until,
    }
    # Every workspace where the membership gives access, whatever the person signed in with:
    # a stream whose session does not satisfy a workspace's two-step requirement gets none.
    person = Principal(user_id=user_id, two_step_verified=True)
    workspaces = permissions.workspace_scope(person, guests=True).subquery()
    for workspace_id in await session.scalars(select(workspaces.c.workspace_id)):
        await realtime.publish_ephemeral(
            session, "status.changed", data, realtime.to_person(workspace_id, user_id)
        )


async def set_status(session: AsyncSession, user_id: uuid.UUID, payload: StatusUpdate) -> None:
    """Set the person's status; an empty one clears it."""
    if not payload.text and not payload.emoji:
        await clear_status(session, user_id)
        return
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "status.expiry_in_past",
            "The moment the status clears must be in the future",
        )
    throttle.admit_status_change(user_id)
    values = {"text": payload.text, "emoji": payload.emoji, "expires_at": payload.expires_at}
    await session.execute(
        insert(UserStatus)
        .values(user_id=user_id, **values)
        .on_conflict_do_update(index_elements=[UserStatus.user_id], set_=values)
    )
    await announce(session, user_id)


async def clear_status(session: AsyncSession, user_id: uuid.UUID) -> None:
    throttle.admit_status_change(user_id)
    await session.execute(delete(UserStatus).where(UserStatus.user_id == user_id))
    await announce(session, user_id)


async def set_away(session: AsyncSession, user_id: uuid.UUID, away: bool) -> None:
    """Show the person as away while connected, or as their connections say again."""
    throttle.admit_status_change(user_id)
    await realtime.set_away(session, user_id, away)


async def list_presence(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[PresenceOut]:
    """Presence and status of every member of the workspace with access, guests included,
    as the member list shows them to the caller."""
    known = await people.seen(session, principal, workspace_id)
    everyone = list(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id,
                people.among(WorkspaceMember.user_id, known),
            )
        )
    )
    members = sorted(
        await permissions.members_with_access(session, workspace_id, everyone, guests=True),
        key=str,
    )
    shown = await availability(session, members)
    return [shown[user_id] for user_id in members]


async def typing(
    session: AsyncSession, access: ConversationAccess, thread_root_id: uuid.UUID | None = None
) -> None:
    """Tell the readers of a conversation that the caller is typing.

    Clients show it for a few seconds and send it again while the person keeps typing.
    """
    throttle.admit(throttle.typing, access.user_id)
    conversation = access.conversation
    try:
        await blocks.ensure_delivered(session, conversation, access.user_id)
    except ApiError:
        # Nothing is coming.
        return
    await realtime.publish_ephemeral(
        session,
        "typing",
        {
            "conversation_id": conversation.id,
            "user_id": access.user_id,
            "thread_root_id": thread_root_id,
        },
        recipients(conversation),
    )


@realtime.client_message("typing")
async def _typing_from_stream(
    session: AsyncSession, principal: Principal, message: dict[str, Any]
) -> None:
    """``{"type": "typing", "conversation_id": ..., "thread_root_id": ...}`` on the stream."""
    access = await require_access(session, principal, uuid.UUID(message["conversation_id"]))
    await typing(session, access, TypingIn.model_validate(message).thread_root_id)
