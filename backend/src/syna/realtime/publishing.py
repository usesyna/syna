"""Publishing: how an event enters the stream.

A durable event is a row of ``realtime_events`` written in the transaction of
the change, plus a ``NOTIFY`` that wakes every API process once the transaction
commits. An ephemeral event (typing, presence) travels in the ``NOTIFY`` payload
alone: it is not stored and cannot be replayed.

A domain that forwards durable events elsewhere (the signed requests sent to
bots) registers a hook with :func:`on_publish`: it is called with every durable
event, in the transaction of the change, once the event is stored. It
registers one with :func:`on_forget` too, to drop what it still holds of a
subject whose content was replaced or deleted, as the stored events are.
"""

import json
import uuid
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic_core import to_jsonable_python
from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.realtime.models import RealtimeEvent
from syna.realtime.recipients import Recipients

# How long a durable event stays available to a client that reconnects.
EVENT_RETENTION = timedelta(hours=1)
# The PostgreSQL notification channel every API process listens on.
CHANNEL = "syna_realtime"
# Advisory lock that orders the durable events (see ``publish``).
_PUBLISH_LOCK = 0x73796E615F7274
# PostgreSQL refuses a notification payload of 8000 bytes or more.
_MAX_NOTIFY_BYTES = 7900

# (session, type, payload as JSON values, recipients, subject). The global sequence of
# the event stays inside the process: clients only ever see opaque cursors.
PublishHook = Callable[[AsyncSession, str, Any, Recipients, str | None], Awaitable[None]]
_publish_hooks: list[PublishHook] = []


def on_publish(hook: PublishHook) -> PublishHook:
    """Call ``hook`` with every durable event, in the transaction that publishes it.

    It runs while the publishing lock is held: it may insert rows and enqueue
    jobs, never wait for a row lock.
    """
    _publish_hooks.append(hook)
    return hook


ForgetHook = Callable[[AsyncSession, Collection[str]], Awaitable[None]]
_forget_hooks: list[ForgetHook] = []


def on_forget(hook: ForgetHook) -> ForgetHook:
    """Call ``hook`` with the subjects :func:`forget` removes, in its transaction."""
    _forget_hooks.append(hook)
    return hook


def frame(
    type: str,
    data: Any,
    *,
    seq: str | None = None,
    at: datetime | None = None,
    workspace_id: uuid.UUID | None = None,
) -> str:
    """The envelope sent to clients, as JSON text. ``seq`` is the opaque cursor of the
    stream after this frame (``hub.cursor_of``)."""
    return json.dumps(
        {
            "type": type,
            "seq": seq,
            "at": (at or datetime.now(UTC)).isoformat(timespec="microseconds"),
            "workspace_id": str(workspace_id) if workspace_id else None,
            "data": data,
        },
        separators=(",", ":"),
    )


async def notify(session: AsyncSession, message: dict[str, Any]) -> None:
    """Send a small JSON message to every API process when the transaction commits."""
    payload = json.dumps(to_jsonable_python(message), separators=(",", ":"))
    if len(payload.encode()) > _MAX_NOTIFY_BYTES:
        raise ValueError("The event is too large to be sent without being stored: use publish()")
    await session.execute(select(func.pg_notify(CHANNEL, payload)))


async def publish(
    session: AsyncSession,
    type: str,
    data: Any,
    recipients: Recipients,
    *,
    subject: str | None = None,
) -> int:
    """Publish a durable event in the transaction of the change; returns its sequence.

    Name a ``subject`` when the payload carries content that can be deleted (the
    text of a message): :func:`forget` then removes the event with it.

    Call it after the last write of the change, right before the commit: it
    takes a lock held until the transaction ends, so that sequences are
    assigned in commit order. A client that has seen sequence ``n`` has then
    seen every earlier event addressed to it, which is what makes resuming from
    a cursor lossless. A transaction that has published only reads, publishes
    again and commits: waiting for a row lock while holding this one could
    deadlock with a transaction that holds the row and is about to publish.
    """
    await order_publication(session)
    payload = to_jsonable_python(data)
    seq = await session.scalar(
        insert(RealtimeEvent)
        .values(
            workspace_id=recipients.workspace_id,
            type=type,
            recipients=recipients.to_json(),
            payload=payload,
            subject=subject,
            # The publication lock makes this timestamp a stream watermark.
            # Keep it increasing even when two events share a clock tick.
            created_at=func.greatest(
                func.clock_timestamp(),
                select(RealtimeEvent.created_at)
                .order_by(RealtimeEvent.seq.desc())
                .limit(1)
                .scalar_subquery()
                + timedelta(microseconds=1),
            ),
        )
        .returning(RealtimeEvent.seq)
    )
    await notify(session, {"k": "event", "seq": seq})
    for hook in _publish_hooks:
        await hook(session, type, payload, recipients, subject)
    return seq


async def order_publication(session: AsyncSession) -> None:
    """Order a read of derived event state with changes that publish their own events."""
    await session.execute(select(func.pg_advisory_xact_lock(_PUBLISH_LOCK)))


async def forget(session: AsyncSession, *subjects: str) -> None:
    """Remove the stored events of these subjects: their content was deleted or replaced and
    must not be replayed to a client that resumes. Publish what happened to it afterwards."""
    await session.execute(delete(RealtimeEvent).where(RealtimeEvent.subject.in_(subjects)))
    for hook in _forget_hooks:
        await hook(session, subjects)


async def publish_ephemeral(
    session: AsyncSession, type: str, data: Any, recipients: Recipients
) -> None:
    """Publish an event that is delivered to whoever is connected and then forgotten.

    It is sent when the transaction commits and has no sequence. Keep it small.
    """
    await notify(
        session, {"k": "ephemeral", "type": type, "recipients": recipients.to_json(), "data": data}
    )
