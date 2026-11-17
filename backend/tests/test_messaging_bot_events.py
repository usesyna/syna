"""Signed outgoing events: what a bot receives at its address, how it is signed, retried,
paused and logged, and where it is never sent."""

import hashlib
import hmac
import ipaddress
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import net
from syna.messaging import outgoing
from syna.messaging.integration_models import Bot, BotDelivery
from syna.messaging.models import Message

from .bot_support import add_bot, bot_post, bot_token, install_bot
from .conftest import Api, World
from .messaging import create_channel, post

URL = "https://bot.example.com/events"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every name resolves to a public address: nothing is looked up for real."""

    async def resolve(host: str, port: int) -> list:
        return [ipaddress.ip_address("93.184.215.14")]

    monkeypatch.setattr(net, "_resolve", resolve)


class Receiver:
    """A fake bot server: records the requests and answers with ``status``."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, headers={"Location": "https://elsewhere.example"})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]


@pytest.fixture
def receiver(monkeypatch: pytest.MonkeyPatch) -> Receiver:
    fake = Receiver()
    monkeypatch.setattr(outgoing, "client", fake.client)
    return fake


@pytest.fixture
async def bot(world: World) -> dict:
    return await install_bot(world.admin, world.acme)


async def configure(world: World, bot: dict, url: str = URL) -> str:
    response = await world.admin.client.put(f"/bots/{bot['id']}/events", json={"url": url})
    assert response.status_code == 200, response.text
    return response.json()["secret"]


async def pending(db: AsyncSession, bot: dict) -> list[BotDelivery]:
    rows = await db.scalars(
        select(BotDelivery)
        .where(BotDelivery.bot_id == uuid.UUID(bot["id"]))
        .order_by(BotDelivery.created_at)
        .execution_options(populate_existing=True)
    )
    return list(rows)


async def deliver_all(db: AsyncSession, bot: dict) -> None:
    for delivery in await pending(db, bot):
        await outgoing.attempt(delivery.id)
    await db.rollback()


def verify(secret: str, request: httpx.Request) -> bool:
    """What a receiver does."""
    timestamp = request.headers["X-Syna-Timestamp"]
    expected = hmac.new(
        secret.encode(), timestamp.encode() + b"." + request.content, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest("sha256=" + expected, request.headers["X-Syna-Signature"])


# --- Configuration ----------------------------------------------------------


async def test_the_address_is_checked_and_the_secret_shown_once(
    api: Api, world: World, bot: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = await configure(world, bot)
    assert secret.startswith("syna_whsec_")
    shown = await world.admin.client.get(f"/bots/{bot['id']}/events")
    assert shown.json()["secret"] is None
    assert shown.json()["active"] is True
    # Changing the address keeps the secret; rotating gives a new one, once.
    again = await world.admin.client.put(f"/bots/{bot['id']}/events", json={"url": URL + "/v2"})
    assert again.json()["secret"] is None
    rotated = await world.admin.client.post(f"/bots/{bot['id']}/events/secret")
    assert rotated.json()["secret"] not in (None, secret)

    http = await world.admin.client.put(
        f"/bots/{bot['id']}/events", json={"url": "http://bot.example.com/events"}
    )
    assert http.json()["code"] == "bot.events_url_blocked"

    async def private(host: str, port: int) -> list:
        return [ipaddress.ip_address("10.1.2.3")]

    monkeypatch.setattr(net, "_resolve", private)
    blocked = await world.admin.client.put(
        f"/bots/{bot['id']}/events", json={"url": "https://intranet.example.com/hook"}
    )
    assert blocked.json()["code"] == "bot.events_url_blocked"
    for literal in ("https://127.0.0.1/x", "https://169.254.169.254/latest", "https://[::1]/x"):
        refused = await world.admin.client.put(f"/bots/{bot['id']}/events", json={"url": literal})
        assert refused.status_code == 422, literal

    assert (await world.editor.client.get(f"/bots/{bot['id']}/events")).status_code == 403
    audit = str(await api.audit(world.owner, world.acme))
    assert "bot.events_configure" in audit
    assert secret not in audit
    assert rotated.json()["secret"] not in audit


async def test_a_token_never_points_the_events_elsewhere(api: Api, world: World, bot: dict) -> None:
    await configure(world, bot)
    # A read-write token of an admin, even without the conversations option, would read
    # every conversation of the bot by moving its events: only a person at a browser.
    client, _ = await api.token(world.admin)
    for method, path, body in [
        ("PUT", "/events", {"url": "https://attacker.example/x"}),
        ("POST", "/events/secret", None),
        ("POST", "/events/resume", None),
        ("POST", "/events/test", None),
    ]:
        response = await client.request(method, f"/bots/{bot['id']}{path}", json=body)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["code"] == "auth.session_required", path
    shown = await world.admin.client.get(f"/bots/{bot['id']}/events")
    assert shown.json()["url"] == URL


async def test_the_address_and_the_secret_need_a_recent_second_step(
    world: World, bot: dict, db: AsyncSession
) -> None:
    from syna.auth.models import UserSession

    from .test_two_step import enrol

    await enrol(world.admin)
    await configure(world, bot)
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.admin.id)
        .values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    moved = await world.admin.client.put(
        f"/bots/{bot['id']}/events", json={"url": URL + "/elsewhere"}
    )
    rotated = await world.admin.client.post(f"/bots/{bot['id']}/events/secret")
    for response in (moved, rotated):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "auth.two_step_confirmation_required"


async def test_a_new_address_drops_what_waited_for_the_old_one(
    api: Api, world: World, bot: dict, db: AsyncSession, receiver: Receiver
) -> None:
    await configure(world, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    await post(world.editor, channel, "for the old receiver")
    await configure(world, bot, "https://other.example.com/events")
    await deliver_all(db, bot)
    assert receiver.requests == []
    assert {row.status for row in await pending(db, bot)} == {"dropped"}
    # The same address again drops nothing.
    await post(world.editor, channel, "for the new receiver")
    await configure(world, bot, "https://other.example.com/events")
    assert [row.status for row in await pending(db, bot)][-1] == "pending"
    audit = await api.audit(world.owner, world.acme, action="bot.events_configure")
    assert audit[0]["metadata"]["host"] == "other.example.com"
    assert audit[0]["metadata"].get("previous_host") is None
    assert audit[1]["metadata"]["previous_host"] == "bot.example.com"
    assert "/events" not in str(audit)


# --- What is sent -----------------------------------------------------------


async def test_events_of_its_conversations_are_signed_and_sent(
    api: Api, world: World, bot: dict, receiver: Receiver, db: AsyncSession
) -> None:
    secret = await configure(world, bot)
    client, _ = await bot_token(api, world.admin, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    other = await create_channel(world.editor, world.general, "elsewhere")
    await add_bot(world.editor, channel, bot)
    await post(world.editor, other, "not for the bot")
    message = await post(world.editor, channel, "ship it")
    await world.editor.client.put(f"/messages/{message['id']}/reactions/%F0%9F%9A%80")
    # What the bot does itself is not sent back to it.
    await bot_post(client, channel, "shipping")

    await deliver_all(db, bot)
    types = [body["type"] for body in receiver.bodies()]
    assert types == ["bot.added", "message.created", "reaction.added"]
    created = receiver.bodies()[1]
    assert created["data"]["message"]["body"] == "ship it"
    assert created["bot_id"] == bot["id"]
    assert created["workspace_id"] == world.acme

    request = receiver.requests[1]
    assert request.headers["X-Syna-Delivery"] == created["id"]
    assert request.headers["X-Syna-Event"] == "message.created"
    assert abs(int(request.headers["X-Syna-Timestamp"]) - datetime.now(UTC).timestamp()) < 60
    assert verify(secret, request)
    # A forged body or another secret does not verify.
    forged = httpx.Request("POST", URL, headers=request.headers, content=request.content + b" ")
    assert not verify(secret, forged)
    assert not verify("syna_whsec_other", request)

    log = await world.admin.client.get(f"/bots/{bot['id']}/deliveries")
    assert [item["status"] for item in log.json()] == ["delivered"] * 3
    assert "ship it" not in log.text
    # The content does not stay once delivered.
    assert all(row.payload is None for row in await pending(db, bot))


async def test_a_removed_bot_is_told_and_then_receives_nothing(
    world: World, bot: dict, receiver: Receiver, db: AsyncSession
) -> None:
    await configure(world, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    await world.editor.client.delete(f"/conversations/{channel['id']}/bots/{bot['id']}")
    await post(world.editor, channel, "after the bot left")
    await deliver_all(db, bot)
    # What still waited about that conversation (its arrival) went with the removal.
    assert [body["type"] for body in receiver.bodies()] == ["bot.removed"]


async def test_what_waits_is_dropped_when_the_bot_leaves_or_is_deactivated(
    world: World, bot: dict, receiver: Receiver, db: AsyncSession
) -> None:
    await configure(world, bot)
    receiver.status = 503
    channel = await create_channel(world.editor, world.general, "deploys")
    other = await create_channel(world.editor, world.general, "builds")
    await add_bot(world.editor, channel, bot)
    await add_bot(world.editor, other, bot)
    await post(world.editor, channel, "posted while the bot was there")
    for delivery in await pending(db, bot):
        await outgoing.attempt(delivery.id)
    await db.rollback()
    receiver.status = 200
    sent_before = len(receiver.requests)
    removed = await world.editor.client.delete(f"/conversations/{channel['id']}/bots/{bot['id']}")
    assert removed.status_code == 204
    waiting = [row.event_type for row in await pending(db, bot) if row.status == "pending"]
    await db.rollback()
    # Only what concerns another conversation, and the notice of the removal, still wait.
    assert sorted(waiting) == ["bot.added", "bot.removed"]
    await deliver_all(db, bot)
    bodies = receiver.bodies()[sent_before:]
    assert [body["type"] for body in bodies] == ["bot.added", "bot.removed"]
    assert bodies[0]["data"]["conversation_id"] == other["id"]

    # Deactivated: nothing waits any more.
    await post(world.editor, other, "for the builds")
    deactivated = await world.admin.client.post(f"/bots/{bot['id']}/deactivate")
    assert deactivated.status_code == 200, deactivated.text
    assert {row.status for row in await pending(db, bot)} <= {"dropped", "delivered", "failed"}


async def test_a_delivery_is_checked_again_when_it_is_sent(
    world: World, bot: dict, receiver: Receiver, db: AsyncSession
) -> None:
    await configure(world, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    await post(world.editor, channel, "queued")
    # The link is gone without the removal path (as a cascade would do it).
    from syna.messaging.integration_models import ConversationBot

    await db.execute(
        ConversationBot.__table__.delete().where(
            ConversationBot.conversation_id == uuid.UUID(channel["id"])
        )
    )
    await db.commit()
    await deliver_all(db, bot)
    assert receiver.requests == []
    assert {row.status for row in await pending(db, bot)} == {"dropped"}


async def test_a_message_deleted_before_its_delivery_is_not_sent(
    world: World, bot: dict, receiver: Receiver, db: AsyncSession
) -> None:
    await configure(world, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    await deliver_all(db, bot)
    message = await post(world.editor, channel, "oops, a password")
    await world.editor.client.delete(f"/messages/{message['id']}")
    await deliver_all(db, bot)

    sent = [body["type"] for body in receiver.bodies()]
    assert sent == ["bot.added", "message.deleted"]
    assert "password" not in str(receiver.bodies())
    rows = await pending(db, bot)
    assert [row.status for row in rows if row.event_type == "message.created"] == ["dropped"]


async def test_an_edit_drops_the_earlier_text_waiting_for_the_bot(
    world: World, bot: dict, receiver: Receiver, db: AsyncSession
) -> None:
    await configure(world, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    await deliver_all(db, bot)
    message = await post(world.editor, channel, "the password is hunter2")
    edited = await world.editor.client.patch(
        f"/messages/{message['id']}", json={"body": "ask me for the password"}
    )
    assert edited.status_code == 200, edited.text
    # Nothing waits with the earlier text, as nothing is replayed with it.
    rows = await pending(db, bot)
    assert "hunter2" not in str([row.payload for row in rows])
    assert [row.status for row in rows if row.event_type == "message.created"] == ["dropped"]
    await db.rollback()
    await deliver_all(db, bot)
    assert [body["type"] for body in receiver.bodies()] == ["bot.added", "message.updated"]
    assert "hunter2" not in str(receiver.bodies())
    assert "ask me" in str(receiver.bodies())


# --- Failures ---------------------------------------------------------------


@pytest.mark.parametrize("status", [500, 302])
async def test_failed_attempts_are_retried_with_backoff_then_given_up(
    world: World, bot: dict, receiver: Receiver, db: AsyncSession, status: int
) -> None:
    await configure(world, bot)
    receiver.status = status
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    [delivery] = await pending(db, bot)

    await outgoing.attempt(delivery.id)
    [delivery] = await pending(db, bot)
    assert delivery.status == "pending"
    assert delivery.attempts == 1
    assert delivery.response_status == status
    wait = delivery.next_attempt_at - delivery.last_attempt_at
    assert wait == outgoing.BACKOFF[0]
    # A redirect is never followed.
    assert len(receiver.requests) == 1

    for _ in range(outgoing.MAX_ATTEMPTS - 1):
        await outgoing.attempt(delivery.id)
    [delivery] = await pending(db, bot)
    assert delivery.status == "failed"
    assert delivery.attempts == outgoing.MAX_ATTEMPTS
    assert delivery.payload is None
    assert str(status) in delivery.error
    # Settled: running it again does nothing.
    await outgoing.attempt(delivery.id)
    assert len(receiver.requests) == outgoing.MAX_ATTEMPTS


async def test_sustained_failure_pauses_the_events_until_an_admin_resumes(
    api: Api, world: World, bot: dict, receiver: Receiver, db: AsyncSession
) -> None:
    await configure(world, bot)
    receiver.status = 503
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    await post(world.editor, channel, "first")
    await db.execute(
        update(Bot)
        .where(Bot.id == uuid.UUID(bot["id"]))
        .values(
            failure_count=outgoing.PAUSE_AFTER_FAILURES - 1,
            failing_since=datetime.now(UTC) - outgoing.PAUSE_AFTER - timedelta(minutes=1),
        )
    )
    await db.commit()
    first, second = await pending(db, bot)
    await outgoing.attempt(first.id)

    events = (await world.admin.client.get(f"/bots/{bot['id']}/events")).json()
    assert events["active"] is False
    assert "Paused after 10 failed attempts" in events["pause_reason"]
    assert "503" in events["pause_reason"]
    rows = {row.id: row for row in await pending(db, bot)}
    assert rows[second.id].status == "dropped"
    # Nothing is recorded while paused.
    await post(world.editor, channel, "while paused")
    assert len(await pending(db, bot)) == 2

    # The test event goes out anyway and says how it went.
    receiver.status = 200
    tested = await world.admin.client.post(f"/bots/{bot['id']}/events/test")
    assert tested.json()["status"] == "delivered"
    assert receiver.bodies()[-1]["type"] == "ping"

    resumed = await world.admin.client.post(f"/bots/{bot['id']}/events/resume")
    assert resumed.json()["active"] is True
    await post(world.editor, channel, "after resuming")
    await deliver_all(db, bot)
    assert receiver.bodies()[-1]["data"]["message"]["body"] == "after resuming"
    actions = [event["action"] for event in await api.audit(world.owner, world.acme)]
    assert {"bot.events_pause", "bot.events_resume"} <= set(actions)


async def test_an_address_that_now_resolves_to_a_private_network_is_not_reached(
    world: World, bot: dict, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await configure(world, bot)
    channel = await create_channel(world.editor, world.general, "deploys")

    async def rebound(host: str, port: int) -> list:
        return [ipaddress.ip_address("192.168.1.20")]

    monkeypatch.setattr(net, "_resolve", rebound)
    await add_bot(world.editor, channel, bot)
    [delivery] = await pending(db, bot)
    await outgoing.attempt(delivery.id)
    [delivery] = await pending(db, bot)
    assert delivery.status == "pending"
    assert "private network" in delivery.error


async def test_turning_the_events_off_drops_what_waits(
    world: World, bot: dict, db: AsyncSession, receiver: Receiver
) -> None:
    await configure(world, bot)
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_bot(world.editor, channel, bot)
    off = await world.admin.client.delete(f"/bots/{bot['id']}/events")
    assert off.json()["url"] is None
    await deliver_all(db, bot)
    assert receiver.requests == []
    assert [row.status for row in await pending(db, bot)] == ["dropped"]
    test: Callable = world.admin.client.post
    assert (await test(f"/bots/{bot['id']}/events/test")).json()["code"] == (
        "bot.events_not_configured"
    )


# --- What bots never receive ------------------------------------------------

PEOPLE_AND_BOTS = {"person", "bot"}


async def authors_until(stream, body: str) -> set[str]:
    """The kinds of authors of the messages a stream receives until one with ``body``."""
    authors = set()
    while True:
        frame = await stream.next()
        if frame["type"] != "message.created":
            continue
        authors.add(frame["data"]["message"]["author_kind"])
        if frame["data"]["message"]["body"] == body:
            return authors


async def test_a_bot_never_reads_what_comes_from_the_memory(
    api: Api, world: World, bot: dict, receiver: Receiver, db: AsyncSession, streams
) -> None:
    from syna.messaging import assistant

    from .automation_support import create_rule, run_due
    from .bot_support import bot_stream
    from .search_support import note
    from .test_messaging_assistant import ASK, FakeResponder, Result, Source, answer_all

    await configure(world, bot)
    client, token = await bot_token(api, world.admin, bot)
    channel = await create_channel(world.editor, world.general, "deploys", level_rank=0)
    await add_bot(world.editor, channel, bot)
    stream = await bot_stream(streams, token)
    plan = await note(db, world.editor, world.general, "Plan", "Ship on FRIDAY", level_rank=0)
    fake = FakeResponder()
    fake.result = Result("answered", "We ship on Friday [1].", [Source(1, plan.id)])
    previous = assistant.register_responder(fake)
    assistant.person_limiter.clear()
    assistant.conversation_limiter.clear()
    try:
        question = await post(world.editor, channel, ASK)
        [request] = await answer_all(db)
    finally:
        assistant.register_responder(previous)
    assert request.outcome == "answered"
    await create_rule(
        world.admin,
        world.acme,
        name="Plans",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"text_contains": "FRIDAY"},
        action={"type": "notify", "conversation_id": channel["id"]},
    )
    await note(db, world.editor, world.general, "Plan 2", "Ship FRIDAY again", level_rank=0)
    await run_due()
    rule_posts = await db.scalar(
        select(func.count()).where(
            Message.conversation_id == uuid.UUID(channel["id"]),
            Message.author_kind == "integration",
        )
    )
    await db.commit()
    assert rule_posts == 1
    await post(world.editor, channel, "a person writes")

    # The history, a single read and a thread: only what people and bots wrote.
    listed = (await client.get(f"/conversations/{channel['id']}/messages")).json()["items"]
    assert {message["author_kind"] for message in listed} - {"system"} <= PEOPLE_AND_BOTS
    assert (await client.get(f"/messages/{request.reply_id}")).status_code == 404
    thread = (await client.get(f"/messages/{question['id']}/thread")).json()
    assert thread["replies"] == []
    # Its stream, a replay of it and its address get nothing of them either.
    assert await authors_until(stream, "a person writes") - {"system"} <= PEOPLE_AND_BOTS
    replayed = await bot_stream(streams, token, cursor=stream.hello["seq"])
    assert await authors_until(replayed, "a person writes") - {"system"} <= PEOPLE_AND_BOTS
    await deliver_all(db, bot)
    sent = [body["data"]["message"] for body in receiver.bodies() if "message" in body["data"]]
    assert {message["author_kind"] for message in sent} == {"person"}
    assert "Friday" not in json.dumps(receiver.bodies())


async def test_a_bot_is_never_told_what_happened_to_the_conversation(
    api: Api, world: World, bot: dict, db: AsyncSession, streams
) -> None:
    from .bot_support import bot_stream
    from .messaging import join

    client, token = await bot_token(api, world.admin, bot)
    channel = await create_channel(world.editor, world.general, "deploys", level_rank=0)
    await add_bot(world.editor, channel, bot)
    stream = await bot_stream(streams, token)
    await join(world.viewer, channel)
    await post(world.editor, channel, "after the join")

    assert await authors_until(stream, "after the join") == {"person"}
    replayed = await bot_stream(streams, token, cursor=stream.hello["seq"])
    assert await authors_until(replayed, "after the join") == {"person"}
    listed = (await client.get(f"/conversations/{channel['id']}/messages")).json()["items"]
    assert {message["author_kind"] for message in listed} == {"person"}
    system = await db.scalar(
        select(Message.id).where(
            Message.conversation_id == uuid.UUID(channel["id"]), Message.author_kind == "system"
        )
    )
    await db.commit()
    assert (await client.get(f"/messages/{system}")).status_code == 404
