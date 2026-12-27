"""The hub: the WebSocket connections of one API process and the listener that feeds them.

Every process listens on one PostgreSQL notification channel. A notification
either says that durable events were committed (the hub reads the new rows of
``realtime_events`` in sequence order), carries an ephemeral event, or asks to
check the sessions of a user again. For each event the hub asks which of the
people connected to it may receive it right now, and queues the frame
on their connections.

The hub starts listening with its first connection and stops with its last one.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC
from typing import Any

import psycopg
from fastapi import HTTPException, Response, WebSocket, WebSocketDisconnect
from pydantic_core import to_jsonable_python
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import func, make_url, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.util.concurrency import await_only

from syna import crypto, events, limits, permissions
from syna.auth.models import PersonalAccessToken, User, UserSession
from syna.auth.principal import (
    Principal,
    app_admitted,
    principal_from_access_token,
)
from syna.config import get_settings
from syna.db import SessionDep, SessionLocal
from syna.errors import ApiError
from syna.ratelimit import RateLimiter
from syna.realtime import presence, tickets
from syna.realtime.models import RealtimeEvent
from syna.realtime.publishing import CHANNEL, frame, notify, publish
from syna.realtime.recipients import Recipients, resolve, to_users, to_workspace
from syna.security import hash_token
from syna.workspaces.switches import changed_actions

logger = logging.getLogger("syna.realtime")

# Close codes a client must tell apart.
CLOSE_UNAUTHENTICATED = 4401  # no session, or the session has ended: sign in again
# The client fell behind, or a waiting frame could not be checked: reconnect with its cursor.
CLOSE_SLOW_CONSUMER = 4408
CLOSE_TRY_AGAIN = 1013  # the server cannot serve the stream right now
CLOSE_TOO_MANY = 4429  # too many streams or frames from the person: do not reconnect at once

# Frames a connection may have waiting before it is considered too slow.
QUEUE_SIZE = 1000
# Events replayed to a resuming client; beyond that it reloads its state.
REPLAY_LIMIT = 1000
_BATCH = 500
_ATTACH_TIMEOUT = 10.0
# The pause of the listener after a failure, and the attempts at delivering the stored
# events of one notification before they are left to the next one.
_PAUSE = 1.0
_DISPATCH_ATTEMPTS = 3

# (session, principal, message): a message sent by a client over its stream.
ClientHandler = Callable[[AsyncSession, Principal, dict[str, Any]], Awaitable[None]]

_client_handlers: dict[str, ClientHandler] = {}


def client_message(type: str) -> Callable[[ClientHandler], ClientHandler]:
    """Register the handler of a message type clients send over the stream.

    The handler runs in its own transaction, committed for it. An
    ``HTTPException`` or a ``ValueError`` is reported to the client as an
    ``error`` frame, with the code of the ``ApiError`` when it is one.
    """

    def register(handler: ClientHandler) -> ClientHandler:
        if type in _client_handlers or type in ("ping", "presence"):
            raise ValueError(f"A handler for {type!r} messages is already registered")
        _client_handlers[type] = handler
        return handler

    return register


class Connection:
    """One WebSocket: the frames waiting for it and why it is being closed."""

    def __init__(self, principal: Principal, session_hash: str) -> None:
        self.id = uuid.uuid4()
        self.principal = principal
        self.session_hash = session_hash
        # Durable events up to this sequence were replayed or are left to the client.
        self.last_seq = 0
        self.closing: tuple[int, str] | None = None
        # (seq, frame, recipients, epoch) of each frame waiting to be sent.
        self.queue: asyncio.Queue[
            tuple[int | None, str, Recipients | None, int, str | None] | None
        ] = asyncio.Queue(QUEUE_SIZE)
        # Grows with every change that may have revoked access (see ``revoke``).
        self.epoch = 0
        self.rechecked: dict[Recipients, bool] = {}
        # The presence stored for this stream, the one the client asked for last, and the
        # task that stores it (``Hub.want_active``).
        self.active = True
        self.wanted_active = True
        self.presence_task: asyncio.Task[None] | None = None

    @property
    def user_id(self) -> uuid.UUID:
        return self.principal.user_id

    def send(
        self,
        text: str,
        seq: int | None = None,
        recipients: Recipients | None = None,
        subject: str | None = None,
    ) -> None:
        if self.closing is not None:
            return
        try:
            self.queue.put_nowait((seq, text, recipients, self.epoch, subject))
        except asyncio.QueueFull:
            self.close(CLOSE_SLOW_CONSUMER, "Too many events are waiting: reconnect")

    def close(self, code: int, reason: str = "") -> None:
        if self.closing is None:
            self.closing = (code, reason)
            # Nothing more is sent: a client that comes back resumes from its cursor.
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(None)

    def revoke(self) -> None:
        """Access may have been revoked: the frames already waiting are checked again
        against the access of now before they are sent (``_write``)."""
        self.epoch += 1
        self.rechecked = {}


async def _checked_frame(
    connection: Connection,
    recipients: Recipients,
    text: str,
    *,
    cached: bool = False,
    subject: str | None = None,
    seq: int | None = None,
) -> str | None:
    """The frame as the connection may read it now.

    A frame waiting since a revocation is checked on its own when it is written: a
    revocation committed meanwhile may not have been heard yet. ``cached`` (the replay of
    a resuming client) uses again the answer given for the same audience since the last
    revocation.
    """
    if subject:
        cached = False
    if cached and recipients in connection.rechecked:
        return text if connection.rechecked[recipients] else None
    epoch = connection.epoch
    checked = text
    async with SessionLocal() as session:
        allowed = bool(
            await resolve(session, recipients, [connection.user_id])
        ) and not await TwoStepHold(recipients).holds_out(session, connection)
        if allowed and subject:
            # An edit or withdrawal forgets the exact event, even if the recipient
            # still reads the conversation and the revocation notification is delayed.
            allowed = (
                await session.scalar(select(RealtimeEvent.seq).where(RealtimeEvent.seq == seq))
                is not None
            )
            if allowed and subject.startswith("message:"):
                from syna.messaging import messages
                from syna.messaging.references import filter_message_payload

                try:
                    message, access = await messages.require_message(
                        session, connection.principal, uuid.UUID(subject.removeprefix("message:"))
                    )
                    allowed = message.deleted_at is None and not await messages.withheld(
                        session, [message], connection.principal
                    )
                    if allowed:
                        envelope = json.loads(text)
                        data = envelope["data"]
                        if envelope["type"] == "notification.created":
                            from syna.messaging.models import NotificationKind
                            from syna.messaging.notifications import message_delivery_allowed

                            if data["kind"] == NotificationKind.MESSAGE_REMINDER:
                                allowed = (
                                    await session.scalar(
                                        select(messages.Message.id).where(
                                            messages.Message.id == message.id,
                                            messages.reminder_visible(connection.principal),
                                        )
                                    )
                                    is not None
                                )
                            elif access.conversation.direct_key:
                                allowed = bool(
                                    await session.scalar(
                                        select(
                                            message_delivery_allowed(
                                                connection.principal,
                                                access.conversation.direct_key,
                                                ordinary=data["kind"]
                                                == NotificationKind.DIRECT_MESSAGE,
                                            )
                                        )
                                    )
                                )
                        changed = await filter_message_payload(session, connection.principal, data)
                        if "message" in data:
                            from_global = message.id in await messages.merged_message_ids(
                                session, [message], connection.principal
                            )
                            changed |= data["message"].get("from_global") != from_global
                            data["message"]["from_global"] = from_global
                        if changed:
                            checked = json.dumps(envelope, separators=(",", ":"))
                except ApiError:
                    allowed = False
    if epoch != connection.epoch:
        # Revoked again meanwhile: check with the access of now.
        return await _checked_frame(
            connection, recipients, text, cached=cached, subject=subject, seq=seq
        )
    if cached:
        connection.rechecked[recipients] = allowed
    return checked if allowed else None


class TooManyConnections(Exception):
    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


# Frames received, per stream and per person (``limits``).
_frames_of_connection = RateLimiter(
    limits.STREAM_FRAMES_PER_CONNECTION, limits.STREAM_FRAMES_WINDOW
)
_frames_of_person = RateLimiter(limits.STREAM_FRAMES_PER_PERSON, limits.STREAM_FRAMES_WINDOW)


def _admit_frame(connection: Connection) -> bool:
    """Count a frame from the client; False once it or its person sent too many."""
    return (
        _frames_of_connection.hit(str(connection.id)) is None
        and _frames_of_person.hit(str(connection.user_id)) is None
    )


def cursor_of(seq: int) -> str:
    """The cursor a client sees for a position of the stream: opaque, and different every
    time it is made, so that it tells nothing of the events of other people."""
    return crypto.encrypt(f"stream:{seq:020d}")


async def current_cursor(session: AsyncSession) -> str:
    """Take a position before startup reads so the client can replay changes during them."""
    return cursor_of(await session.scalar(select(func.max(RealtimeEvent.seq))) or 0)


SNAPSHOT_HEADER = "Syna-Realtime-Snapshot"
SNAPSHOT_RESPONSE = {
    200: {
        "headers": {
            SNAPSHOT_HEADER: {
                "description": (
                    "Stream position of the HTTP snapshot, comparable to a durable frame's at."
                ),
                "schema": {"type": "string"},
            }
        }
    }
}


async def read_snapshot(response: Response, session: SessionDep) -> None:
    """Read the watermark and the HTTP data in the same database snapshot."""
    await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    await read_snapshot_watermark(response, session)


async def read_snapshot_watermark(response: Response, session: SessionDep) -> None:
    """Record the stream watermark before reading HTTP data at the current isolation level."""
    watermark = await session.scalar(
        select(RealtimeEvent.created_at).order_by(RealtimeEvent.seq.desc()).limit(1)
    )
    if watermark is not None:
        response.headers[SNAPSHOT_HEADER] = watermark.astimezone(UTC).isoformat(
            timespec="microseconds"
        )


def seq_of(cursor: str | None) -> int | None:
    """The position a cursor stands for; None when it is not one."""
    if not cursor:
        return None
    try:
        kind, _, value = crypto.decrypt(cursor).partition(":")
    except crypto.DecryptionError:
        return None
    return int(value) if kind == "stream" and value.isdigit() else None


def _conninfo() -> str:
    url = make_url(get_settings().database_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


class Hub:
    def __init__(self) -> None:
        self.id = uuid.uuid4()
        # The last durable event handed to the connections of this process.
        self.last_seq = 0
        self._connections: dict[uuid.UUID, set[Connection]] = {}
        self._tasks: list[asyncio.Task[None]] = []
        self._listening = asyncio.Event()
        self._lock = asyncio.Lock()

    def connections(self, user_id: uuid.UUID | None = None) -> list[Connection]:
        if user_id is not None:
            return list(self._connections.get(user_id, ()))
        return [connection for group in self._connections.values() for connection in group]

    async def attach(self, connection: Connection) -> None:
        """Start delivering to the connection, and listening if it is the first one.

        Raises :class:`TooManyConnections` over the limits of ``syna.limits``.
        """
        async with self._lock:
            if len(self._connections.get(connection.user_id, ())) >= (
                limits.STREAM_CONNECTIONS_PER_PERSON
            ):
                raise TooManyConnections(CLOSE_TOO_MANY, "Too many streams are open")
            if len(self.connections()) >= limits.STREAM_CONNECTIONS_PER_PROCESS:
                raise TooManyConnections(CLOSE_TRY_AGAIN, "The server has too many streams")
            self._connections.setdefault(connection.user_id, set()).add(connection)
            if not self._tasks:
                self._listening = asyncio.Event()
                self._tasks = [
                    asyncio.create_task(self._listen()),
                    asyncio.create_task(self._beat()),
                ]
            listening = self._listening
        await asyncio.wait_for(listening.wait(), _ATTACH_TIMEOUT)
        async with SessionLocal() as session:
            await presence.connect(session, self.id, connection.id, connection.user_id)
            await session.commit()

    async def detach(self, connection: Connection) -> None:
        tasks: list[asyncio.Task[None]] = []
        if connection.presence_task is not None:
            connection.presence_task.cancel()
            await asyncio.gather(connection.presence_task, return_exceptions=True)
        async with self._lock:
            group = self._connections.get(connection.user_id, set())
            if connection not in group:
                return  # refused by ``attach``
            group.discard(connection)
            if not group:
                self._connections.pop(connection.user_id, None)
            if not self._connections:
                tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        async with SessionLocal() as session:
            await presence.disconnect(session, connection.id, connection.user_id)
            await session.commit()

    def want_active(self, connection: Connection, active: bool) -> None:
        """Store the presence the client asks for: at once, or once
        ``STREAM_PRESENCE_INTERVAL`` has passed since the last change, the last one asked."""
        connection.wanted_active = active
        if connection.presence_task is None or connection.presence_task.done():
            connection.presence_task = asyncio.create_task(self._store_presence(connection))

    async def _store_presence(self, connection: Connection) -> None:
        while connection.active != connection.wanted_active and connection.closing is None:
            active = connection.wanted_active
            await self.set_active(connection, active)
            connection.active = active
            await asyncio.sleep(limits.STREAM_PRESENCE_INTERVAL)

    async def set_active(self, connection: Connection, active: bool) -> None:
        async with SessionLocal() as session:
            await presence.set_active(session, connection.id, connection.user_id, active)
            await session.commit()

    # --- Listening ----------------------------------------------------------

    async def _listen(self) -> None:
        listening = self._listening
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    _conninfo(), autocommit=True
                ) as connection:
                    await connection.execute(f"LISTEN {CHANNEL}")
                    if listening.is_set():
                        # Back after a lost connection: a revocation sent meanwhile was not
                        # heard. Then the stored events missed are caught up with.
                        self._recheck_all()
                        await self._dispatch_stored()
                    else:
                        async with SessionLocal() as session:
                            newest = await session.scalar(select(func.max(RealtimeEvent.seq)))
                        self.last_seq = newest or 0
                        listening.set()
                    async for notification in connection.notifies():
                        try:
                            await self._on_notification(json.loads(notification.payload))
                        except Exception:
                            logger.exception("Could not handle a realtime notification")
            except Exception:
                # Also a failed catch-up (a database error, not one of this connection):
                # the listener is never left ended.
                logger.exception("The realtime listener lost its connection: retrying")
                await asyncio.sleep(_PAUSE)

    async def _on_notification(self, message: dict[str, Any]) -> None:
        kind = message.get("k")
        if kind == "event":
            if message["seq"] > self.last_seq:
                await self._dispatch_retrying(message["seq"])
        elif kind == "ephemeral":
            recipients = Recipients.from_json(message["recipients"])
            text = frame(message["type"], message["data"], workspace_id=recipients.workspace_id)
            async with SessionLocal() as session:
                await self._deliver(session, recipients, text, None)
        elif kind == "sessions":
            await self._check_sessions(uuid.UUID(message["user_id"]))
        elif kind == "revoke":
            user_id = message.get("user_id")
            for connection in self.connections(uuid.UUID(user_id) if user_id else None):
                connection.revoke()
        elif kind == "reconnect":
            # What the sessions of the person satisfy changed: they come back and are
            # resolved again.
            for connection in self.connections(uuid.UUID(message["user_id"])):
                connection.close(CLOSE_TRY_AGAIN, "Reconnect")

    def _recheck_all(self) -> None:
        """Access may have changed without the listener hearing of it: what waits for every
        stream is checked again against the access of now when it is written."""
        for connection in self.connections():
            connection.revoke()

    async def _dispatch_retrying(self, until: int) -> None:
        """Deliver the stored events up to ``until``, trying again after a pause when that
        fails: no later notification is sure to come for them. The notifications that
        follow wait on the connection meanwhile, so their order is kept; after the last
        attempt the events are left to the next notification or a reconnect."""
        for attempt in range(1, _DISPATCH_ATTEMPTS + 1):
            try:
                await self._dispatch_stored(until=until)
                return
            except Exception:
                # A revocation may be waiting behind this notification, unheard.
                self._recheck_all()
                if attempt == _DISPATCH_ATTEMPTS:
                    raise
                logger.exception("Could not deliver the stored realtime events: trying again")
                await asyncio.sleep(_PAUSE)

    async def _dispatch_stored(self, until: int | None = None) -> None:
        """Deliver the durable events committed after the last one this process handled.

        A notification delivers the events up to its own (``until``): the ones committed
        after it wait for their notifications, behind the ephemeral events sent before
        them, so that a stream receives both in commit order.
        """
        async with SessionLocal() as session:
            while True:
                query = select(RealtimeEvent).where(RealtimeEvent.seq > self.last_seq)
                if until is not None:
                    query = query.where(RealtimeEvent.seq <= until)
                rows = (
                    await session.scalars(query.order_by(RealtimeEvent.seq).limit(_BATCH))
                ).all()
                for event in rows:
                    try:
                        recipients = Recipients.from_json(event.recipients)
                        await self._deliver(
                            session, recipients, event_frame(event), event.seq, event_subject(event)
                        )
                    except Exception:
                        logger.exception("Could not deliver the realtime event %d", event.seq)
                    self.last_seq = event.seq
                if len(rows) < _BATCH:
                    return

    async def _deliver(
        self,
        session: AsyncSession,
        recipients: Recipients,
        text: str,
        seq: int | None,
        subject: str | None = None,
    ) -> None:
        held = TwoStepHold(recipients)
        for user_id in await resolve(session, recipients, list(self._connections)):
            for connection in self.connections(user_id):
                if not await held.holds_out(session, connection):
                    connection.send(text, seq, recipients, subject)

    # --- Heartbeat and revocation -------------------------------------------

    async def _beat(self) -> None:
        while True:
            await asyncio.sleep(presence.HEARTBEAT_INTERVAL)
            try:
                async with SessionLocal() as session:
                    await presence.refresh(session, self.id)
                    await session.commit()
                await self._check_sessions()
            except Exception:
                logger.exception("The realtime heartbeat failed")
            if self._listening.is_set():
                # Everything up to last_seq is already queued on every connection.
                text = frame("heartbeat", None, seq=cursor_of(self.last_seq))
                for connection in self.connections():
                    connection.send(text)

    async def _check_sessions(self, user_id: uuid.UUID | None = None) -> None:
        """Close the connections whose browser session (or bot token) has ended or whose
        account is off."""
        connections = self.connections(user_id)
        if not connections:
            return
        hashes = {c.session_hash for c in connections}
        async with SessionLocal() as session:
            valid = set(
                await session.scalars(
                    select(UserSession.token_hash)
                    .join(User, User.id == UserSession.user_id)
                    .where(
                        UserSession.token_hash.in_(hashes),
                        UserSession.expires_at > func.now(),
                        User.is_active,
                        app_admitted(),
                    )
                )
            )
            if any(c.principal.is_bot for c in connections):
                valid |= set(
                    await session.scalars(
                        select(PersonalAccessToken.token_hash)
                        .join(User, User.id == PersonalAccessToken.user_id)
                        .where(
                            PersonalAccessToken.token_hash.in_(hashes),
                            or_(
                                PersonalAccessToken.expires_at.is_(None),
                                PersonalAccessToken.expires_at > func.now(),
                            ),
                            User.is_active,
                        )
                    )
                )
        for connection in connections:
            if connection.session_hash not in valid:
                connection.close(CLOSE_UNAUTHENTICATED, "The session has ended")


class TwoStepHold:
    """Whether an event of a workspace must be kept from a connection.

    Recipients are resolved for people, whatever they signed in with. A
    workspace that requires two-step verification is out of the scope of a
    session that does not satisfy it (``syna.permissions``): that session gets
    none of its events either.
    """

    def __init__(self, recipients: Recipients) -> None:
        self.workspace_id = recipients.workspace_id
        self._required: bool | None = None

    async def holds_out(self, session: AsyncSession, connection: Connection) -> bool:
        if connection.principal.two_step_verified or self.workspace_id is None:
            return False
        if self._required is None:
            self._required = await permissions.requires_two_step(session, self.workspace_id)
        return self._required


def event_frame(event: RealtimeEvent) -> str:
    return frame(
        event.type,
        event.payload,
        seq=cursor_of(event.seq),
        at=event.created_at.astimezone(UTC),
        workspace_id=event.workspace_id,
    )


def event_subject(event: RealtimeEvent) -> str | None:
    if event.type == "notification.created" and (message_id := event.payload.get("message_id")):
        # Older notification events only recorded the message id in the payload.
        return f"message:{message_id}"
    return event.subject


hub = Hub()


# --- The WebSocket endpoint -------------------------------------------------


async def serve(websocket: WebSocket, hub: Hub) -> None:
    """Run one client stream until it ends."""
    caller = await tickets.caller_of(websocket)
    if caller is None:
        await websocket.close(code=1008)
        return
    principal = credential = None
    if caller != tickets.NOBODY:
        async with SessionLocal() as session:
            principal = await caller.principal(session)
            if principal is not None:
                credential = await session.scalar(
                    select(UserSession.token_hash).where(UserSession.id == principal.session_id)
                )
    else:
        # Bots, which are not browsers, send their token: a bot token only.
        scheme, _, token = websocket.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token:
            async with SessionLocal() as session:
                principal = await principal_from_access_token(session, token.strip())
            if principal is not None and not principal.is_bot:
                principal = None
            credential = hash_token(token.strip())
    await websocket.accept(caller.protocol)
    if caller.stale:
        await websocket.close(CLOSE_TRY_AGAIN, "Ask for another ticket")
        return
    if principal is None or credential is None:
        await websocket.close(CLOSE_UNAUTHENTICATED, "Not authenticated")
        return
    connection = Connection(principal, credential)
    try:
        await hub.attach(connection)
        await _greet(websocket, connection, seq_of(websocket.query_params.get("cursor")))
        reader = asyncio.create_task(_read(websocket, connection, hub))

        def reader_done(task: asyncio.Task[None]) -> None:
            if not task.cancelled() and not isinstance(task.exception(), WebSocketDisconnect):
                logger.error("A realtime connection failed", exc_info=task.exception())
            # The client went away: wake the writer up so the stream ends.
            connection.close(1000)

        reader.add_done_callback(reader_done)
        try:
            await _write(websocket, connection)
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
    except TooManyConnections as refused:
        await websocket.close(refused.code, refused.reason)
    except TimeoutError:
        await websocket.close(CLOSE_TRY_AGAIN, "The event stream is not available")
    except (WebSocketDisconnect, RuntimeError):
        pass  # the client went away
    finally:
        await hub.detach(connection)


async def _greet(websocket: WebSocket, connection: Connection, cursor: int | None) -> None:
    """Say hello and, when the client resumes from a cursor, replay what it missed.

    The events are read first and their session left: checking access takes a session of
    its own, and one held meanwhile by each resuming client could leave none in the pool.
    """
    replay: list[RealtimeEvent] = []
    async with SessionLocal() as session:
        newest = await session.scalar(select(func.max(RealtimeEvent.seq))) or 0
        resumed = False
        if cursor is not None and cursor <= newest:
            oldest = await session.scalar(select(func.min(RealtimeEvent.seq)))
            # Resuming is lossless only if nothing after the cursor was pruned.
            if cursor >= (oldest - 1 if oldest is not None else 0):
                replay = list(
                    await session.scalars(
                        select(RealtimeEvent)
                        .where(RealtimeEvent.seq > cursor, RealtimeEvent.seq <= newest)
                        .order_by(RealtimeEvent.seq)
                        .limit(REPLAY_LIMIT + 1)
                    )
                )
                resumed = len(replay) <= REPLAY_LIMIT
    hello = {
        "user_id": str(connection.user_id),
        "resumed": resumed,
        "heartbeat_interval": presence.HEARTBEAT_INTERVAL,
    }
    position = cursor if resumed and cursor is not None else newest
    await websocket.send_text(frame("hello", hello, seq=cursor_of(position)))
    if resumed:
        for event in replay:
            # As for a waiting frame: an answer given before a revocation that arrives
            # meanwhile (also while it is awaited) is asked again.
            recipients = Recipients.from_json(event.recipients)
            checked = await _checked_frame(
                connection,
                recipients,
                event_frame(event),
                cached=True,
                subject=event_subject(event),
                seq=event.seq,
            )
            if checked is not None:
                await websocket.send_text(checked)
    connection.last_seq = newest


async def _write(websocket: WebSocket, connection: Connection) -> None:
    while True:
        item = await connection.queue.get()
        if item is None:
            code, reason = connection.closing or (1000, "")
            await websocket.close(code, reason)
            return
        seq, text, recipients, epoch, subject = item
        if recipients is not None and (subject or epoch < connection.epoch):
            try:
                checked = await _checked_frame(
                    connection, recipients, text, subject=subject, seq=seq
                )
            except Exception:
                # Never sent unchecked: the client reconnects and is replayed the frame from
                # its cursor, checked then.
                logger.exception("Could not check access to a waiting realtime frame")
                connection.close(CLOSE_SLOW_CONSUMER, "Reconnect")
                continue
            if checked is None:
                continue
            text = checked
        if seq is None or seq > connection.last_seq:
            await websocket.send_text(text)


async def _read(websocket: WebSocket, connection: Connection, hub: Hub) -> None:
    while True:
        try:
            message = json.loads(await websocket.receive_text())
        except (ValueError, KeyError):
            message = None
        if not _admit_frame(connection):
            connection.close(CLOSE_TOO_MANY, "Too many messages")
            return
        kind = message.get("type") if isinstance(message, dict) else None
        if kind == "ping":
            connection.send(frame("pong", None))
        elif kind == "presence" and message.get("state") in ("active", "away"):
            hub.want_active(connection, message["state"] == "active")
        elif kind in _client_handlers:
            await _handle(connection, kind, message)
        else:
            connection.send(_error(None, "realtime.unknown_message", "Unknown message type"))


async def _handle(connection: Connection, kind: str, message: dict[str, Any]) -> None:
    try:
        async with SessionLocal() as session:
            await _client_handlers[kind](session, connection.principal, message)
            await session.commit()
    except ApiError as exc:
        connection.send(_error(kind, exc.code, exc.detail, exc.params))
    except HTTPException as exc:
        connection.send(_error(kind, "realtime.refused", str(exc.detail)))
    except (ValueError, KeyError, TypeError):
        connection.send(_error(kind, "realtime.invalid_message", "Invalid message"))
    except Exception:
        logger.exception("The handler of %r client messages failed", kind)
        connection.send(_error(kind, "realtime.failed", "The request failed"))


def _error(
    request: str | None, code: str, detail: str, params: dict[str, Any] | None = None
) -> str:
    """An ``error`` frame: the body of an API error plus the client message it answers."""
    data = {"request": request, "detail": detail, "code": code, "params": params or {}}
    return frame("error", to_jsonable_python(data))


# --- Reacting to access changes ---------------------------------------------

_SESSION_ENDED = frozenset(
    {
        "user.deactivate",
        "user.reset_password",
        "user.change_password",
        "user.set_password",
        "user.remove_passkeys",
        "auth.sign_out",
        "session.end",
        "session.end_others",
    }
)
# What the sessions of a person satisfy changed: their streams start again.
_SESSION_CHANGED = frozenset({"two_step.enable", "two_step.disable", "user.reset_two_step"})
_SCOPE_CHANGED = frozenset(
    {
        "member.remove",
        "member.change_status",
        "member.change_role",
        "member.change_projects",
        "member.change_clearance",
        "member.change_access",
        "project_member.add",
        "project_member.change_role",
        "project_member.remove",
        "project.change_visibility",
        "workspace.change_settings",
        "project.trash",
        "project.restore",
        "workspace.restore",
    }
)


def refresh_access(session: AsyncSession, workspace_id: uuid.UUID, recipients: Recipients) -> None:
    """Refresh approved recipients after a membership change has committed."""
    _stage_reset(session, workspace_id, recipients, project_scope_changed=False)


def _stage_reset(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    recipients: Recipients,
    *,
    project_scope_changed: bool = True,
    revoked: bool = True,
) -> None:
    """Coalesce resets per transaction, including changes inside savepoints.

    ``revoked=False``: only content changed (it went to the trash, was deleted or
    rewritten), not who reads what. One revoking change in the transaction makes
    the whole reset revoking.
    """
    sync = session.sync_session
    key = "syna_access_resets"
    if key not in session.info:
        pending = session.info[key] = {}

        @sqlalchemy_event.listens_for(sync, "before_commit")
        def publish_pending(current):
            if current.in_nested_transaction():
                return
            current.flush()
            for (workspace, audience), (projects, revoking) in pending.pop(
                current.get_transaction(), {}
            ).items():
                data = {"workspace_id": workspace}
                if not projects:
                    data["project_scope_changed"] = False
                if not revoking:
                    data["revoked"] = False
                await_only(publish(session, "access.changed", data, audience))

        @sqlalchemy_event.listens_for(sync, "after_commit")
        def merge_savepoint(current):
            nested = current.get_nested_transaction()
            if nested is not None:
                parent = pending.setdefault(nested.parent, {})
                for signal, flags in pending.pop(nested, {}).items():
                    parent[signal] = _merge_flags(flags, parent.get(signal))

        @sqlalchemy_event.listens_for(sync, "after_transaction_end")
        def discard(current, transaction):
            pending.pop(transaction, None)

    transaction = sync.get_nested_transaction() or sync.get_transaction() or sync.begin()
    signals = session.info[key].setdefault(transaction, {})
    signal = (workspace_id, recipients)
    signals[signal] = _merge_flags((project_scope_changed, revoked), signals.get(signal))


def _merge_flags(flags: tuple[bool, bool], other: tuple[bool, bool] | None) -> tuple[bool, bool]:
    """Project scope changed, revoked: either change of the transaction counts."""
    if other is None:
        return flags
    return flags[0] or other[0], flags[1] or other[1]


async def _on_event(session: AsyncSession, event: events.Event) -> None:
    """Close the streams of ended sessions at once and tell clients when access changed.

    Events are filtered at delivery whatever happens here: this only makes the
    reaction of the clients prompt.
    """
    if event.action in _SESSION_ENDED | _SESSION_CHANGED:
        user_id = event.target_id if event.target_type == "user" else event.actor_user_id
        kind = "sessions" if event.action in _SESSION_ENDED else "reconnect"
        if user_id is not None:
            await notify(session, {"k": kind, "user_id": user_id})
        return
    if event.workspace_id is None:
        return
    if event.action == "workspace.change_settings":
        changes = event.metadata.get("changes", {})
        if not _changes_who_enters(event) and not changed_actions(changes):
            return
        recipients = Recipients("workspace_settings_reset", id=event.workspace_id)
    elif "access_user_ids" in event.payload:
        if not event.payload["access_user_ids"]:
            return
        recipients = to_users(event.payload["access_user_ids"], workspace_id=event.workspace_id)
    elif event.target_type == "user" and event.target_id:
        recipients = to_users([uuid.UUID(event.target_id)])
    elif "user_id" in event.metadata:
        recipients = to_users([uuid.UUID(event.metadata["user_id"])])
    else:
        recipients = to_workspace(event.workspace_id)
    # What a person may do changed, not what they read.
    offers_only = event.action == "member.change_duties" or (
        event.action == "workspace.change_settings" and not _changes_who_enters(event)
    )
    content_only = offers_only or _content_only(event)
    _stage_reset(
        session,
        event.workspace_id,
        recipients,
        # Trashing content leaves project membership and visibility unchanged.
        project_scope_changed=not content_only
        and event.action
        not in {
            "page.trash",
            "database_row.bulk_trash",
            "memory_item.trash",
            # Content changes project, the projects people reach stay the same.
            "project.moved_imported_items",
        },
        revoked=not content_only,
    )


def _changes_who_enters(event: events.Event) -> bool:
    """Whether a change of the settings is of the sessions or the applications let in."""
    changes = event.metadata.get("changes", {})
    return "require_two_step" in changes or permissions.Action.CONNECT_APPS in changed_actions(
        changes
    )


# Content that goes to the trash or is deleted for good: whoever read it still reads it
# there, or nobody does. Clients refresh what they show without dropping it first.
_CONTENT_REMOVALS = frozenset({"page.trash", "page.purge", "whiteboard.trash", "whiteboard.purge"})
# Memory items purged because their source deleted or rewrote them (an edited or deleted
# message, a purged page), with the facts that rested on them.
_CONTENT_PURGES = frozenset(
    {"source_deleted", "source_withdrawn", "page_removed", "evidence_purged"}
)


def _content_only(event: events.Event) -> bool:
    """Whether the event changes content and leaves who reads what as it was.

    A move inside the same project keeps the readers: raising the level under the new
    parent is its own ``page.change_level``, which revokes.
    """
    if event.action in _CONTENT_REMOVALS:
        return True
    if event.action == "page.move":
        return event.metadata["from"]["project_id"] == event.metadata["to"]["project_id"]
    if event.action == "memory_item.trash":
        # The mirror of trashed content, or an item its source deleted.
        return event.metadata.get("reason") == "source"
    if event.action == "memory_item.purge":
        return event.metadata.get("reason") in _CONTENT_PURGES
    return False


# Changes after which frames already queued for a slow client may no longer be its own: of
# what a person reaches in the workspace, of a conversation, and of where content is (its
# level, project, audience or the trash), which the events about it and its comments follow.
_REVOKING = _SCOPE_CHANGED | {
    "conversation_member.remove",
    "conversation_bot.remove",
    "conversation.change_visibility",
    "conversation.change_level",
    # Pages, databases and their rows, whiteboards.
    "page.change_level",
    "page.change_privacy",
    "page.move",
    "page.trash",
    "page.purge",
    "database_row.bulk_trash",
    "whiteboard.change_level",
    "whiteboard.move",
    "whiteboard.trash",
    "whiteboard.purge",
    # Bots and the tokens their streams use.
    "bot.deactivate",
    "bot_token.revoke",
    "token.revoke",
    # Memory items, and the audiences content is restricted to.
    "memory_item.raise_level",
    "memory_item.change_audience",
    "memory_item.trash",
    "memory_item.purge",
    "project.moved_imported_items",
    "audience.change_members",
    "audience.delete",
    "connection.purge",
    "sample_workspace.remove",
    "workspace.trash",
}


async def _on_revoking_event(session: AsyncSession, event: events.Event) -> None:
    """Have every process check the frames waiting for the people concerned again."""
    if event.action == "workspace.change_settings" and not _changes_who_enters(event):
        return
    user_id = None
    if event.target_type == "user" and event.target_id:
        user_id = event.target_id
    elif "user_id" in event.metadata:
        user_id = str(event.metadata["user_id"])
    elif "bot_user_id" in event.metadata:
        user_id = str(event.metadata["bot_user_id"])
    await notify(session, {"k": "revoke", "user_id": user_id})


events.subscribe(_on_revoking_event, actions=_REVOKING)
# Conversation publishers already signal these changes to the affected clients.
# Audience membership edits made by messaging follow those same signals.
_CACHE_RESETS = _REVOKING - {
    "audience.change_members",
    "bot.deactivate",
    "bot_token.revoke",
    "conversation.change_level",
    "conversation.change_visibility",
    "conversation_member.remove",
    "token.revoke",
}
events.subscribe(
    _on_event,
    actions=_SESSION_ENDED | _SESSION_CHANGED | _CACHE_RESETS | {"member.change_duties"},
)
