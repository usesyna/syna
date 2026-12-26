"""Realtime collaboration: one room per page that is being edited.

The WebSocket endpoint speaks the Yjs sync and awareness protocol of the
``y-websocket`` provider. The server holds the authoritative document of every
open page in memory (a :class:`Room`), relays updates between the connected
clients and stores the document in PostgreSQL:

* a short while after the last change (`SAVE_DEBOUNCE_SECONDS`), at least every
  `SAVE_MAX_WAIT_SECONDS` while changes keep coming, and when the last client
  leaves. What is stored is the whole document as one merged update, so there
  is no log of updates to compact;
* the plain text and the JSON snapshot are derived here from the document,
  never taken from a client.

Access goes through ``syna.permissions`` when a client connects, again once it
is in its room (before anything is sent or applied), and again every
`ACCESS_RECHECK_SECONDS` (at once after a change made through this API): a
member who lost access is disconnected, one who became a viewer stops being
able to write. Document updates from viewers are dropped; their awareness
(cursor, name) is relayed like everyone else's.

Rooms live in the memory of one process. Running several API processes needs
every connection of a page to reach the same process (routing by page id) or a
channel that relays updates between processes; see "Realtime" in
website/docs/reference/architecture.md. What a process
stores, and every change of access, is announced to the others: a stored state
reaches a client only once its access is checked again.
"""

import asyncio
import contextlib
import contextvars
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any, NoReturn

import psycopg
from fastapi import HTTPException, WebSocket, status
from pycrdt import (
    Awareness,
    Decoder,
    Doc,
    Encoder,
    Snapshot,
    TransactionEvent,
    YMessageType,
    YSyncMessageType,
    create_awareness_message,
    create_sync_message,
    create_update_message,
    handle_sync_message,
    read_message,
    write_message,
)
from sqlalchemy import func, make_url, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocketState

from syna import derived, events, permissions
from syna.auth.models import User
from syna.auth.principal import SESSION_COOKIE, principal_from_session_token
from syna.config import get_settings
from syna.cross_site import origin_allowed
from syna.db import SessionLocal, after_outer_commit
from syna.errors import ApiError
from syna.events import Event
from syna.pages import dependencies, document, locking, reading, service
from syna.pages.models import DOCUMENT_KINDS, Page, PageKind, PageRevision, PageRevisionAgent
from syna.workspaces.models import Role

log = logging.getLogger(__name__)

SAVE_DEBOUNCE_SECONDS = 2.0
SAVE_MAX_WAIT_SECONDS = 10.0
ACCESS_RECHECK_SECONDS = 5.0
# Messages waiting for a client that reads too slowly, before it is disconnected.
OUTBOX_LIMIT = 1024

# Close codes a client can tell apart from a network failure, to stop reconnecting.
CLOSE_UNAUTHENTICATED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_SNAPSHOT_ONLY = 4409
# An update, or the document it would produce, is over the size limit of the room.
CLOSE_TOO_LARGE = 4413
# The connection sent more messages per second than allowed.
CLOSE_RATE_LIMITED = 4429

# Colors of the cursors, picked by user so that a person keeps theirs.
COLORS = (
    "#e03131",
    "#c2255c",
    "#9c36b5",
    "#6741d9",
    "#3b5bdb",
    "#1971c2",
    "#0c8599",
    "#099268",
    "#2f9e44",
    "#e8590c",
    "#f08c00",
    "#5c940d",
)

_QUERY_AWARENESS = 3
_STORED_SNAPSHOT = b"\x04"
_WRITING_UPDATE = 4
_WRITING_RESULT = 5
_INSERT_ANSWER = 6
_INSERT_RESULT = 7
_MAX_WRITING_PROPOSAL = 128 * 1024
# After the codes the writing protocol uses in either direction.
_READ_ONLY = bytes([8])
_WRITABLE = bytes([9])
_DOCUMENT_IDENTITY = bytes([10])
_EMPTY_UPDATE = b"\x00\x00"

# Before a document is stored, each guard may put back what the server owns in it (the
# state of living blocks, set by ``syna.automations``): ``guard(session, page_id, doc)``
# changes ``doc`` in place and returns whether it did. Connected clients receive it.
DocumentGuard = Callable[[AsyncSession, uuid.UUID, Doc], Awaitable[bool]]
document_guards: list[DocumentGuard] = []
# What a protocol message adds around the update it carries: its types and its length.
_FRAME_OVERHEAD = 16


class PageGone(LookupError):
    """The page does not exist (any more)."""


class InactiveTenancy(PageGone):
    """The document is still there, and its pending changes can wait for restore."""


class UpdateRejected(Exception):
    """A client sent an update its room refuses. The connection closes with the reason."""

    def __init__(self, reason: str, code: int = CLOSE_TOO_LARGE) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


class DocumentTooLarge(Exception):
    """A write from the server would make the document exceed its limit: nothing is written."""


class VersionConflict(Exception):
    """The content changed since the version the caller read."""

    def __init__(self, version: int) -> None:
        super().__init__(f"The content is at version {version}")
        self.version = version


class _Denied(Exception):
    def __init__(self, code: int) -> None:
        self.code = code


# What an ``authorize`` function raises to refuse a connection with a close code.
Denied = _Denied

# What a server-side write commits together with its change, given the transaction and
# the version the change makes (see `RoomManager.write`).
type Record = Callable[[AsyncSession, int], Awaitable[None]]
type DraftChange = Callable[[AsyncSession, Doc], Awaitable[None]]


@dataclass
class _Unrecorded:
    """What must be written with a room change, in the context of its original caller."""

    record: Record
    context: contextvars.Context


@dataclass
class _UnconfirmedStore:
    xid: int
    editors: set[uuid.UUID | None]
    agent_revision: service.AgentRevision | None


class Connection:
    """A client of a room."""

    def __init__(self, websocket: WebSocket, user_id: uuid.UUID, can_write: bool) -> None:
        self.websocket = websocket
        self.user_id = user_id
        self.can_write = can_write
        self.wants_ack = False
        self.room: Room | None = None
        self.report_capability = False
        self.reported_write: bool | None = None
        self.report_document_identity = False
        self.reported_document_identity = False
        self.projection: Doc | None = None
        self.projected_content = None
        self.sent_content = False
        self.outbox: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue(OUTBOX_LIMIT)
        # Awareness client ids announced through this connection, removed when it closes.
        self.awareness_clients: set[int] = set()
        # Every awareness client id it ever announced or removed: there is a limit.
        self.announced: set[int] = set()
        # Stamped into the awareness state of this client, when set: see `Room.receive`.
        self.identity: dict[str, Any] | None = None
        self.close_code: int | None = None
        self.close_reason: str | None = None
        # Wakes the watcher: to close the connection, or to check access again now.
        # Set from the start: access is checked again once the connection is in its room.
        self.wake = asyncio.Event()
        self.wake.set()
        # Cleared while an access check is pending (the first one, or one requested by
        # a change): nothing is applied from, or sent to, the client until it passes.
        self.checked = asyncio.Event()
        self.generation = 0
        # Token bucket of the messages the client may send.
        self._tokens = float(get_settings().realtime_max_messages_per_second * 2)
        self._refilled_at = time.monotonic()

    def send(self, message: bytes | None) -> None:
        if message is None:
            return
        try:
            self.outbox.put_nowait((self.room.sequence if self.room else 0, message))
        except asyncio.QueueFull:
            # The client reconnects and synchronizes again from its own state.
            self.close(status.WS_1013_TRY_AGAIN_LATER)

    def allow_message(self) -> bool:
        """Whether the client may send one more message now: a burst of two seconds' worth."""
        rate = get_settings().realtime_max_messages_per_second
        now = time.monotonic()
        self._tokens = min(rate * 2, self._tokens + (now - self._refilled_at) * rate)
        self._refilled_at = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True

    def close(self, code: int, reason: str | None = None) -> None:
        if self.close_code is None:
            self.close_code = code
            self.close_reason = reason
        self.wake.set()


def _stamp(state: str, identity: dict[str, Any]) -> str:
    """The awareness state (JSON) with ``identity`` merged into its ``user`` field."""
    value = json.loads(state)
    if not isinstance(value, dict):
        return state
    user = value.get("user")
    value["user"] = {**(user if isinstance(user, dict) else {}), **identity}
    return json.dumps(value)


class Room:
    """The live document of a page and the clients connected to it.

    Other kinds of content (see ``syna.whiteboards``) subclass it and override
    :meth:`persist`; the manager that owns the room is set when it opens.
    An update over ``SYNA_REALTIME_MAX_UPDATE_BYTES``, or one that would make
    the document exceed ``SYNA_REALTIME_MAX_DOCUMENT_BYTES``, is refused and
    its sender is disconnected: the document in memory and the stored one stay
    within the bounds.
    """

    model: type[Any] = Page
    is_board = False

    def __init__(self, page_id: uuid.UUID, kind: PageKind, state: bytes | None, version: int):
        self.page_id = page_id
        self.kind = kind
        self.doc: Doc = document.load(state)
        self.version = version
        self.sequence = 0
        self.connections: set[Connection] = set()
        # Connections plus callers working on the document through the manager.
        self.users = 0
        self._dirty = False
        self.deferred = False
        self._stored_snapshot = self._acknowledgement(self.doc)
        self._unconfirmed_store: _UnconfirmedStore | None = None
        # What must be stored with the pending changes (see `store`).
        self.unrecorded: list[_Unrecorded] = []
        self.last_editor_id: uuid.UUID | None = None
        self.content_editors: set[uuid.UUID | None] = set()
        self.lock = asyncio.Lock()
        self.client_updates_allowed = asyncio.Event()
        self.client_updates_allowed.set()
        self.agent_revision: service.AgentRevision | None = None
        self._applying_stored = False
        self._origin: Connection | None = None
        self._changed_at = 0.0
        self._dirty_since = 0.0
        self._autosave: asyncio.Task[None] | None = None
        self.manager: RoomManager = rooms
        # An estimate of the size of the stored document, exact when checked.
        self.size = len(state or b"")
        self.awareness = Awareness(self.doc)
        # The server is not a participant.
        self.awareness.set_local_state(None)
        self.awareness.observe(self._on_awareness)
        self._subscription = self.doc.observe(self._on_update)

    # --- Clients ------------------------------------------------------------

    def join(self, connection: Connection) -> None:
        connection.room = self
        self.connections.add(connection)
        if connection.wants_ack:
            connection.send(self._stored_snapshot)
        connection.send(create_sync_message(self.doc))
        self._send_awareness(connection)

    def leave(self, connection: Connection) -> None:
        self.connections.discard(connection)
        self.awareness.remove_awareness_states(list(connection.awareness_clients), None)
        # The clocks kept for its clients too, unless another connection of the user has them.
        for client_id in connection.announced:
            if not any(client_id in other.awareness_clients for other in self.connections):
                self.awareness.meta.pop(client_id, None)

    async def receive(self, connection: Connection, message: bytes) -> None:
        """Handle one protocol message. Raises on a malformed one."""
        kind = message[0]
        if kind == YMessageType.SYNC:
            if message[1] == YSyncMessageType.SYNC_STEP1:
                connection.send(handle_sync_message(message[1:], self.doc))
            elif connection.can_write:
                await self.apply_client_update(connection, read_message(message[2:]))
            # Updates from a viewer are dropped: the document they see stays the shared one.
        elif kind == YMessageType.AWARENESS:
            update = self._awareness_update(connection, read_message(message[1:]))
            if update is not None:
                self.awareness.apply_awareness_update(update, connection)
        elif kind == _QUERY_AWARENESS:
            self._send_awareness(connection)

    def _awareness_update(self, connection: Connection, update: bytes) -> bytes | None:
        """What a client may announce: only its own awareness clients, with its identity.

        A client cannot set, change or remove the state of an awareness client
        another user announced: those entries are dropped (a second tab or a
        reconnection of the same user is not another user). When the
        connection has an ``identity`` it is merged into the ``user`` field of
        every state, over what the client wrote, so nobody can present
        themselves as someone else.

        A state over ``SYNA_REALTIME_MAX_AWARENESS_BYTES``, or more awareness
        clients than ``SYNA_REALTIME_MAX_AWARENESS_CLIENTS`` over the life of
        the connection, is refused and the connection closed: the room keeps
        a bounded amount of presence for each client.
        """
        settings = get_settings()
        decoder = Decoder(update)
        entries: list[tuple[int, int, str]] = []
        for _ in range(decoder.read_var_uint()):
            client_id, clock = decoder.read_var_uint(), decoder.read_var_uint()
            state = decoder.read_var_string()
            if len(state.encode()) > settings.realtime_max_awareness_bytes:
                raise UpdateRejected(
                    "Awareness state too large: the limit is "
                    f"{settings.realtime_max_awareness_bytes} bytes"
                )
            if any(
                client_id in other.awareness_clients and other.user_id != connection.user_id
                for other in self.connections
            ):
                continue
            if connection.identity is not None:
                state = _stamp(state, connection.identity)
            entries.append((client_id, clock, state))
        announced = connection.announced | {client_id for client_id, _, _ in entries}
        if len(announced) > settings.realtime_max_awareness_clients:
            raise UpdateRejected(
                "Too many awareness clients: the limit is "
                f"{settings.realtime_max_awareness_clients}",
                CLOSE_RATE_LIMITED,
            )
        connection.announced = announced
        if not entries:
            return None
        encoder = Encoder()
        encoder.write_var_uint(len(entries))
        for client_id, clock, state in entries:
            encoder.write_var_uint(client_id)
            encoder.write_var_uint(clock)
            encoder.write_var_string(state)
        return encoder.to_bytes()

    async def apply_client_update(self, connection: Connection, update: bytes) -> None:
        if update == _EMPTY_UPDATE:
            return
        self._check_size(update)
        await self.validate_client_update(update)
        if not connection.can_write or connection.close_code is not None:
            return
        self._origin = connection
        try:
            self.doc.apply_update(update)
        finally:
            self._origin = None

    async def validate_client_update(self, update: bytes) -> None:
        """Check domain-specific rules before applying and broadcasting a client update."""

    async def apply_writing(
        self, connection: Connection, token: str, update: bytes, *, answer: bool
    ) -> bytes:
        from syna.pages import writing

        async with SessionLocal() as session:
            cookie = connection.websocket.cookies.get(SESSION_COOKIE)
            principal = await principal_from_session_token(session, cookie) if cookie else None
            if principal is None or principal.user_id != connection.user_id:
                raise writing.changed()
            found = await service.get_page(
                session, principal, self.page_id, Role.EDITOR, in_trash=False
            )
            proposal = await writing.lock_proposal(session, found, token)
            async with self.lock:
                while self.dirty:
                    await self.store()
                await connection.checked.wait()
                if not connection.can_write or proposal.expires_at < time.time():
                    raise writing.changed()
                await writing.check_context(session, found, proposal.context, editing=True)
                await self.lock_tenancy(session)
                await reading.lock_sources(session, self.page_id)
                await self.merge_stored(session)
                await reading.require_writable(session, self.page_id)
                await locking.require_unlocked(session, self.page_id)
                if len(update) > get_settings().realtime_max_update_bytes:
                    raise UpdateRejected("Writing update is too large", CLOSE_TOO_LARGE)
                draft = document.load(self.doc.get_update())
                if answer:
                    writing.insert_answer(draft, proposal, self.version, update.decode())
                else:
                    draft.apply_update(update)
                    writing.authorize_edit(
                        proposal,
                        self.version,
                        document.to_json(self.doc),
                        document.to_json(draft),
                    )
                for guard in document_guards:
                    await guard(session, self.page_id, draft)
                update = draft.get_update(self.doc.get_state())
                state = draft.get_update()
                self.within_limit(state)
                text, snapshot = document.derive(draft)
                version = await service.store_content(
                    session,
                    self.page_id,
                    state=state,
                    text=text,
                    snapshot=snapshot,
                    editor_id=connection.user_id,
                    has_inserted_answer=answer,
                )
                if version is None:
                    raise writing.changed()
                if answer:
                    await events.emit(
                        session,
                        "page.insert_answer",
                        workspace_id=found.page.workspace_id,
                        target_type="page",
                        target_id=self.page_id,
                        actor_user_id=connection.user_id,
                    )
                await service.keep_writing_version(
                    session,
                    self.page_id,
                    version,
                    connection.user_id,
                    agent=None if answer else PageRevisionAgent.ASSISTANT,
                )
                await session.commit()
                self._apply_stored_edit(connection, update, state, version)
        await announce_stored(self.page_id)
        return update

    def _apply_stored_edit(
        self, connection: Connection, update: bytes, state: bytes, version: int
    ) -> None:
        # The stored edit can now reach clients, including those in other processes.
        self._origin = connection
        self._applying_stored = True
        try:
            self.doc.apply_update(update)
        finally:
            self._origin = None
            self._applying_stored = False
        # Stored above with its author: nothing of it is pending.
        self.content_editors.discard(connection.user_id)
        self.size = len(state)
        self.version = version
        self._acknowledge(state)

    def _check_size(self, update: bytes) -> None:
        """Refuse an update that is too large, or that would make the document too large.

        The document is measured only when the sum of the updates accepted so
        far reaches the limit, since those overlap (edits replace content).
        """
        settings = get_settings()
        if len(update) > settings.realtime_max_update_bytes:
            raise UpdateRejected(
                f"Update too large: the limit is {settings.realtime_max_update_bytes} bytes"
            )
        self.check_document_size(update)

    def check_document_size(self, update: bytes) -> None:
        """Refuse an update that would make the document exceed its limit; count it otherwise."""
        limit = get_settings().realtime_max_document_bytes
        if self.size + len(update) > limit:
            self.size = len(self.doc.get_update())
            if self.size + len(update) > limit:
                raise UpdateRejected(f"Document too large: the limit is {limit} bytes")
        self.size += len(update)

    def _on_update(self, event: TransactionEvent) -> None:
        update = event.update
        if update == _EMPTY_UPDATE:
            return
        self.sequence += 1
        message = create_update_message(update)
        for connection in self.connections:
            if connection is not self._origin:
                connection.send(message)
        if self._origin is not None:
            self.note_editor(self._origin.user_id)
        if not self._applying_stored:
            self._changed()

    def note_editor(self, editor_id: uuid.UUID | None) -> None:
        self._mark_agent_revision_unknown()
        self.last_editor_id = editor_id
        if self.kind in DOCUMENT_KINDS:
            self.content_editors.add(editor_id)

    def _mark_agent_revision_unknown(self) -> None:
        if self.agent_revision is not None:
            self.agent_revision = replace(self.agent_revision, agent=None, label=None)
            self.content_editors.add(None)

    def _on_awareness(self, topic: str, event: tuple[dict[str, list[int]], object]) -> None:
        if topic != "update":
            return
        changes, origin = event
        present = changes["added"] + changes["updated"]
        if isinstance(origin, Connection):
            origin.awareness_clients.update(present)
            origin.awareness_clients.difference_update(changes["removed"])
        message = create_awareness_message(
            self.awareness.encode_awareness_update(present + changes["removed"])
        )
        # To the sender too: the y-websocket provider reconnects when it hears nothing
        # for 30 seconds, and the echo of its own heartbeat is what a lone client hears.
        for connection in self.connections:
            connection.send(message)

    def _send_awareness(self, connection: Connection) -> None:
        clients = list(self.awareness.states)
        if clients:
            connection.send(
                create_awareness_message(self.awareness.encode_awareness_update(clients))
            )

    def recheck(self) -> None:
        """Check the access of every client again now; they are held until it is confirmed."""
        for connection in self.connections:
            connection.generation += 1
            connection.checked.clear()
            connection.wake.set()

    def disconnect(self, code: int) -> None:
        for connection in self.connections:
            connection.close(code)

    # --- Persistence --------------------------------------------------------

    def _acknowledgement(self, doc: Doc) -> bytes | None:
        if self.kind in DOCUMENT_KINDS:
            return _STORED_SNAPSHOT + Snapshot.from_doc(doc).encode()
        return None

    def _acknowledge(self, state: bytes) -> None:
        if self.kind in DOCUMENT_KINDS:
            self._stored_snapshot = self._acknowledgement(document.load(state))
            for connection in self.connections:
                if connection.wants_ack:
                    connection.send(self._stored_snapshot)

    async def lock_tenancy(self, session: AsyncSession) -> None:
        """Keep the document's current workspace and project active through the write."""
        model = self.model
        statement = select(model.workspace_id, model.project_id).where(model.id == self.page_id)
        tenancy = (await session.execute(statement)).one_or_none()
        while tenancy is not None:
            active = await permissions.lock_active_tenancy(session, *tenancy)
            current = (await session.execute(statement)).one_or_none()
            if current == tenancy:
                self.deferred = not active
                if active:
                    return
                raise InactiveTenancy(self.page_id)
            tenancy = current
        self.deferred = False
        raise PageGone(self.page_id)

    def resume(self) -> None:
        if self.deferred and self._autosave is None:
            self._changed()

    @property
    def dirty(self) -> bool:
        return self._dirty or self._unconfirmed_store is not None

    @dirty.setter
    def dirty(self, value: bool) -> None:
        self._dirty = value

    def _changed(self) -> None:
        self._dirty = True
        self._schedule_save()

    def _schedule_save(self) -> None:
        self._changed_at = time.monotonic()
        if self._autosave is None:
            self._dirty_since = self._changed_at
            self._autosave = asyncio.create_task(self._save_later())

    async def _save_later(self) -> None:
        while True:
            wait = min(
                self._changed_at + SAVE_DEBOUNCE_SECONDS,
                self._dirty_since + SAVE_MAX_WAIT_SECONDS,
            )
            if wait <= time.monotonic():
                break
            await asyncio.sleep(wait - time.monotonic())
        self._autosave = None
        await self.save()
        await self.manager.evict_if_idle(self)

    async def save(self) -> None:
        """Store the pending changes. A failure is logged and tried again later."""
        try:
            async with self.lock:
                await self.store()
        except (InactiveTenancy, DocumentTooLarge):
            pass
        except PageGone:
            self.dirty = False
        except (SQLAlchemyError, OSError):
            log.exception("Could not store page %s; trying again", self.page_id)
            self._schedule_save()

    async def store(
        self,
        *,
        session: AsyncSession | None = None,
        record: Record | None = None,
    ) -> int:
        """Store the document if it changed; returns its version. Call with the lock held.

        With ``session``, the document is stored and committed in its transaction; with
        ``record``, what is written with it (see :meth:`RoomManager.write`).
        """
        if not self.dirty:
            return self.version
        if record is not None:
            self.unrecorded.append(_Unrecorded(record, contextvars.copy_context()))

        async with contextlib.AsyncExitStack() as stack:
            if session is None:
                session = await stack.enter_async_context(SessionLocal())
            await self.lock_tenancy(session)
            await self.lock_renamed_row(session, self.agent_revision)
            if self._unconfirmed_store is not None:
                # A rename whose commit is unknown may be stored again in this transaction.
                await self.lock_renamed_row(session, self._unconfirmed_store.agent_revision)
            # The page row lock also waits for an earlier store whose commit is in flight.
            await self.merge_stored(session)
            if previous := self._unconfirmed_store:
                committed = await session.scalar(select(func.txid_status(previous.xid)))
                self._unconfirmed_store = None
                if committed == "committed":
                    self.unrecorded.clear()
                else:
                    self._retry_edits(previous.editors, previous.agent_revision)
            if not self._dirty:
                return self.version

            for guard in document_guards if self.kind in DOCUMENT_KINDS else ():
                await guard(session, self.page_id, self.doc)
            editors, self.content_editors = self.content_editors, set()
            agent_revision, self.agent_revision = self.agent_revision, None
            self._dirty = False
            xid = None
            stored = self.doc.get_update()
            try:
                version = await self.persist(
                    session, editors=editors, agent_revision=agent_revision
                )
                if version is not None:
                    for entry in self.unrecorded:
                        if entry.record is record:
                            await entry.record(session, version)
                        else:
                            await asyncio.create_task(
                                entry.record(session, version), context=entry.context
                            )
                    if self.unrecorded or agent_revision is not None:
                        xid = await session.scalar(select(func.txid_current()))
                await session.commit()
            except DocumentTooLarge:
                raise
            except BaseException:
                if xid is None:
                    self._retry_edits(editors, agent_revision)
                else:
                    self._unconfirmed_store = _UnconfirmedStore(xid, editors, agent_revision)
                raise
            self.unrecorded.clear()
            if version is None:
                self.disconnect(CLOSE_FORBIDDEN)
                raise PageGone(self.page_id)
            self.version = version
            self._acknowledge(stored)
            return version

    def _retry_edits(
        self, editors: set[uuid.UUID | None], agent_revision: service.AgentRevision | None
    ) -> None:
        self._dirty = True
        self.content_editors.update(editors)
        self.agent_revision = replace(agent_revision, retry=True) if agent_revision else None
        self._mark_agent_revision_unknown()

    async def _stored(self, session: AsyncSession) -> Any:
        """The stored ``state`` and ``version``, the row locked until the transaction ends."""
        return (
            await session.execute(
                select(Page.state, Page.version)
                .where(Page.id == self.page_id)
                # A manual checkpoint can take a key share lock while the room stores content.
                .with_for_update(key_share=True)
            )
        ).one_or_none()

    async def lock_renamed_row(
        self, session: AsyncSession, agent_revision: service.AgentRevision | None
    ) -> None:
        """Lock the values of a row an agent renames before its page: an edit of its cells
        takes them in this order too."""
        if self.kind is PageKind.ROW and agent_revision is not None and agent_revision.title:
            await service.lock_row_version(session, self.page_id)

    async def merge_stored(self, session: AsyncSession) -> None:
        """Apply what another process stored since this room last did (an automation's write).

        Yjs updates merge, so nothing of either side is lost; connected clients
        receive the difference as an ordinary edit, once their access is confirmed
        again. Call with the lock held.
        """
        row = await self._stored(session)
        if row is None or row.version == self.version or not row.state:
            return
        # Measured on a copy first: the edits of this room merged with what is stored
        # elsewhere may exceed the limit, and are then neither applied nor sent.
        merged = document.load(self.doc.get_update())
        merged.apply_update(row.state)
        size = len(merged.get_update())
        if size > get_settings().realtime_max_document_bytes:
            self._overflow()
        self.apply_stored(row.state, row.version, size)

    def apply_stored(
        self, state: bytes, version: int, size: int, *, update: bytes | None = None
    ) -> None:
        """Publish committed content after asking each connection to confirm its access."""
        self.recheck()
        self._applying_stored = True
        try:
            self.doc.apply_update(update if update is not None else state)
        finally:
            self._applying_stored = False
        self._mark_agent_revision_unknown()
        self.version = version
        self.size = size
        self._acknowledge(state)

    def apply_measured(self, change: Callable[[Doc], bool | None]) -> bool:
        """Make a change from the server, measured on a copy first, so that the document of
        connected editors stays within the limit their own updates are held to.

        ``change`` returns False when it changed nothing. Raises `DocumentTooLarge`, with
        nothing applied, when the change would exceed the limit.
        """
        draft = document.load(self.doc.get_update())
        if change(draft) is False:
            return False
        update = draft.get_update(self.doc.get_state())
        try:
            self.check_document_size(update)
        except UpdateRejected as rejected:
            raise DocumentTooLarge(rejected.reason) from None
        self.doc.apply_update(update)
        return True

    def within_limit(self, state: bytes) -> None:
        """The last check before a document is stored: never one over the limit."""
        if len(state) > get_settings().realtime_max_document_bytes:
            self._overflow()

    def _overflow(self) -> NoReturn:
        """Give up the edits of this room that would make the document too large.

        Its clients are disconnected and the room is dropped without storing them:
        the next one opened loads what is stored. Raises `DocumentTooLarge`.
        """
        limit = get_settings().realtime_max_document_bytes
        log.warning(
            "Page %s would exceed %s bytes: its unsaved edits are dropped", self.page_id, limit
        )
        self._dirty = False
        self._unconfirmed_store = None
        self.disconnect(CLOSE_TOO_LARGE)
        if self.manager._rooms.get(self.page_id) is self:
            del self.manager._rooms[self.page_id]
        raise DocumentTooLarge(f"Document too large: the limit is {limit} bytes")

    async def persist(
        self,
        session: AsyncSession,
        *,
        editors: set[uuid.UUID | None],
        agent_revision: service.AgentRevision | None,
    ) -> int | None:
        """Write the document, returning its new version or None when the page is gone."""
        state = self.doc.get_update()
        self.within_limit(state)
        # Other kinds of page lay out their document on their own: nothing to derive yet.
        text, snapshot = document.derive(self.doc) if self.kind in DOCUMENT_KINDS else ("", None)
        return await service.store_content(
            session,
            self.page_id,
            state=state,
            text=text,
            snapshot=snapshot,
            editor_id=self.last_editor_id,
            content_author_known=len(editors) == 1 and None not in editors,
            agent_revision=agent_revision,
            editor_ids={editor for editor in editors if editor is not None},
        )

    async def check_draft(self, session: AsyncSession, draft: Doc) -> None:
        """Make ``draft``, the document with a change the room does not have yet, fit to be
        stored, as :meth:`store` does with the document (see :meth:`RoomManager.write`)."""
        for guard in document_guards:
            await guard(session, self.page_id, draft)

    async def persist_draft(
        self,
        session: AsyncSession,
        draft: Doc,
        state: bytes,
        *,
        editor_id: uuid.UUID | None,
        agent_revision: service.AgentRevision | None,
        restored_from_id: uuid.UUID | None,
    ) -> int | None:
        """Write ``draft`` (``state`` is its update), returning its new version or None when
        the page is gone."""
        text, snapshot = document.derive(draft)
        return await service.store_content(
            session,
            self.page_id,
            state=state,
            text=text,
            snapshot=snapshot,
            editor_id=editor_id,
            agent_revision=agent_revision,
            restored_from_id=restored_from_id,
            restore_via_cli=restored_from_id is not None and editor_id is None,
        )

    @contextlib.contextmanager
    def pause_client_updates(self) -> Iterator[None]:
        """Keep incoming edits out of the content version about to be stored."""
        self.client_updates_allowed.clear()
        try:
            yield
        finally:
            self.client_updates_allowed.set()

    async def settle(self) -> None:
        """Store what is pending now instead of waiting for the debounce."""
        if self._autosave is not None:
            self._autosave.cancel()
            self._autosave = None
        await self.save()


# Every manager of this process, to reach all open rooms after a change of access.
_managers: list["RoomManager"] = []


class RoomManager:
    """The rooms of this process. Subclasses override :meth:`_load` for other content."""

    def __init__(self) -> None:
        self._rooms: dict[uuid.UUID, Room] = {}
        self._lock = asyncio.Lock()
        self._listener: asyncio.Task[None] | None = None
        _managers.append(self)

    async def identify(self, user_id: uuid.UUID) -> dict[str, Any] | None:
        """What the server stamps into the ``user`` of a client's awareness; None: nothing."""
        async with SessionLocal() as session:
            name = await session.scalar(select(User.name).where(User.id == user_id))
        return {"id": str(user_id), "name": name or "", "color": COLORS[user_id.int % len(COLORS)]}

    @contextlib.asynccontextmanager
    async def open(self, page_id: uuid.UUID) -> AsyncIterator[Room]:
        """The room of a page, loaded from the database when nobody has it open.

        The room stays in memory at least until the block ends; when its last
        user leaves, the document is stored and the room is dropped.
        """
        async with self._lock:
            room = self._rooms.get(page_id)
            if room is None:
                room = self._rooms[page_id] = await self._load(page_id)
                room.manager = self
            room.users += 1
        try:
            yield room
        finally:
            room.users -= 1
            if room.users == 0:
                await room.settle()
                await self.evict_if_idle(room)

    async def _load(self, page_id: uuid.UUID) -> Room:
        async with SessionLocal() as session:
            row = (
                await session.execute(
                    select(Page.kind, Page.state, Page.version).where(Page.id == page_id)
                )
            ).one_or_none()
        if row is None:
            raise PageGone(page_id)
        return Room(page_id, row.kind, row.state, row.version)

    async def evict_if_idle(self, room: Room) -> None:
        async with self._lock:
            if room.users == 0 and not room.dirty and self._rooms.get(room.page_id) is room:
                del self._rooms[room.page_id]

    @property
    def open_pages(self) -> set[uuid.UUID]:
        return set(self._rooms)

    async def flush(self, page_id: uuid.UUID) -> None:
        """Store the pending edits of a page, so that the database holds what editors see."""
        room = self._rooms.get(page_id)
        if room is None:
            return
        # Under the lock: an autosave in progress has cleared ``dirty`` before it is stored.
        async with room.lock:
            while room.dirty:
                try:
                    await room.store()
                except InactiveTenancy:
                    return

    def recheck(self, page_ids: list[uuid.UUID]) -> None:
        """Check the access of the clients of these pages again now, after a change.

        The other processes are told too (:func:`announce_access_changed`).
        """
        for page_id in page_ids:
            room = self._rooms.get(page_id)
            if room is not None:
                room.recheck()
        task = asyncio.get_running_loop().create_task(announce_access_changed())
        _announcing.add(task)
        task.add_done_callback(_announcing.discard)

    def recheck_all(self) -> None:
        for room in list(self._rooms.values()):
            room.recheck()
            room.resume()

    async def write(
        self,
        page_id: uuid.UUID,
        change: Callable[[Doc], bool] | None,
        *,
        base_version: int | None = None,
        editor_id: uuid.UUID | None = None,
        store_context: Callable[
            [], contextlib.AbstractContextManager[Any]
        ] = contextlib.nullcontext,
        authorize: Callable[[], Awaitable[None]] | None = None,
        record: Record | None = None,
        agent_revision: service.AgentRevision | None = None,
        draft_change: DraftChange | None = None,
    ) -> int:
        """Change the document of a page from the server while people may be editing it.

        The one path for server-side writes (the content endpoint, agent tools,
        automation rules). The room of this process is used when the page is open
        here, otherwise one is loaded for the write. Edits waiting in the room are
        stored first as their own change, then what another process stored is
        merged, so ``change`` sees the latest document; it changes it in place and
        returns whether it changed anything. The change is stored as one Yjs
        update that connected editors receive as an ordinary edit (inside
        ``store_context``), and the process that may hold the page open elsewhere
        is told to merge it.

        Returns the version. Raises `VersionConflict` when ``base_version`` is
        given and the content is no longer at it, which includes edits of
        connected editors and of other processes, `DocumentTooLarge` when the
        change would make the document exceed ``SYNA_REALTIME_MAX_DOCUMENT_BYTES``,
        and `PageGone` when the page no longer exists.

        ``authorize`` runs under the room's lock, after every wait and right before the
        change is made: whatever it raises leaves the document as it was. ``record`` runs in
        the transaction that stores the change, once it is stored and before it commits:
        what must be committed with the change or not at all (the audit entry of an
        agent's write). It does not run when ``change`` changed nothing. When that
        transaction fails, the change stays in the room and ``record`` with it: whatever
        stores the room next writes it, once.

        With ``agent_revision``, client edits wait while the write and its checkpoint
        are stored together.

        Use ``draft_change`` in place of ``change`` when the edit needs to create other
        rows in the same transaction, or must not stay in the room when its transaction
        fails. Only the committed document reaches the room.
        """
        async with self.open(page_id) as room, room.lock:
            pause = agent_revision is not None or draft_change is not None
            with room.pause_client_updates() if pause else contextlib.nullcontext():
                # Until nothing is pending: an edit can arrive while the previous ones are stored.
                while room.dirty:
                    await room.store()
                # The row stays locked from the check of the version until the change is
                # stored: a write of another process waits, then finds the new version.
                async with SessionLocal() as session:
                    await room.lock_tenancy(session)
                    user_document = editor_id is not None and room.kind in DOCUMENT_KINDS
                    if user_document:
                        await reading.lock_sources(session, page_id)
                    await room.lock_renamed_row(session, agent_revision)
                    await room.merge_stored(session)
                    if base_version is not None and room.version != base_version:
                        raise VersionConflict(room.version)
                    if authorize is not None:
                        await authorize()
                    if user_document:
                        await reading.require_writable(session, page_id)
                        await locking.require_unlocked(session, page_id)
                    if agent_revision is not None and agent_revision.title is not None:
                        # Keep the first title observed under the page lock across store retries.
                        title = await session.scalar(select(Page.title).where(Page.id == page_id))
                        agent_revision = replace(agent_revision, expected_title=title)
                    if draft_change is not None:
                        draft = document.load(room.doc.get_update())
                        with store_context():
                            await draft_change(session, draft)
                            return await self._store_draft(
                                room,
                                session,
                                draft,
                                editor_id,
                                agent_revision=agent_revision,
                                record=record,
                            )
                    assert change is not None
                    if not room.apply_measured(change):
                        return room.version
                    room.note_editor(editor_id)
                    room.agent_revision = agent_revision
                    room.dirty = True
                    with store_context():
                        version = await room.store(session=session, record=record)
        await announce_stored(page_id)
        return version

    async def _store_draft(
        self,
        room: Room,
        session: AsyncSession,
        draft: Doc,
        editor_id: uuid.UUID | None,
        *,
        agent_revision: service.AgentRevision | None = None,
        record: Record | None = None,
        restored_from_id: uuid.UUID | None = None,
    ) -> int:
        await room.check_draft(session, draft)
        state = draft.get_update()
        limit = get_settings().realtime_max_document_bytes
        if len(state) > limit:
            raise DocumentTooLarge(f"Document too large: the limit is {limit} bytes")
        update = draft.get_update(room.doc.get_state())
        version = await room.persist_draft(
            session,
            draft,
            state,
            editor_id=editor_id,
            agent_revision=agent_revision,
            restored_from_id=restored_from_id,
        )
        if version is None:
            raise PageGone(room.page_id)
        if record is not None:
            await record(session, version)
        await announce_stored(room.page_id, session)
        await session.commit()
        if editor_id is not None:
            room.last_editor_id = editor_id
        room.apply_stored(state, version, len(state), update=update)
        return version

    async def update_text(
        self,
        page_id: uuid.UUID,
        text: str,
        *,
        base_version: int,
        editor_id: uuid.UUID,
        agent_revision: service.AgentRevision | None = None,
    ) -> int:
        """Replace the content of a doc page with plain text; returns the new version.

        Raises `VersionConflict` when the content is no longer at ``base_version``.
        """

        def replace(doc: Doc) -> bool:
            document.replace_content(doc, document.from_text(text))
            return True

        return await self.write(
            page_id,
            replace,
            base_version=base_version,
            editor_id=editor_id,
            agent_revision=agent_revision,
        )

    async def restore(
        self,
        found: service.PageAccess,
        revision_id: uuid.UUID | None,
        change: Callable[[Doc, PageRevision], None],
        *,
        base_version: int | None = None,
        prepare: Callable[[AsyncSession, service.PageAccess], Awaitable[None]] | None = None,
        record: Record | None = None,
        store_context: Callable[
            [], contextlib.AbstractContextManager[Any]
        ] = contextlib.nullcontext,
    ) -> int:
        """Authorize and commit a restore before applying it to the live room.

        The recovery command passes no id to use the latest revision under the page lock.
        ``prepare`` runs under the locks, once the version is the one expected: what else goes
        back with the content, its title for one. ``record`` and ``store_context`` are as in
        :meth:`write`.
        """
        page_id = found.page.id
        async with self.open(page_id) as room, SessionLocal() as session:
            found = await service.lock_for_content(session, found)
            async with room.lock:
                with room.pause_client_updates():
                    while room.dirty:
                        await room.store()
                    await room.lock_tenancy(session)
                    await reading.lock_sources(session, page_id)
                    if prepare is not None and room.kind is PageKind.ROW:
                        # The values of a row are locked before its page.
                        await service.lock_row_version(session, page_id)
                    await room.merge_stored(session)
                    await reading.require_writable(session, page_id)
                    await locking.require_unlocked(session, page_id)
                    found = await service.get_page(
                        session, found.principal, page_id, Role.EDITOR, in_trash=False
                    )
                    if revision_id is None:
                        source = await service.latest_revision(session, found.principal, page_id)
                    else:
                        source, _, _ = await service.get_revision(
                            session, found.principal, page_id, revision_id
                        )
                    service.require_restorable_level(found, source)
                    if base_version is not None and room.version != base_version:
                        raise VersionConflict(room.version)
                    with store_context():
                        if prepare is not None:
                            await prepare(session, found)
                        draft = document.load(room.doc.get_update())
                        change(draft, source)
                        if room.kind in DOCUMENT_KINDS:
                            await dependencies.take_up(
                                session, page_id, document.block_texts(draft)
                            )
                        return await self._store_draft(
                            room,
                            session,
                            draft,
                            found.access.user_id if revision_id is not None else None,
                            restored_from_id=source.id,
                            agent_revision=service.AgentRevision.for_token(found.principal),
                            record=record,
                        )

    async def pull(self, page_id: uuid.UUID) -> None:
        """Bring the open room of a page up to what another process stored, if any."""
        room = self._rooms.get(page_id)
        if room is None:
            return
        async with room.lock, SessionLocal() as session:
            with contextlib.suppress(DocumentTooLarge):
                await room.merge_stored(session)

    def listen(self) -> None:
        """Pull what other processes announce (see :func:`announce_stored`) and check the
        clients again when they announce a change of access; idempotent.

        Every manager listens for itself and pulls the rooms it holds.
        """
        if self._listener is None or self._listener.done():
            self._listener = asyncio.create_task(self._listen())

    async def _listen(self) -> None:
        url = make_url(get_settings().database_url).set(drivername="postgresql")
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    url.render_as_string(hide_password=False), autocommit=True
                ) as connection:
                    await connection.execute(f"LISTEN {STORED_CHANNEL}")
                    async for notice in connection.notifies():
                        if notice.payload == ACCESS_CHANGED:
                            self.recheck_all()
                            continue
                        with contextlib.suppress(ValueError):
                            await self.pull(uuid.UUID(notice.payload))
            except (psycopg.Error, SQLAlchemyError, OSError):
                log.warning("Lost the channel of stored pages; listening again", exc_info=True)
                await asyncio.sleep(5)

    async def shutdown(self) -> None:
        """Disconnect every client and store every document."""
        if self._listener is not None:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener
            self._listener = None
        for room in list(self._rooms.values()):
            room.disconnect(status.WS_1012_SERVICE_RESTART)
            await room.settle()
            await self.evict_if_idle(room)


rooms = RoomManager()

# Another process (the worker, another API process) that stored the document of a page or
# of a whiteboard announces it here, so that the process holding the open room merges it
# at once.
STORED_CHANNEL = "syna_page_stored"


# Announced on the same channel when somebody may have lost access to rooms of other
# processes: every room checks its clients again.
ACCESS_CHANGED = "access"
_announcing: set[asyncio.Task[None]] = set()


async def announce_stored(page_id: uuid.UUID, session: AsyncSession | None = None) -> None:
    """Tell open rooms that the stored document changed, once the transaction commits."""
    notify = select(func.pg_notify(STORED_CHANNEL, str(page_id)))
    if session is not None:
        await session.execute(notify)
        return
    async with SessionLocal() as session:
        await session.execute(notify)
        await session.commit()


async def announce_access_changed(session: AsyncSession | None = None) -> None:
    """Tell every process to check the clients of its rooms again.

    With ``session``, the announcement leaves when its transaction commits.
    """
    notify = select(func.pg_notify(STORED_CHANNEL, ACCESS_CHANGED))
    if session is not None:
        await session.execute(notify)
        return
    try:
        async with SessionLocal() as own:
            await own.execute(notify)
            await own.commit()
    except (SQLAlchemyError, OSError):
        # The other processes check again within ACCESS_RECHECK_SECONDS anyway.
        log.warning("Could not announce a change of access", exc_info=True)


# Events after which somebody may have lost access to a room, or the right to write in it.
# The pages and whiteboards services check the room of the content they change themselves.
ACCESS_EVENTS = frozenset(
    {
        "page.change_privacy",
        "page.lock",
        "page.unlock",
        "member.change_access",
        "member.change_clearance",
        "member.change_role",
        "member.change_projects",
        "member.change_status",
        "member.remove",
        "project_member.add",
        "project_member.change_role",
        "project_member.remove",
        "project.change_visibility",
        "project.trash",
        "project.restore",
        "project.purge",
        "workspace.trash",
        "workspace.restore",
        "workspace.purge",
        "user.deactivate",
        "user.reset_password",
        "user.change_password",
        "user.remove_passkeys",
        "auth.sign_out",
        "session.end",
        "session.end_others",
        # Two-step verification: a workspace starts requiring it, or a person loses it.
        "workspace.change_settings",
        "two_step.disable",
        "user.reset_two_step",
    }
)
_RECHECK_PENDING = "realtime_recheck_pending"


def recheck_all_rooms() -> None:
    """Check the access of every connected client again, in every room of this process."""
    for manager in _managers:
        manager.recheck_all()


async def _on_access_change(session: AsyncSession, event: Event) -> None:
    """Check the clients again as soon as the change that revokes access is committed,
    in this process and in the others.

    The handler runs inside the transaction of the change, which the access
    check made from another session cannot see yet: it waits for the commit of
    the outer transaction (a savepoint of another subscriber is not one), and so
    does the announcement to the other processes.
    """
    after_outer_commit(session, _RECHECK_PENDING, lambda: recheck_all_rooms())
    await announce_access_changed(session)


events.subscribe(_on_access_change, actions=ACCESS_EVENTS)


# --- The WebSocket endpoint -------------------------------------------------


def _origin_allowed(websocket: WebSocket) -> bool:
    """Browsers send the session cookie to any site that opens a WebSocket: check who asks."""
    origin = websocket.headers.get("origin")
    return origin is None or origin_allowed(origin, websocket.headers.get("host"))


type Authorize = Callable[[str | None, uuid.UUID], Awaitable[tuple[uuid.UUID, bool]]]


async def _authorize(token: str | None, page_id: uuid.UUID) -> tuple[uuid.UUID, bool]:
    """The user behind the session cookie and whether they may edit the page."""
    async with SessionLocal() as session:
        principal = await principal_from_session_token(session, token) if token else None
        if principal is None:
            raise _Denied(CLOSE_UNAUTHENTICATED)
        found = await service.find_page(session, principal, page_id)
        if found is None or found.page.trashed_at is not None or found.page.kind is PageKind.HTML:
            raise _Denied(CLOSE_FORBIDDEN)
        if await session.scalar(derived.hidden_rules(page_id).limit(1)):
            raise _Denied(CLOSE_SNAPSHOT_ONLY)
        writable = found.access.role.at_least(Role.EDITOR)
        return principal.user_id, writable and not await locking.is_locked(session, page_id)


@contextlib.asynccontextmanager
async def _frame_access(room: Room, connection: Connection, token: str | None):
    # The page lock orders a live edit with a privacy change on another worker.
    # Re-read the audience after acquiring it, including same-audience member edits.
    from syna.whiteboards import service as boards
    from syna.whiteboards.models import Whiteboard

    # Under the room lock first: a store of this room locks the row after it, and commits
    # its new version before updating the room in memory.
    async with room.lock, SessionLocal() as session:
        principal = await principal_from_session_token(session, token) if token else None
        if principal is None or principal.user_id != connection.user_id:
            raise _Denied(CLOSE_UNAUTHENTICATED)
        model = Whiteboard if room.is_board else Page
        await session.execute(
            select(model.id).where(model.id == room.page_id).with_for_update(read=True)
        )
        stmt = (
            boards.visible_whiteboards(principal)
            if model is Whiteboard
            else service.visible_pages(principal)
        )
        row = (
            await session.execute(stmt.where(model.id == room.page_id, model.trashed_at.is_(None)))
        ).one_or_none()
        if row is None:
            raise _Denied(CLOSE_FORBIDDEN)
        if row[0].version != room.version:
            raise _Denied(status.WS_1012_SERVICE_RESTART)
        connection.can_write = (
            row.role.at_least(Role.EDITOR)
            and connection.projection is None
            and (room.is_board or not await locking.is_locked(session, room.page_id))
        )
        yield session, principal, row[0].workspace_id


async def _receive(connection: Connection, room: Room, token: str | None) -> None:
    while True:
        message = await connection.websocket.receive()
        if message["type"] == "websocket.disconnect":
            return
        data = message.get("bytes")
        if not data:
            continue
        # Checked before anything is decoded, whatever the kind of message.
        limit = get_settings().realtime_max_update_bytes
        envelope = _MAX_WRITING_PROPOSAL if data[0] in (_WRITING_UPDATE, _INSERT_ANSWER) else 0
        if len(data) > limit + _FRAME_OVERHEAD + envelope:
            connection.close(CLOSE_TOO_LARGE, f"Update too large: the limit is {limit} bytes")
            return
        if not connection.allow_message():
            connection.close(CLOSE_RATE_LIMITED, "Too many messages")
            return
        while not (connection.checked.is_set() and room.client_updates_allowed.is_set()):
            await connection.checked.wait()
            await room.client_updates_allowed.wait()
        try:
            if data[0] in (_WRITING_UPDATE, _INSERT_ANSWER) and room.kind in DOCUMENT_KINDS:
                result = 0
                committed = b""
                if (
                    connection.can_write
                    and len(data) > 2
                    and data[1] == YSyncMessageType.SYNC_UPDATE
                ):
                    try:
                        decoder = Decoder(data[2:])
                        proposal = decoder.read_var_string()
                        update = decoder.read_message()
                        if proposal and len(proposal) <= _MAX_WRITING_PROPOSAL and update:
                            committed = await room.apply_writing(
                                connection, proposal, update, answer=data[0] == _INSERT_ANSWER
                            )
                            result = 1
                    except ApiError as error:
                        result = {
                            "page.writing_audience": 2,
                            "page.writing_public": 3,
                        }.get(error.code, 0)
                    except SQLAlchemyError as error:
                        if getattr(getattr(error, "orig", None), "sqlstate", None) != "40001":
                            raise
                    except (HTTPException, UnicodeDecodeError, IndexError, RuntimeError):
                        pass
                reply = _INSERT_RESULT if data[0] == _INSERT_ANSWER else _WRITING_RESULT
                connection.send(bytes((reply, result)) + committed)
            else:
                # Under the room lock: in turn with writing edits, which store under it.
                async with _frame_access(room, connection, token):
                    await room.receive(connection, data)
        except _Denied as denied:
            connection.close(denied.code)
            return
        except UpdateRejected as rejected:
            connection.close(rejected.code, rejected.reason)
            return
        except (SQLAlchemyError, OSError):
            log.exception("Could not store page %s; trying again", room.page_id)
        except Exception:
            log.warning("Malformed message on page %s", room.page_id, exc_info=True)
            connection.close(status.WS_1007_INVALID_FRAME_PAYLOAD_DATA)
            return


async def _delivery(
    room: Room,
    connection: Connection,
    sequence: int,
    message: bytes,
    session,
    principal,
    workspace_id,
):
    """Send a filtered document when a sync frame could carry unreadable references."""
    from syna.pages.references import visible_snapshot
    from syna.whiteboards import cards
    from syna.whiteboards import document as board_document

    if message[0] != YMessageType.SYNC:
        return message
    while True:
        current = room.sequence
        if room.is_board:
            original = board_document.scene(room.doc)
            visible = await cards.visible_scene(session, principal, workspace_id, original)
            # Deleted Excalidraw elements are retained inside the binary document.
            deleted_cards = any(
                e.get("isDeleted") and board_document.card_of({**e, "isDeleted": False})
                for e in board_document._elements(room.doc)
            )
        else:
            original = document.to_json(room.doc)
            visible = await visible_snapshot(session, principal, workspace_id, original)
            deleted_cards = False
        if current == room.sequence:
            break

    if connection.projection is None and visible == original and not deleted_cards:
        if sequence == current or message[1] == YSyncMessageType.SYNC_STEP1:
            connection.sent_content |= message[1] != YSyncMessageType.SYNC_STEP1
            return message
        # The queued delta may describe a reference removed since. Send current state.
        connection.sent_content = True
        return message[:2] + write_message(room.doc.get_update())

    if connection.sent_content:
        # A new document identity is required when switching a synced client to a
        # filtered view. The reconnect starts directly with the filtered document.
        connection.close(status.WS_1012_SERVICE_RESTART)
        return None
    if connection.projection is None:
        connection.projection = Doc()
        connection.can_write = False
    projection = connection.projection
    before = projection.get_state()
    if visible != connection.projected_content:
        if room.is_board:
            board_document.replace_scene(projection, visible["elements"], visible["files"])
        else:
            document.replace_content(projection, visible)
        connection.projected_content = visible
    if message[1] == YSyncMessageType.SYNC_STEP1:
        return create_sync_message(projection)
    state = None if message[1] == YSyncMessageType.SYNC_STEP2 else before
    return message[:2] + write_message(projection.get_update(state))


SEND_TIMEOUT_SECONDS = 3.0


async def _send(connection: Connection, room: Room, token: str | None) -> None:
    while True:
        sequence, message = await connection.outbox.get()
        await connection.checked.wait()
        try:
            async with _frame_access(room, connection, token) as access:
                packet = await _delivery(room, connection, sequence, message, *access)
                if packet is None:
                    return
                async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                    if (
                        connection.report_document_identity
                        and not connection.reported_document_identity
                        and message[0] == YMessageType.SYNC
                    ):
                        identity = (
                            uuid.uuid4().hex if connection.projection is not None else "shared"
                        )
                        await connection.websocket.send_bytes(
                            _DOCUMENT_IDENTITY + identity.encode()
                        )
                        connection.reported_document_identity = True
                    if (
                        connection.report_capability
                        and message[0] == YMessageType.SYNC
                        and connection.reported_write != connection.can_write
                    ):
                        writable = connection.can_write
                        await connection.websocket.send_bytes(_WRITABLE if writable else _READ_ONLY)
                        connection.reported_write = writable
                    await connection.websocket.send_bytes(packet)
        except TimeoutError:
            connection.close(status.WS_1013_TRY_AGAIN_LATER)
            return
        except _Denied as denied:
            connection.close(denied.code)
            return


async def _watch(
    connection: Connection, token: str | None, page_id: uuid.UUID, authorize: Authorize
) -> None:
    """Return when the connection must be closed: asked to, or the access is gone."""
    while connection.close_code is None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(connection.wake.wait(), ACCESS_RECHECK_SECONDS)
        connection.wake.clear()
        if connection.close_code is not None:
            return
        generation = connection.generation
        try:
            _, writable = await authorize(token, page_id)
            connection.can_write = writable and connection.projection is None
            if (
                connection.report_capability
                and connection.reported_write is not None
                and connection.reported_write != connection.can_write
                and connection.room
            ):
                connection.send(create_sync_message(connection.room.doc))
            # Not confirmed when another check was asked for in the meantime.
            if generation == connection.generation:
                connection.checked.set()
        except _Denied as denied:
            connection.close_code = denied.code
        except (SQLAlchemyError, OSError):
            # Access cannot be confirmed: the client reconnects and is checked again.
            log.exception("Could not check access to page %s", page_id)
            connection.close_code = status.WS_1011_INTERNAL_ERROR


async def serve(
    websocket: WebSocket,
    page_id: uuid.UUID,
    *,
    manager: RoomManager | None = None,
    authorize: Authorize | None = None,
) -> None:
    """Run the collaboration session of one client on one page.

    Another kind of content passes its own room ``manager`` and ``authorize``
    (session token and content id to the user and whether they may edit; it
    raises :class:`Denied` with the close code).
    """
    manager = manager or rooms
    authorize = authorize or _authorize
    manager.listen()
    if not _origin_allowed(websocket):
        await websocket.close(status.WS_1008_POLICY_VIOLATION)
        return
    # Accepted before the checks: a close code only reaches the client after the handshake.
    await websocket.accept()
    token = websocket.cookies.get(SESSION_COOKIE)
    try:
        user_id, can_write = await authorize(token, page_id)
    except _Denied as denied:
        await websocket.close(denied.code)
        return
    # Unchecked until the watcher checks access again after the join: a change committed
    # before the connection is in its room is not caught by the room's recheck.
    connection = Connection(websocket, user_id, can_write)
    connection.wants_ack = websocket.query_params.get("ack") == "1"
    connection.report_capability = websocket.query_params.get("capability") == "1"
    connection.report_document_identity = websocket.query_params.get("identity") == "1"
    connection.identity = await manager.identify(user_id)
    try:
        async with manager.open(page_id) as room:
            room.join(connection)
            tasks = [
                asyncio.create_task(_receive(connection, room, token)),
                asyncio.create_task(_send(connection, room, token)),
                asyncio.create_task(_watch(connection, token, page_id, authorize)),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                room.leave(connection)
    except PageGone:
        connection.close_code = CLOSE_FORBIDDEN
    connected = WebSocketState.CONNECTED
    if websocket.application_state is connected and websocket.client_state is connected:
        with contextlib.suppress(RuntimeError, OSError):
            await websocket.close(
                connection.close_code or status.WS_1000_NORMAL_CLOSURE, connection.close_reason
            )
