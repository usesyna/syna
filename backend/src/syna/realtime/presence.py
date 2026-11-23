"""Presence, derived from the live connections of every API process.

A person is ``online`` while one of their connections is active, ``away`` while
they are connected but idle everywhere or set themselves as away by hand
(``User.away``), ``offline`` otherwise. Each process
refreshes the rows of its own connections; a row that is no longer refreshed
(a process that died) stops counting after :data:`PRESENCE_TTL`.
"""

import asyncio
import logging
import uuid
from collections.abc import Collection
from datetime import timedelta
from typing import Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import Principal
from syna.db import SessionLocal, after_outer_commit, lock_timeout
from syna.errors import is_lock_unavailable
from syna.realtime.models import RealtimeConnection
from syna.realtime.publishing import publish_ephemeral
from syna.realtime.recipients import to_person

Presence = Literal["online", "away", "offline"]

# Seconds between two heartbeats of a process: frames to its clients, refresh of its rows.
HEARTBEAT_INTERVAL = 20.0
PRESENCE_TTL = timedelta(seconds=3 * HEARTBEAT_INTERVAL)

# First key of the advisory locks taken per user while their presence changes.
_PRESENCE_LOCK = 0x7379
_LOCK_WAIT = "1s"

_LIVE = RealtimeConnection.last_seen_at > func.now() - PRESENCE_TTL
logger = logging.getLogger(__name__)
_pending_announcements: set[uuid.UUID] = set()
_announcement_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}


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


async def _lock_presence(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        select(func.pg_advisory_xact_lock(_PRESENCE_LOCK, func.hashtext(str(user_id))))
    )


async def _presence_before_change(session: AsyncSession, user_id: uuid.UUID) -> Presence | None:
    """Let connection changes proceed after a brief wait for the per-user lock."""
    try:
        async with session.begin_nested(), lock_timeout(session, _LOCK_WAIT):
            await _lock_presence(session, user_id)
    except DBAPIError as exc:
        if is_lock_unavailable(exc):
            return None
        raise
    return (await presence_of(session, [user_id]))[user_id]


def _schedule_announcement(user_id: uuid.UUID) -> None:
    _pending_announcements.add(user_id)
    if user_id not in _announcement_tasks:
        _announcement_tasks[user_id] = asyncio.create_task(_announce_current(user_id))


async def _announce_current(user_id: uuid.UUID) -> None:
    try:
        while user_id in _pending_announcements:
            try:
                async with SessionLocal.begin() as session, lock_timeout(session, _LOCK_WAIT):
                    await _lock_presence(session, user_id)
                    # Commits from here on can request another read.
                    _pending_announcements.discard(user_id)
                    current = (await presence_of(session, [user_id]))[user_id]
                    await _publish_presence(session, user_id, current)
            except DBAPIError as exc:
                if not is_lock_unavailable(exc):
                    raise
                _pending_announcements.add(user_id)
                await asyncio.sleep(0.25)
    except Exception:
        logger.exception("Could not announce current presence")
    finally:
        _pending_announcements.discard(user_id)
        _announcement_tasks.pop(user_id, None)


async def _announce_change(
    session: AsyncSession, user_id: uuid.UUID, before: Presence | None
) -> None:
    """Tell the people who see the user when their presence changed."""
    if before is None:
        after_outer_commit(session, f"presence:{user_id}", lambda: _schedule_announcement(user_id))
        return
    after = (await presence_of(session, [user_id]))[user_id]
    if after != before:
        await _publish_presence(session, user_id, after)


async def _publish_presence(session: AsyncSession, user_id: uuid.UUID, current: Presence) -> None:
    # Every workspace where the membership gives access, whatever the person signed in with:
    # a stream whose session does not satisfy a workspace's two-step requirement gets none.
    person = Principal(user_id=user_id, two_step_verified=True)
    workspaces = permissions.workspace_scope(person, guests=True).subquery()
    for workspace_id in await session.scalars(select(workspaces.c.workspace_id)):
        await publish_ephemeral(
            session,
            "presence.changed",
            {"user_id": user_id, "presence": current},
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
    async with lock_timeout(session, _LOCK_WAIT):
        await _lock_presence(session, user_id)
        before = (await presence_of(session, [user_id]))[user_id]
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
