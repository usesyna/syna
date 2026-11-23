"""Presence, derived from the live connections of every API process.

A person is ``online`` while one of their connections is active, ``away`` while
they are connected but idle everywhere or set themselves as away by hand
(``User.away``), ``offline`` otherwise. Each process
refreshes the rows of its own connections; a row that is no longer refreshed
(a process that died) stops counting after :data:`PRESENCE_TTL`.
"""

import uuid
from collections.abc import Collection
from datetime import timedelta
from typing import Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import Principal
from syna.realtime.models import RealtimeConnection
from syna.realtime.publishing import publish_ephemeral
from syna.realtime.recipients import to_person

Presence = Literal["online", "away", "offline"]

# Seconds between two heartbeats of a process: frames to its clients, refresh of its rows.
HEARTBEAT_INTERVAL = 20.0
PRESENCE_TTL = timedelta(seconds=3 * HEARTBEAT_INTERVAL)

# First key of the advisory locks taken per user while their presence changes.
_PRESENCE_LOCK = 0x7379

_LIVE = RealtimeConnection.last_seen_at > func.now() - PRESENCE_TTL


async def presence_of(
    session: AsyncSession, user_ids: Collection[uuid.UUID], *, by_hand: bool = True
) -> dict[uuid.UUID, Presence]:
    """The presence of each of these users.

    ``by_hand=False``: from their connections alone, leaving out who set themselves as
    away (whether they are in the app, for e-mail and push).
    """
    presence: dict[uuid.UUID, Presence] = dict.fromkeys(user_ids, "offline")
    if not user_ids:
        return presence
    active = func.bool_or(RealtimeConnection.active)
    if by_hand:
        active = active & ~func.bool_or(User.away)
    rows = await session.execute(
        select(RealtimeConnection.user_id, active)
        .join(User, User.id == RealtimeConnection.user_id)
        .where(RealtimeConnection.user_id.in_(user_ids), _LIVE)
        .group_by(RealtimeConnection.user_id)
    )
    for user_id, online in rows:
        presence[user_id] = "online" if online else "away"
    return presence


async def _presence_before_change(session: AsyncSession, user_id: uuid.UUID) -> Presence | None:
    """Read presence if the per-user lock is immediately available.

    Under contention, connection changes still update their own rows to keep them
    in sync with the hub's heartbeats. Notifications and manual away changes can be skipped.
    """
    if not await session.scalar(
        select(func.pg_try_advisory_xact_lock(_PRESENCE_LOCK, func.hashtext(str(user_id))))
    ):
        return None
    return (await presence_of(session, [user_id]))[user_id]


async def _announce_change(
    session: AsyncSession, user_id: uuid.UUID, before: Presence | None
) -> None:
    """Tell the people who see the user when their presence changed."""
    if before is None:
        return
    after = (await presence_of(session, [user_id]))[user_id]
    if after == before:
        return
    # Every workspace where the membership gives access, whatever the person signed in with:
    # a stream whose session does not satisfy a workspace's two-step requirement gets none.
    person = Principal(user_id=user_id, two_step_verified=True)
    workspaces = permissions.workspace_scope(person, guests=True).subquery()
    for workspace_id in await session.scalars(select(workspaces.c.workspace_id)):
        await publish_ephemeral(
            session,
            "presence.changed",
            {"user_id": user_id, "presence": after},
            to_person(workspace_id, user_id),
        )


async def connect(
    session: AsyncSession, hub_id: uuid.UUID, connection_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    before = await _presence_before_change(session, user_id)
    session.add(RealtimeConnection(id=connection_id, hub_id=hub_id, user_id=user_id))
    await session.flush()
    await _announce_change(session, user_id, before)


async def set_active(
    session: AsyncSession, connection_id: uuid.UUID, user_id: uuid.UUID, active: bool
) -> None:
    before = await _presence_before_change(session, user_id)
    await session.execute(
        update(RealtimeConnection)
        .where(RealtimeConnection.id == connection_id)
        .values(active=active)
    )
    await _announce_change(session, user_id, before)


async def disconnect(session: AsyncSession, connection_id: uuid.UUID, user_id: uuid.UUID) -> None:
    before = await _presence_before_change(session, user_id)
    await session.execute(delete(RealtimeConnection).where(RealtimeConnection.id == connection_id))
    await _announce_change(session, user_id, before)


async def set_away(session: AsyncSession, user_id: uuid.UUID, away: bool) -> None:
    """Show the user as away while connected (``away``), or as their connections say."""
    before = await _presence_before_change(session, user_id)
    if before is None:
        return
    await session.execute(update(User).where(User.id == user_id).values(away=away))
    await _announce_change(session, user_id, before)


async def refresh(session: AsyncSession, hub_id: uuid.UUID) -> None:
    await session.execute(
        update(RealtimeConnection)
        .where(RealtimeConnection.hub_id == hub_id)
        .values(last_seen_at=func.now())
    )


async def prune(session: AsyncSession) -> int:
    """Delete the rows of connections whose process stopped refreshing them."""
    result = await session.execute(delete(RealtimeConnection).where(~_LIVE))
    return result.rowcount
