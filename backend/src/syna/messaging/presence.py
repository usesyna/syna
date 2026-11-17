"""Custom status, typing indicators and the presence of the people of a workspace.

Presence itself (online, away, offline) is derived by ``syna.realtime`` from
the live connections. These events are ephemeral: a client that reconnects
loads the presence of its workspace again.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions, realtime
from syna.errors import ApiError
from syna.messaging import throttle
from syna.messaging.access import ConversationAccess, recipients, require_access
from syna.messaging.models import UserStatus
from syna.messaging.schemas import PresenceOut, StatusOut, StatusUpdate, TypingIn
from syna.permissions import Principal
from syna.workspaces.models import WorkspaceMember

_CURRENT = or_(UserStatus.expires_at.is_(None), UserStatus.expires_at > func.now())


def _status_out(row: UserStatus) -> StatusOut:
    return StatusOut(text=row.text, emoji=row.emoji, expires_at=row.expires_at)


async def get_status(session: AsyncSession, user_id: uuid.UUID) -> StatusOut | None:
    row = await session.scalar(select(UserStatus).where(UserStatus.user_id == user_id, _CURRENT))
    return _status_out(row) if row is not None else None


async def _publish_status(
    session: AsyncSession, user_id: uuid.UUID, status_out: StatusOut | None
) -> None:
    """Tell the people who share a workspace with the user."""
    workspaces = permissions.workspace_scope(Principal(user_id=user_id), guests=True).subquery()
    for workspace_id in await session.scalars(select(workspaces.c.workspace_id)):
        await realtime.publish_ephemeral(
            session,
            "status.changed",
            {"user_id": user_id, "status": status_out},
            realtime.to_workspace(workspace_id),
        )


async def set_status(
    session: AsyncSession, user_id: uuid.UUID, payload: StatusUpdate
) -> StatusOut | None:
    """Set the caller's status; an empty one clears it."""
    if not payload.text and not payload.emoji:
        await clear_status(session, user_id)
        return None
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "messaging.status_expiry_in_past",
            "The expiry must be in the future",
        )
    values = {"text": payload.text, "emoji": payload.emoji, "expires_at": payload.expires_at}
    await session.execute(
        insert(UserStatus)
        .values(user_id=user_id, **values)
        .on_conflict_do_update(index_elements=[UserStatus.user_id], set_=values)
    )
    status_out = StatusOut(**values)
    await _publish_status(session, user_id, status_out)
    return status_out


async def clear_status(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(delete(UserStatus).where(UserStatus.user_id == user_id))
    await _publish_status(session, user_id, None)


async def list_presence(session: AsyncSession, workspace_id: uuid.UUID) -> list[PresenceOut]:
    """Presence and status of every member of the workspace with access."""
    everyone = list(
        await session.scalars(
            select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
        )
    )
    members = sorted(
        await permissions.members_with_access(session, workspace_id, everyone), key=str
    )
    presence = await realtime.presence_of(session, members)
    statuses = {
        row.user_id: _status_out(row)
        for row in await session.scalars(
            select(UserStatus).where(UserStatus.user_id.in_(members), _CURRENT)
        )
    }
    return [
        PresenceOut(user_id=user_id, presence=presence[user_id], status=statuses.get(user_id))
        for user_id in members
    ]


async def typing(
    session: AsyncSession, access: ConversationAccess, thread_root_id: uuid.UUID | None = None
) -> None:
    """Tell the readers of a conversation that the caller is typing.

    Clients show it for a few seconds and send it again while the person keeps typing.
    """
    throttle.admit(throttle.typing, access.user_id)
    conversation = access.conversation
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
