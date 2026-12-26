"""The realtime stream: recipients, ordering, resume, revocation, presence and fan-out."""

import asyncio
import base64
import contextlib
import importlib
import json
import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi import FastAPI, WebSocket
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from syna import limits, realtime
from syna.auth.models import UserSession
from syna.auth.principal import SESSION_COOKIE, Principal
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.realtime import presence, tasks
from syna.realtime.hub import (
    CLOSE_SLOW_CONSUMER,
    CLOSE_TOO_MANY,
    CLOSE_TRY_AGAIN,
    CLOSE_UNAUTHENTICATED,
    QUEUE_SIZE,
    Connection,
    _frames_of_connection,
    _frames_of_person,
    seq_of,
)
from syna.realtime.hub import serve as serve_stream
from syna.realtime.models import RealtimeConnection, RealtimeEvent
from syna.realtime.recipients import Recipients

from .conftest import Actor, Streams, World, serve_app


@realtime.client_message("test.echo")
async def echo(session: AsyncSession, principal: Principal, message: dict) -> None:
    if message["text"] == "forbidden":
        raise ApiError(403, "test.forbidden", "Not for you", params={"reason": "text"})
    await realtime.publish_ephemeral(
        session, "test.echoed", {"text": message["text"]}, realtime.to_users([principal.user_id])
    )


def error(request: str | None, code: str, detail: str, **params: object) -> dict:
    """The data of an ``error`` frame."""
    return {"request": request, "detail": detail, "code": code, "params": params}


async def publish(db: AsyncSession, type: str, recipients: Recipients, **data: object) -> int:
    seq = await realtime.publish(db, type, data, recipients)
    await db.commit()
    return seq


def everyone(world: World) -> Recipients:
    people = (world.owner, world.admin, world.editor, world.viewer, world.outsider)
    return realtime.to_users([actor.id for actor in people])


async def types_until_end(stream) -> list[str]:
    """The test events a stream received before the closing ``test.end`` event."""
    frames = await stream.until("test.end")
    return [frame["type"] for frame in frames[:-1] if frame["type"].startswith("test.")]


# --- Connecting -------------------------------------------------------------


async def test_the_stream_needs_a_session_and_a_trusted_origin(
    streams: Streams, world: World
) -> None:
    cookie = {"Cookie": f"{SESSION_COOKIE}={world.editor.client.cookies.get(SESSION_COOKIE)}"}

    for headers in ({}, {"Cookie": f"{SESSION_COOKIE}=not-a-session"}):
        async with connect(streams.url, additional_headers=headers) as socket:
            with pytest.raises(ConnectionClosed) as closed:
                await socket.recv()
        assert closed.value.rcvd.code == CLOSE_UNAUTHENTICATED
    with pytest.raises(InvalidStatus) as refused:
        await connect(streams.url, additional_headers=cookie, origin="https://evil.example")
    assert refused.value.response.status_code == 403

    trusted = await streams.connect(world.editor, origin="http://localhost:5180")

    assert trusted.hello["type"] == "hello"
    assert trusted.hello["data"] == {
        "user_id": str(world.editor.id),
        "resumed": False,
        "heartbeat_interval": presence.HEARTBEAT_INTERVAL,
    }


async def test_clients_can_ping_and_send_registered_messages(
    streams: Streams, world: World
) -> None:
    stream = await streams.connect(world.editor)

    await stream.send(type="ping")
    await stream.send(type="test.echo", text="hello")
    await stream.send(type="test.echo", text="forbidden")
    await stream.send(type="test.echo")
    await stream.send(type="unknown")
    await stream.socket.send("not json")

    # The echo travels through the database: the refusals may arrive before it.
    frames: list[dict] = []
    while len(frames) < 6:
        frame = await stream.next()
        if frame["type"] != "presence.changed":
            frames.append(frame)
    assert [frame["type"] for frame in frames].count("pong") == 1
    [echoed] = [frame for frame in frames if frame["type"] == "test.echoed"]
    assert (echoed["data"], echoed["seq"]) == ({"text": "hello"}, None)
    assert [frame["data"] for frame in frames if frame["type"] == "error"] == [
        error("test.echo", "test.forbidden", "Not for you", reason="text"),
        error("test.echo", "realtime.invalid_message", "Invalid message"),
        error(None, "realtime.unknown_message", "Unknown message type"),
        error(None, "realtime.unknown_message", "Unknown message type"),
    ]


# --- Recipients and ordering ------------------------------------------------


async def test_events_reach_only_their_recipients(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    people = {
        name: await streams.connect(getattr(world, name))
        for name in ("owner", "admin", "editor", "viewer", "outsider")
    }
    acme, general, secret = (
        uuid.UUID(value) for value in (world.acme, world.general, world.secret)
    )

    await publish(db, "test.editor", realtime.to_users([world.editor.id]))
    await publish(db, "test.acme", realtime.to_workspace(acme))
    await publish(db, "test.restricted", realtime.to_project(acme, general, 20))
    await publish(db, "test.internal", realtime.to_project(acme, general, 10))
    await publish(db, "test.secret_project", realtime.to_project(acme, secret, 0))
    # Named people receive a workspace event only while they are members of it.
    await publish(
        db,
        "test.acme_people",
        realtime.to_users([world.viewer.id, world.outsider.id], workspace_id=acme),
    )
    await publish(db, "test.unknown_kind", realtime.to_recipients("nothing", acme))
    await publish(db, "test.end", everyone(world))

    received = {name: await types_until_end(stream) for name, stream in people.items()}
    assert received == {
        "owner": ["test.acme", "test.restricted", "test.internal", "test.secret_project"],
        "admin": ["test.acme", "test.restricted", "test.internal", "test.secret_project"],
        "editor": ["test.editor", "test.acme", "test.internal"],
        "viewer": ["test.acme", "test.acme_people"],
        "outsider": [],
    }


async def test_an_event_is_sent_when_its_transaction_commits(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    stream = await streams.connect(world.editor)
    me = realtime.to_users([world.editor.id])

    await realtime.publish(db, "test.rolled_back", {}, me)
    await realtime.publish_ephemeral(db, "test.rolled_back", {}, me)
    await db.rollback()
    seq = await publish(db, "test.committed", me, text="hello")

    frame = await stream.expect("test.committed")
    assert (seq_of(frame["seq"]), frame["data"], frame["workspace_id"]) == (
        seq,
        {"text": "hello"},
        None,
    )
    assert frame["at"]


def failing_dispatch(
    monkeypatch: pytest.MonkeyPatch, times: int, *, bounded: bool = True
) -> tuple[list[int | None], asyncio.Event]:
    """The first ``times`` deliveries of stored events (of a notification, or with
    ``bounded`` false of a catch-up) fail as on a database that went away; the event is
    set once they all have."""
    dispatch = realtime.hub._dispatch_stored
    failures: list[int | None] = []
    failed = asyncio.Event()

    async def failing(until: int | None = None) -> None:
        if (until is not None) == bounded and len(failures) < times:
            failures.append(until)
            if len(failures) == times:
                failed.set()
            raise OperationalError("SELECT", {}, Exception("the server closed the connection"))
        await dispatch(until)

    monkeypatch.setattr(realtime.hub, "_dispatch_stored", failing)
    return failures, failed


_LISTENERS = "FROM pg_stat_activity WHERE datname = current_database() AND query LIKE 'LISTEN %'"


async def listeners(db: AsyncSession) -> set[int]:
    """The database sessions the hubs listen on."""
    pids = set(await db.scalars(text(f"SELECT pid {_LISTENERS}")))
    await db.rollback()
    return pids


async def cut_off(db: AsyncSession) -> None:
    """End the sessions the hubs listen on, as a lost connection does."""
    await db.execute(text(f"SELECT pg_terminate_backend(pid, 5000) {_LISTENERS}"))
    await db.commit()


async def test_an_event_whose_delivery_failed_once_is_sent_without_waiting_for_another(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = await streams.connect(world.editor)
    listening = await listeners(db)
    failures, _ = failing_dispatch(monkeypatch, 1)
    seq = await publish(db, "test.after_a_failure", realtime.to_users([world.editor.id]))

    frame = await stream.expect("test.after_a_failure")
    assert (failures, seq_of(frame["seq"])) == ([seq], seq)
    # Tried again where it was: the listener kept its connection.
    assert await listeners(db) == listening


async def test_notifications_sent_while_a_delivery_fails_follow_it_in_order(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = await streams.connect(world.editor)
    me = realtime.to_users([world.editor.id])
    _, failed = failing_dispatch(monkeypatch, 1)
    await publish(db, "test.stored", me)
    await asyncio.wait_for(failed.wait(), 5)

    await realtime.publish_ephemeral(db, "test.typing", {}, me)
    await db.commit()
    await publish(db, "test.end", me)

    assert await types_until_end(stream) == ["test.stored", "test.typing"]


async def test_events_whose_delivery_keeps_failing_wait_for_the_next_notification(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = await streams.connect(world.editor)
    me = realtime.to_users([world.editor.id])
    failures, failed = failing_dispatch(monkeypatch, 3)
    seq = await publish(db, "test.first", me)
    await asyncio.wait_for(failed.wait(), 5)

    await publish(db, "test.end", me)

    assert await types_until_end(stream) == ["test.first"]
    assert failures == [seq, seq, seq]


async def test_a_listener_whose_catch_up_fails_keeps_listening(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = await streams.connect(world.editor)
    failures, _ = failing_dispatch(monkeypatch, 1, bounded=False)

    await cut_off(db)
    await publish(db, "test.after_the_gap", realtime.to_users([world.editor.id]))

    await stream.expect("test.after_the_gap")
    assert failures == [None]


@contextlib.contextmanager
def slow_stream(world: World) -> Iterator[Connection]:
    """A stream of the editor that nobody writes yet, with a frame of Acme waiting."""
    waiting = Connection(Principal(user_id=world.editor.id), "hash")
    waiting.send('{"type":"test.acme"}', None, realtime.to_workspace(uuid.UUID(world.acme)))
    realtime.hub._connections[world.editor.id] = {waiting}
    try:
        yield waiting
    finally:
        realtime.hub._connections.pop(world.editor.id)


async def suspend_editor(db: AsyncSession, world: World) -> None:
    """Remove the editor's access to Acme without telling the streams."""
    from syna.workspaces.models import MembershipStatus, WorkspaceMember

    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == uuid.UUID(world.acme),
            WorkspaceMember.user_id == world.editor.id,
        )
        .values(status=MembershipStatus.SUSPENDED)
    )
    await db.commit()


async def written(connection: Connection) -> list[str]:
    """What the stream's writer sends of the frames waiting now."""
    from syna.realtime.hub import _write

    class Socket:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_text(self, text: str) -> None:
            self.sent.append(text)

        async def close(self, code: int, reason: str) -> None:
            pass

    socket = Socket()
    connection.queue.put_nowait(None)
    await _write(socket, connection)
    return socket.sent


async def test_frames_waiting_when_the_listener_comes_back_are_checked_again(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    """A revocation while the listener was away is not heard: what waits for a stream is
    checked again as after one."""
    owner = await streams.connect(world.owner)
    with slow_stream(world) as waiting:
        await cut_off(db)
        await suspend_editor(db, world)
        await publish(db, "test.back", realtime.to_users([world.owner.id]))
        await owner.expect("test.back")

    assert '{"type":"test.acme"}' not in await written(waiting)


async def test_frames_waiting_while_a_delivery_is_tried_again_are_checked_again(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A revocation committed during the pause is heard only after the retry: what waits
    for a stream meanwhile is checked again when it is written."""
    await streams.connect(world.owner)
    _, failed = failing_dispatch(monkeypatch, 1)
    with slow_stream(world) as waiting:
        await publish(db, "test.stored", realtime.to_users([world.owner.id]))
        await asyncio.wait_for(failed.wait(), 5)
        await suspend_editor(db, world)

        assert '{"type":"test.acme"}' not in await written(waiting)


async def test_each_frame_waiting_since_a_revocation_is_checked_when_it_is_written(
    world: World, db: AsyncSession
) -> None:
    """A revocation committed while a frame is written may be heard only later: the next
    frame for the same audience does not take the answer given for the first one."""
    from syna.realtime.hub import _write

    acme = realtime.to_workspace(uuid.UUID(world.acme))
    connection = Connection(Principal(user_id=world.editor.id), "hash")
    connection.send('{"type":"test.first"}', None, acme)
    connection.send('{"type":"test.second"}', None, acme)
    connection.revoke()
    connection.queue.put_nowait(None)

    class Socket:
        def __init__(self) -> None:
            self.types: list[str] = []

        async def send_text(self, text: str) -> None:
            self.types.append(json.loads(text)["type"])
            await suspend_editor(db, world)

        async def close(self, code: int, reason: str) -> None:
            pass

    socket = Socket()
    await _write(socket, connection)
    assert socket.types == ["test.first"]


async def test_a_stream_whose_waiting_frame_cannot_be_checked_resumes_from_its_cursor(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The frame is not sent unchecked: the stream ends with the code after which the
    client reconnects at once and is replayed what it missed."""
    from syna.realtime.hub import CLOSE_SLOW_CONSUMER, _write

    hub_module = importlib.import_module("syna.realtime.hub")

    async def unreachable(*args: object) -> set:
        raise OperationalError("SELECT", {}, Exception("the server closed the connection"))

    monkeypatch.setattr(hub_module, "resolve", unreachable)
    connection = Connection(Principal(user_id=world.editor.id), "hash")
    connection.send('{"type":"test.acme"}', None, realtime.to_workspace(uuid.UUID(world.acme)))
    connection.revoke()
    connection.send('{"type":"test.after"}')

    class Socket:
        def __init__(self) -> None:
            self.sent: list[object] = []

        async def send_text(self, text: str) -> None:
            self.sent.append(json.loads(text)["type"])

        async def close(self, code: int, reason: str) -> None:
            self.sent.append(code)

    socket = Socket()
    with caplog.at_level("ERROR", logger="syna.realtime"):
        await asyncio.wait_for(_write(socket, connection), 5)
    assert socket.sent == [CLOSE_SLOW_CONSUMER]
    assert len(caplog.records) == 1


async def test_concurrent_publishers_are_delivered_in_sequence_order(
    streams: Streams, world: World
) -> None:
    stream = await streams.connect(world.editor)
    me = realtime.to_users([world.editor.id])

    async def publisher(name: int) -> list[int]:
        published = []
        for _ in range(10):
            async with SessionLocal() as session:
                published.append(await realtime.publish(session, "test.event", {"by": name}, me))
                await session.commit()
        return published

    published = await asyncio.gather(*(publisher(name) for name in range(5)))

    received = [seq_of((await stream.expect("test.event"))["seq"]) for _ in range(50)]
    assert received == sorted(seq for seqs in published for seq in seqs)


# --- Resume -----------------------------------------------------------------


async def test_a_client_resumes_from_its_cursor_without_losing_events(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    me = realtime.to_users([world.editor.id])
    first = await streams.connect(world.editor)
    await publish(db, "test.one", me)
    cursor = seq_of((await first.expect("test.one"))["seq"])
    await first.close()

    await publish(db, "test.two", me)
    await publish(db, "test.for_the_admin", realtime.to_users([world.admin.id]))
    await publish(db, "test.three", realtime.to_workspace(uuid.UUID(world.acme)))
    resumed = await streams.connect(world.editor, cursor=cursor)
    await publish(db, "test.live", me)
    newest = await publish(db, "test.end", me)

    assert (seq_of(resumed.hello["seq"]), resumed.hello["data"]["resumed"]) == (cursor, True)
    frames = await resumed.until("test.end")
    assert [frame["type"] for frame in frames if frame["type"].startswith("test.")] == [
        "test.two",
        "test.three",
        "test.live",
        "test.end",
    ]
    seqs = [seq_of(frame["seq"]) for frame in frames if frame["seq"] is not None]
    assert seqs == sorted(seqs)

    # A cursor from elsewhere, or one whose following events are gone, cannot resume:
    # hello then carries the newest sequence and the client loads its state again.
    ahead = await streams.connect(world.editor, cursor=newest + 1000)
    await db.execute(delete(RealtimeEvent).where(RealtimeEvent.seq <= cursor + 1))
    await db.commit()
    pruned = await streams.connect(world.editor, cursor=cursor)
    adjacent = await streams.connect(world.editor, cursor=cursor + 1)
    assert (seq_of(ahead.hello["seq"]), ahead.hello["data"]["resumed"]) == (newest, False)
    assert (seq_of(pruned.hello["seq"]), pruned.hello["data"]["resumed"]) == (newest, False)
    assert adjacent.hello["data"]["resumed"] is True


async def test_the_cursor_tells_nothing_about_the_events_of_others(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(presence, "HEARTBEAT_INTERVAL", 0.05)
    me = realtime.to_users([world.editor.id])
    stream = await streams.connect(world.editor)
    mine = await publish(db, "test.mine", me)
    received = (await stream.expect("test.mine"))["seq"]
    for _ in range(3):
        await publish(db, "test.for_someone_else", realtime.to_users([world.admin.id]))

    # An opaque value, different in every frame, whatever happened elsewhere.
    heartbeats = []
    while len(heartbeats) < 3:
        frame = json.loads(await asyncio.wait_for(stream.socket.recv(), 5))
        if frame["type"] == "heartbeat":
            heartbeats.append(frame["seq"])
    cursors = [stream.hello["seq"], received, *heartbeats]
    assert all(isinstance(cursor, str) and not cursor.isdigit() for cursor in cursors)
    assert len(set(cursors)) == len(cursors)
    # Encrypted (the position padded to a fixed width): the same length before and after
    # the events of others, and no plain form of the position once decoded.
    assert len({len(cursor) for cursor in cursors}) == 1
    assert seq_of(received) == mine
    plain = f"stream:{mine:020d}"
    assert b"stream:" not in base64.urlsafe_b64decode(received)
    # Neither a number, nor a position encoded without the key, nor a cursor changed is
    # accepted; a cursor resumes.
    changed = received[:20] + ("B" if received[20] != "B" else "C") + received[21:]
    for forged in (str(mine), base64.urlsafe_b64encode(plain.encode()).decode(), changed):
        attempt = await streams.connect(world.editor, cursor=forged)
        assert attempt.hello["data"]["resumed"] is False
    resumed = await streams.connect(world.editor, cursor=received)
    await publish(db, "test.end", me)
    assert resumed.hello["data"]["resumed"] is True
    assert await types_until_end(resumed) == []


async def test_replay_applies_the_access_the_person_has_now(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    acme = realtime.to_workspace(uuid.UUID(world.acme))
    first = await streams.connect(world.viewer)
    cursor = await publish(db, "test.before", acme)
    await first.expect("test.before")
    await first.close()

    await publish(db, "test.missed", acme)
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )
    resumed = await streams.connect(world.viewer, cursor=cursor)
    await publish(db, "test.end", realtime.to_users([world.viewer.id]))

    assert resumed.hello["data"]["resumed"] is True
    assert await types_until_end(resumed) == []


async def test_pruning_keeps_what_a_client_can_still_resume_from(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    me = realtime.to_users([world.editor.id])
    old = [await publish(db, "test.old", me) for _ in range(3)]
    recent = await publish(db, "test.recent", me)
    await db.execute(
        update(RealtimeEvent)
        .where(RealtimeEvent.seq.in_(old))
        .values(created_at=func.now() - realtime.EVENT_RETENTION - timedelta(minutes=1))
    )
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.editor.id))
    db.add(
        RealtimeConnection(
            hub_id=uuid.uuid4(),
            user_id=world.admin.id,
            last_seen_at=func.now() - presence.PRESENCE_TTL - timedelta(seconds=1),
        )
    )
    await db.commit()

    await tasks.prune.func()

    assert list(await db.scalars(select(RealtimeEvent.seq))) == [recent]
    assert list(await db.scalars(select(RealtimeConnection.user_id))) == [world.editor.id]
    assert (await streams.connect(world.editor, cursor=old[-1])).hello["data"]["resumed"] is True
    assert (await streams.connect(world.editor, cursor=old[0])).hello["data"]["resumed"] is False

    # Even when everything is old, the newest event stays as the reference point.
    await db.execute(
        update(RealtimeEvent).values(created_at=func.now() - 2 * realtime.EVENT_RETENTION)
    )
    await db.commit()
    await tasks.prune.func()
    assert list(await db.scalars(select(RealtimeEvent.seq))) == [recent]


# --- Revocation -------------------------------------------------------------


async def test_a_suspended_or_removed_member_stops_receiving_workspace_events(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    acme, other = uuid.UUID(world.acme), uuid.UUID(world.other)
    editor = await streams.connect(world.editor)
    admin = await streams.connect(world.admin)
    await publish(db, "test.before", realtime.to_workspace(acme))
    await editor.expect("test.before")

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )
    await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.admin.id}")

    # Both are told that what they reach changed, and nothing else of Acme follows.
    assert (await editor.expect("access.changed"))["data"] == {"workspace_id": world.acme}
    assert (await admin.expect("access.changed"))["data"] == {"workspace_id": world.acme}
    await publish(db, "test.acme", realtime.to_workspace(acme))
    await publish(db, "test.acme_project", realtime.to_project(acme, uuid.UUID(world.general), 0))
    await publish(
        db,
        "test.acme_people",
        realtime.to_users([world.editor.id, world.admin.id], workspace_id=acme),
    )
    await publish(db, "test.other", realtime.to_workspace(other))
    await publish(db, "test.end", everyone(world))

    # The editor is still a member of the other workspace, on the same stream.
    assert await types_until_end(editor) == ["test.other"]
    assert await types_until_end(admin) == []


async def test_the_stream_closes_as_soon_as_the_session_ends(
    streams: Streams, world: World
) -> None:
    signed_out = await streams.connect(world.editor)
    deactivated = await streams.connect(world.viewer)
    untouched = await streams.connect(world.admin)

    await world.editor.client.post("/auth/logout")
    response = await world.owner.client.patch(
        f"/instance/users/{world.viewer.id}", json={"is_active": False}
    )

    assert response.status_code == 200, response.text
    assert await signed_out.closed() == CLOSE_UNAUTHENTICATED
    assert await deactivated.closed() == CLOSE_UNAUTHENTICATED
    await untouched.send(type="ping")
    assert (await untouched.expect("pong"))["type"] == "pong"


async def test_heartbeats_carry_the_cursor_and_check_the_sessions_again(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(presence, "HEARTBEAT_INTERVAL", 0.05)
    stream = await streams.connect(world.editor)
    seq = await publish(db, "test.for_someone_else", realtime.to_users([world.admin.id]))

    while True:
        frame = json.loads(await asyncio.wait_for(stream.socket.recv(), 5))
        if frame["type"] == "heartbeat" and seq_of(frame["seq"]) == seq:
            break

    # A session that expires, with no event to announce it, ends the stream too.
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.editor.id)
        .values(expires_at=func.now() - timedelta(seconds=1))
    )
    await db.commit()
    assert await stream.closed() == CLOSE_UNAUTHENTICATED


def test_a_client_that_reads_too_slowly_is_disconnected() -> None:
    connection = Connection(Principal(user_id=uuid.uuid4()), "hash")

    for seq in range(QUEUE_SIZE + 1):
        connection.send("{}", seq)

    assert connection.closing is not None
    assert connection.closing[0] == CLOSE_SLOW_CONSUMER
    # Only the close request is left: the client resumes from its cursor.
    assert connection.queue.get_nowait() is None
    assert connection.queue.empty()


# --- Several processes ------------------------------------------------------


async def test_events_fan_out_to_the_connections_of_every_process(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    other_process = realtime.Hub()
    application = FastAPI()

    @application.websocket("/realtime")
    async def stream(websocket: WebSocket) -> None:
        await serve_stream(websocket, other_process)

    async with serve_app(application) as url:
        here = await streams.connect(world.editor)
        there = await streams.connect(world.admin, url=f"{url}/realtime")
        elsewhere = await streams.connect(world.outsider, url=f"{url}/realtime")
        acme = realtime.to_workspace(uuid.UUID(world.acme))
        # As on a busy machine: the hubs read their notifications only once all were sent.
        sent = asyncio.Event()
        for hub_ in (realtime.hub, other_process):
            handle = hub_._on_notification

            async def held(message: dict, handle=handle) -> None:
                await sent.wait()
                await handle(message)

            monkeypatch.setattr(hub_, "_on_notification", held)

        first = await publish(db, "test.first", acme)
        await realtime.publish_ephemeral(db, "test.typing", {"n": 1}, acme)
        await db.commit()
        second = await publish(db, "test.second", acme)
        await publish(db, "test.end", everyone(world))
        sent.set()

        for stream_ in (here, there):
            frames = await stream_.until("test.end")
            received = [
                (f["type"], seq_of(f["seq"])) for f in frames if f["type"].startswith("test.")
            ]
            assert received[:3] == [
                ("test.first", first),
                ("test.typing", None),
                ("test.second", second),
            ]
        assert await types_until_end(elsewhere) == []
        hubs = set(await db.scalars(select(RealtimeConnection.hub_id)))
        assert hubs == {realtime.hub.id, other_process.id}
        for stream_ in (there, elsewhere):
            await stream_.close()


# --- Presence ---------------------------------------------------------------


async def test_presence_follows_the_connections_of_a_person(
    streams: Streams, world: World, db: AsyncSession
) -> None:
    async def state(actor: Actor) -> str:
        return (await realtime.presence_of(db, [actor.id]))[actor.id]

    async def wait_for_connections(*active: bool) -> None:
        query = select(RealtimeConnection.active).where(
            RealtimeConnection.user_id == world.editor.id
        )
        expected = sorted(active)
        for _ in range(500):
            stored = sorted(await db.scalars(query))
            if stored == expected:
                return
            await asyncio.sleep(0.01)
        assert stored == expected

    async def change(stream) -> dict:
        while True:
            data = (await stream.expect("presence.changed"))["data"]
            if data["user_id"] == str(world.editor.id):
                return data

    colleague = await streams.connect(world.admin)
    stranger = await streams.connect(world.viewer)
    await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert await state(world.editor) == "offline"

    laptop = await streams.connect(world.editor)
    assert (await change(colleague))["presence"] == "online"
    assert await state(world.editor) == "online"

    phone = await streams.connect(world.editor)
    # Presence notifications are best effort when two connections change together.
    await laptop.send(type="presence", state="away")
    await wait_for_connections(False, True)
    await phone.send(type="presence", state="away")
    assert (await change(colleague))["presence"] == "away"
    assert await state(world.editor) == "away"

    await phone.send(type="presence", state="active")
    assert (await change(colleague))["presence"] == "online"

    await laptop.close()
    await wait_for_connections(True)
    await phone.close()
    assert (await change(colleague))["presence"] == "offline"
    assert await state(world.editor) == "offline"

    # Someone who shares no workspace with the person never learns about them.
    await realtime.publish_ephemeral(db, "test.end", {}, realtime.to_users([world.viewer.id]))
    await db.commit()
    frames = await stranger.until("test.end")
    assert all(frame["data"].get("user_id") != str(world.editor.id) for frame in frames[:-1])


async def test_connections_of_a_dead_process_stop_counting(db: AsyncSession, world: World) -> None:
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.editor.id, active=False))
    db.add(
        RealtimeConnection(
            hub_id=uuid.uuid4(),
            user_id=world.admin.id,
            last_seen_at=func.now() - presence.PRESENCE_TTL - timedelta(seconds=1),
        )
    )
    await db.flush()

    states = await realtime.presence_of(db, [world.editor.id, world.admin.id, world.owner.id])

    assert states == {
        world.editor.id: "away",
        world.admin.id: "offline",
        world.owner.id: "offline",
    }


# --- Limits -----------------------------------------------------------------


async def refused_with(streams: Streams, actor: Actor) -> int:
    """The close code of a stream the server refuses before its first frame."""
    cookie = {"Cookie": f"{SESSION_COOKIE}={actor.client.cookies.get(SESSION_COOKIE)}"}
    async with connect(streams.url, additional_headers=cookie) as socket:
        with pytest.raises(ConnectionClosed) as closed:
            await socket.recv()
    assert closed.value.rcvd is not None
    return closed.value.rcvd.code


async def test_a_person_and_a_process_hold_a_bounded_number_of_streams(
    streams: Streams, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "STREAM_CONNECTIONS_PER_PERSON", 2)
    monkeypatch.setattr(limits, "STREAM_CONNECTIONS_PER_PROCESS", 3)
    first = await streams.connect(world.editor)
    await streams.connect(world.editor)

    assert await refused_with(streams, world.editor) == CLOSE_TOO_MANY
    await streams.connect(world.admin)
    assert await refused_with(streams, world.viewer) == CLOSE_TRY_AGAIN

    # A stream that ends makes room again.
    await first.close()
    for _ in range(500):
        if len(realtime.hub.connections()) < 3:
            break
        await asyncio.sleep(0.01)
    again = await streams.connect(world.viewer)
    await again.send(type="ping")
    assert (await again.expect("pong"))["type"] == "pong"


async def test_a_stream_or_a_person_sending_too_many_frames_is_disconnected(
    streams: Streams, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_frames_of_connection, "limit", 3)
    monkeypatch.setattr(_frames_of_person, "limit", 5)
    flooding = await streams.connect(world.editor)
    for _ in range(4):
        await flooding.send(type="ping")
    assert await flooding.closed() == CLOSE_TOO_MANY

    # Over two streams of the same person: their sum counts too.
    one, two = await streams.connect(world.admin), await streams.connect(world.admin)
    # Each frame is answered before the next: the two streams are read side by side, and the
    # one past the limit must be the last sent.
    for stream in (one, two, one, two, one):
        await stream.send(type="ping")
        await stream.expect("pong")
    await two.send(type="ping")
    assert await two.closed() == CLOSE_TOO_MANY
    # Someone else is not affected.
    other = await streams.connect(world.viewer)
    await other.send(type="ping")
    assert (await other.expect("pong"))["type"] == "pong"


async def test_presence_changes_of_a_stream_are_coalesced(
    streams: Streams, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored: list[bool] = []
    store = presence.set_active

    async def counted(session, connection_id, user_id, active) -> None:
        stored.append(active)
        await store(session, connection_id, user_id, active)

    monkeypatch.setattr(presence, "set_active", counted)
    stream = await streams.connect(world.editor)

    async def burst(last: str) -> None:
        other = "active" if last == "away" else "away"
        for n in range(21):
            await stream.send(type="presence", state=last if n % 2 == 0 else other)

    async def stored_count(count: int) -> None:
        for _ in range(500):
            if len(stored) >= count:
                return
            await asyncio.sleep(0.01)

    # A burst of changes is stored once, as its last one.
    async def presence_now(state: str) -> str:
        """The stored presence, once the change being stored is committed."""
        for _ in range(500):
            found = (await realtime.presence_of(db, [world.editor.id]))[world.editor.id]
            await db.rollback()
            if found == state:
                return found
            await asyncio.sleep(0.01)
        return found

    await burst("away")
    await stored_count(1)
    assert stored == [False]
    assert await presence_now("away") == "away"
    # Another burst right after waits for the interval, then stores its last change.
    await burst("active")
    await stored_count(2)
    await asyncio.sleep(limits.STREAM_PRESENCE_INTERVAL + 0.2)
    assert stored == [False, True]
    assert await presence_now("online") == "online"


async def test_a_replay_checks_access_again_once_it_changes_during_the_replay(
    world: World, db: AsyncSession
) -> None:
    from syna.realtime.hub import _greet
    from syna.workspaces.models import MembershipStatus, WorkspaceMember

    acme = realtime.to_workspace(uuid.UUID(world.acme))
    cursor = await publish(db, "test.start", realtime.to_users([world.viewer.id]))
    await publish(db, "test.first", acme)
    await publish(db, "test.second", acme)
    connection = Connection(Principal(user_id=world.viewer.id), "hash")

    class Socket:
        def __init__(self) -> None:
            self.types: list[str] = []

        async def send_text(self, text: str) -> None:
            self.types.append(json.loads(text)["type"])
            if self.types[-1] == "test.first":
                # Suspended while the replay runs: the change is announced to the stream.
                async with SessionLocal() as session:
                    await session.execute(
                        update(WorkspaceMember)
                        .where(
                            WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                            WorkspaceMember.user_id == world.viewer.id,
                        )
                        .values(status=MembershipStatus.SUSPENDED)
                    )
                    await session.commit()
                connection.revoke()

    socket = Socket()
    await _greet(socket, connection, cursor)
    assert socket.types == ["hello", "test.first"]


async def test_a_replay_checks_access_again_when_it_changes_while_being_checked(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An answer about access that arrives after a revocation is not used: the event
    waits for an answer given after it."""
    from syna.realtime.hub import _greet

    hub_module = importlib.import_module("syna.realtime.hub")

    cursor = await publish(db, "test.start", realtime.to_users([world.editor.id]))
    await publish(db, "test.acme", realtime.to_workspace(uuid.UUID(world.acme)))
    connection = Connection(Principal(user_id=world.editor.id), "hash")
    resolve = hub_module.resolve
    revoked = []

    async def resolving(session: AsyncSession, recipients: Recipients, user_ids: list) -> list:
        found = await resolve(session, recipients, user_ids)
        if not revoked:
            # Suspended while this answer was on its way.
            revoked.append(True)
            await suspend_editor(db, world)
            connection.revoke()
        return found

    monkeypatch.setattr(hub_module, "resolve", resolving)

    class Socket:
        def __init__(self) -> None:
            self.types: list[str] = []

        async def send_text(self, text: str) -> None:
            self.types.append(json.loads(text)["type"])

    socket = Socket()
    await _greet(socket, connection, cursor)
    assert (revoked, socket.types) == ([True], ["hello"])


async def test_a_replay_holds_one_database_session_at_a_time(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resuming clients that each held a session while asking for another could take the
    whole pool and wait for each other."""
    from syna.realtime.hub import _greet

    hub_module = importlib.import_module("syna.realtime.hub")

    cursor = await publish(db, "test.start", realtime.to_users([world.editor.id]))
    await publish(db, "test.acme", realtime.to_workspace(uuid.UUID(world.acme)))
    connection = Connection(Principal(user_id=world.editor.id), "hash")
    open_now = most = 0

    @contextlib.asynccontextmanager
    async def counted():
        nonlocal open_now, most
        open_now += 1
        most = max(most, open_now)
        try:
            async with SessionLocal() as session:
                yield session
        finally:
            open_now -= 1

    monkeypatch.setattr(hub_module, "SessionLocal", counted)

    class Socket:
        def __init__(self) -> None:
            self.types: list[str] = []

        async def send_text(self, text: str) -> None:
            self.types.append(json.loads(text)["type"])

    socket = Socket()
    await _greet(socket, connection, cursor)
    assert (socket.types, most) == (["hello", "test.acme"], 1)


def test_every_change_that_can_end_access_to_an_event_rechecks_the_streams() -> None:
    from syna.realtime.hub import _REVOKING

    assert {
        "page.change_level",
        "page.trash",
        "page.move",
        "whiteboard.change_level",
        "whiteboard.trash",
        "whiteboard.move",
        "whiteboard.purge",
        "memory_item.change_audience",
        "audience.change_members",
        "audience.delete",
        "project_member.remove",
        "member.change_clearance",
        "conversation_member.remove",
        "bot.deactivate",
        "bot_token.revoke",
        "token.revoke",
    } <= _REVOKING
    # A row move only reorders the row inside its database.
    assert "database_row.move" not in _REVOKING


async def test_page_clearance_change_refreshes_an_open_session(streams, world):
    from .test_favourites import page

    target = await page(world.owner, world.general, "Previously readable", level_rank=0)
    editor = await streams.connect(world.editor)
    raised = await world.owner.client.put(f"/pages/{target['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200
    assert (await editor.expect("access.changed"))["data"] == {"workspace_id": world.acme}


async def access_resets_after(db: AsyncSession, seq: int) -> list[dict]:
    rows = await db.scalars(
        select(RealtimeEvent.payload)
        .where(RealtimeEvent.type == "access.changed", RealtimeEvent.seq > seq)
        .order_by(RealtimeEvent.seq)
    )
    return list(rows)


async def last_seq(db: AsyncSession) -> int:
    return await db.scalar(select(func.coalesce(func.max(RealtimeEvent.seq), 0)))


async def test_trashing_moving_and_purging_a_page_refresh_content_without_revoking(world, db):
    from .test_favourites import page

    content_only = {"workspace_id": world.acme, "project_scope_changed": False, "revoked": False}
    parent = await page(world.owner, world.general, "Parent", level_rank=0)
    target = await page(world.owner, world.general, "Moved around", level_rank=0)

    seq = await last_seq(db)
    moved = await world.owner.client.post(
        f"/pages/{target['id']}/move", json={"parent_id": parent["id"]}
    )
    assert moved.status_code == 200, moved.text
    assert await access_resets_after(db, seq) == [content_only]

    seq = await last_seq(db)
    trashed = await world.owner.client.delete(f"/pages/{target['id']}")
    assert trashed.status_code == 204, trashed.text
    assert await access_resets_after(db, seq) == [content_only]

    seq = await last_seq(db)
    purged = await world.owner.client.post(f"/pages/{target['id']}/purge")
    assert purged.status_code == 204, purged.text
    assert await access_resets_after(db, seq) == [content_only]


async def test_a_move_that_raises_the_level_still_revokes(world, db):
    from .test_favourites import page

    parent = await page(world.owner, world.general, "Board only", level_rank=20)
    target = await page(world.owner, world.general, "Readable by all", level_rank=0)

    seq = await last_seq(db)
    moved = await world.owner.client.post(
        f"/pages/{target['id']}/move", json={"parent_id": parent["id"]}
    )
    assert moved.status_code == 200, moved.text
    assert await access_resets_after(db, seq) == [{"workspace_id": world.acme}]


async def test_two_step_requirement_resets_an_already_open_unverified_session(streams, world):
    from .test_two_step_domains import require_two_step

    editor = await streams.connect(world.editor)
    await require_two_step(world)
    assert (await editor.expect("access.changed"))["data"] == {"workspace_id": world.acme}
    assert world.acme not in {
        w["id"] for w in (await world.editor.client.get("/auth/me")).json()["workspaces"]
    }


async def test_channel_level_raise_resets_previous_guest_readers(streams, api, world):
    from .messaging import create_channel
    from .test_guests import invite_guest

    channel = await create_channel(world.owner, world.general, "shared", level_rank=0)
    guest = await invite_guest(
        api, world.owner, world.acme, "guest@example.com", channel, clearance_rank=0
    )
    stream = await streams.connect(guest)
    raised = await world.owner.client.patch(
        f"/conversations/{channel['id']}", json={"level_rank": 20}
    )
    assert raised.status_code == 200
    assert (await stream.expect("access.changed"))["data"] == {"workspace_id": world.acme}


async def test_what_a_person_may_do_is_told_without_dropping_what_they_read(streams, world):
    editor = await streams.connect(world.editor)
    given = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"duties": ["people"]}
    )
    assert given.status_code == 200, given.text
    light = {"workspace_id": world.acme, "project_scope_changed": False, "revoked": False}
    assert (await editor.expect("access.changed"))["data"] == light
    switched = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"create_projects": "editors"}
    )
    assert switched.status_code == 200, switched.text
    assert (await editor.expect("access.changed"))["data"] == light


async def test_concurrent_fact_and_source_raises_publish_once_per_transaction(world, db):
    from syna.memory import service
    from syna.memory.models import MemoryItem

    from .conftest import wait_for_waiters
    from .test_memory_api import extracted, imported

    source = await imported(db, world.general, "shared evidence", level_rank=0)
    fact = await extracted(db, "derived", source)
    signal = (
        select(func.count())
        .select_from(RealtimeEvent)
        .where(RealtimeEvent.type == "access.changed")
    )
    before = await db.scalar(signal)

    async def raise_source():
        async with SessionLocal() as session:
            await service.raise_level(session, world.owner.principal, source.id, 20)
            await session.commit()

    async with SessionLocal() as editor:
        await editor.execute(
            select(MemoryItem.id).where(MemoryItem.id == fact.id).with_for_update()
        )
        async with asyncio.TaskGroup() as group:
            group.create_task(raise_source())
            await wait_for_waiters(1)
            await service.raise_level(editor, world.owner.principal, fact.id, 10)
            await editor.commit()
    assert await db.scalar(signal) == before + 2
    await db.refresh(fact)
    assert fact.level_rank == 20


async def test_access_resets_follow_savepoint_and_outer_rollback(world, db):
    from syna.realtime.hub import _stage_reset

    space = uuid.UUID(world.acme)
    recipient = realtime.to_users([world.editor.id])
    other = realtime.to_users([world.viewer.id])
    resets = (
        select(RealtimeEvent.recipients, RealtimeEvent.payload)
        .where(RealtimeEvent.type == "access.changed")
        .order_by(RealtimeEvent.seq)
    )
    async with db.begin_nested():
        _stage_reset(db, space, recipient, project_scope_changed=False)
    nested = await db.begin_nested()
    _stage_reset(db, space, other)
    await nested.rollback()
    assert not (await db.execute(resets)).all()
    await db.commit()
    content_reset = (
        recipient.to_json(),
        {"workspace_id": world.acme, "project_scope_changed": False},
    )
    assert (await db.execute(resets)).all() == [content_reset]
    _stage_reset(db, space, other)
    await db.rollback()
    await db.commit()
    assert (await db.execute(resets)).all() == [content_reset]

    _stage_reset(db, space, recipient, project_scope_changed=False)
    async with db.begin_nested():
        _stage_reset(db, space, recipient)
    await db.commit()
    assert (await db.execute(resets)).all() == [
        content_reset,
        (recipient.to_json(), {"workspace_id": world.acme}),
    ]


@pytest.mark.parametrize("replay", [False, True])
async def test_withdrawn_message_is_discarded_before_delivery(world, db, replay):
    from syna.pages.models import Page
    from syna.realtime.hub import _greet, _write

    from .messaging import create_channel, post
    from .test_ask_proposals import _apply, _conversation, _propose
    from .test_pages import create
    from .test_private_pages import change

    channel = await create_channel(world.owner, world.general, "plans")
    source = await create(world.owner, world.general, "Source")
    cursor = await publish(db, "test.start", realtime.to_users([world.editor.id]))
    await post(world.owner, channel, "Before withdrawal")
    conv = await _conversation(db, world.owner, world.acme)
    proposal = await _propose(
        world.owner,
        conv,
        "post_message",
        {"conversation_id": channel["id"], "text": "Withdrawn detail"},
        [(Page, uuid.UUID(source["id"]))],
    )
    applied = await _apply(world.owner, conv, proposal.proposal.id)
    assert applied.status_code == 200
    connection = Connection(world.editor.principal, "hash")
    hub = realtime.Hub()
    hub.last_seq = cursor
    hub._connections[world.editor.id] = {connection}

    class Socket:
        frames = []

        async def send_text(self, text):
            self.frames.append(text)
            if "Before withdrawal" in text:
                await change(world.owner, source, "author")

        async def close(self, code, reason):
            pass

    socket = Socket()
    if replay:
        await _greet(socket, connection, cursor)
    else:
        await hub._dispatch_stored()
        connection.queue.put_nowait(None)
        await _write(socket, connection)
    assert "Before withdrawal" in str(socket.frames)
    assert "Withdrawn detail" not in str(socket.frames)
    assert (await world.editor.client.get(f"/conversations/{channel['id']}")).status_code == 200
