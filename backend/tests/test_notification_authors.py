"""Notifications of messages written by bots, webhooks, the assistant and the scheduler: the
rules of a person's message, and never a notification, an e-mail or a push for a bot."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.messaging import assistant, previews
from syna.notifications.models import Notification
from syna.realtime.models import RealtimeEvent

from .bot_support import add_bot, bot_post, bot_token, install_bot
from .conftest import Actor, Api, World
from .messaging import create_channel, join, mention, post
from .test_messaging_assistant import ASK, FakeResponder, Result, answer_all
from .test_messaging_previews import Site
from .test_scheduled_messages import run_due, schedule


async def items(actor: Actor) -> list[dict]:
    response = await actor.client.get("/notifications")
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def kinds(actor: Actor) -> list[str]:
    return [item["kind"] for item in await items(actor)]


async def wants_everything(actor: Actor, channel: dict) -> None:
    response = await actor.client.patch(
        f"/conversations/{channel['id']}/preferences", json={"notify": "all"}
    )
    assert response.status_code == 200, response.text


async def webhook_post(anonymous: AsyncClient, hook: dict, text: str) -> None:
    sent = await anonymous.post(
        "/hooks/channels/" + hook["url"].rsplit("/", 1)[1],
        json={"text": text},
        headers={"Authorization": f"Bearer {hook['secret']}"},
    )
    assert sent.status_code == 200, sent.text


async def notifications_of(db: AsyncSession, user_id: uuid.UUID | str) -> int:
    count = await db.scalar(
        select(func.count()).where(Notification.user_id == uuid.UUID(str(user_id)))
    )
    await db.commit()
    return count or 0


@pytest.fixture
async def channel(world: World) -> dict:
    channel = await create_channel(world.editor, world.general, "deploys", level_rank=0)
    await join(world.viewer, channel)
    await join(world.admin, channel)
    await wants_everything(world.admin, channel)
    return channel


@pytest.fixture
def responder() -> FakeResponder:
    fake = FakeResponder()
    previous = assistant.register_responder(fake)
    yield fake
    assistant.register_responder(previous)


async def test_a_bot_notifies_like_a_person_and_is_never_notified(
    api: Api, world: World, channel: dict, db: AsyncSession
) -> None:
    bot = await install_bot(world.admin, world.acme)
    client, _ = await bot_token(api, world.admin, bot)
    assert (await add_bot(world.editor, channel, bot)).status_code == 200

    said = await bot_post(client, channel, f"{mention(world.viewer)} deployed")
    [item] = await items(world.viewer)
    assert (item["kind"], item["actor_id"]) == ("mention", bot["user_id"])
    # Without a mention, only who asked for every message hears of it.
    await bot_post(client, channel, "nothing to see")
    assert await kinds(world.viewer) == ["mention"]
    assert await kinds(world.admin) == ["message", "message"]

    # The bot follows its thread like an author, but is never notified, nor mentioned.
    await post(world.editor, channel, f"{mention(world.viewer)} thanks", thread_root_id=said["id"])
    await post(world.editor, channel, f"[[user:{bot['user_id']}]] [[everyone]] done")
    assert await notifications_of(db, bot["user_id"]) == 0
    assert (await client.get("/notifications")).json()["code"] == "bot.not_allowed"
    assert (await client.get("/notifications/settings")).json()["code"] == "bot.not_allowed"


async def test_a_webhook_notifies_like_a_person_would(
    world: World, channel: dict, anonymous: AsyncClient
) -> None:
    created = await world.editor.client.post(
        f"/conversations/{channel['id']}/webhooks", json={"name": "CI", "auth": "header"}
    )
    hook = created.json()
    await webhook_post(anonymous, hook, "build 42 passed")
    # A post mentions nobody: only who asked for every message hears of it.
    assert await kinds(world.viewer) == []
    assert await kinds(world.admin) == ["message"]
    await webhook_post(anonymous, hook, f"{mention(world.viewer)} build 43 failed")
    [item] = await items(world.viewer)
    assert (item["kind"], item["actor_id"]) == ("mention", None)
    # Everyone, as for a person who writes it; the webhook's creator included.
    await webhook_post(anonymous, hook, "[[everyone]] release frozen")
    assert await kinds(world.editor) == ["mention"]


async def test_the_answer_of_the_assistant_notifies_the_asker_once_as_a_thread_reply(
    world: World, channel: dict, responder: FakeResponder, db: AsyncSession
) -> None:
    responder.result = Result("answered", "On Friday.")
    question = await post(world.viewer, channel, ASK)
    before = await kinds(world.admin)
    [request] = await answer_all(db)
    assert request.outcome == "answered"
    [item] = await items(world.viewer)
    assert item["kind"] == "thread_reply"
    assert item["target"] == {"type": "message", "id": str(request.reply_id)}
    assert item["thread_id"] == question["id"]
    assert item["actor_id"] is None
    # Answering again changes nothing; readers who do not follow the thread hear nothing.
    await assistant.answer(request.id)
    assert await kinds(world.viewer) == ["thread_reply"]
    assert await kinds(world.editor) == []
    assert await kinds(world.admin) == before


async def test_a_scheduled_message_notifies_as_its_author(
    world: World, channel: dict, db: AsyncSession
) -> None:
    waiting = await schedule(world.editor, channel, f"{mention(world.viewer)} standup")
    assert await kinds(world.viewer) == []
    await run_due(db, waiting["id"])
    [item] = await items(world.viewer)
    assert (item["kind"], item["actor_id"]) == ("mention", str(world.editor.id))
    assert await kinds(world.editor) == []


async def test_a_link_preview_update_creates_no_notification(
    world: World, channel: dict, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site()
    monkeypatch.setattr(previews, "client", site.client)
    message = await post(world.editor, channel, f"{mention(world.viewer)} https://example.com/plan")
    created = await db.scalar(
        select(func.count()).where(RealtimeEvent.type == "notification.created")
    )
    await db.commit()
    await previews.refresh(uuid.UUID(message["id"]))
    assert site.requests
    after = await db.scalar(
        select(func.count()).where(RealtimeEvent.type == "notification.created")
    )
    assert after == created
    assert await kinds(world.viewer) == ["mention"]
    assert await kinds(world.admin) == ["message"]


async def test_a_bot_never_notifies_everyone(api: Api, world: World, channel: dict) -> None:
    bot = await install_bot(world.admin, world.acme)
    client, _ = await bot_token(api, world.admin, bot)
    assert (await add_bot(world.editor, channel, bot)).status_code == 200

    said = await bot_post(client, channel, f"[[everyone]] [[here]] {mention(world.viewer)} deploy")
    assert {m["type"] for m in said["mentions"]} == {"user"}
    assert "everyone" in said["body"]
    assert await kinds(world.editor) == []
    assert await kinds(world.viewer) == ["mention"]
