"""Slash commands: registered by bots, handed to them instead of being posted, answered once
with a short-lived handle, to the invoker alone or in the conversation."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem
from syna.messaging import tasks
from syna.messaging.integration_models import CommandInvocation
from syna.realtime.models import RealtimeEvent

from .bot_support import add_bot, bot_stream, bot_token, install_bot
from .conftest import Actor, Api, Streams, World
from .messaging import add_member, create_channel, history, post
from .search_support import search

DEPLOY = {"name": "deploy", "description": "Deploy a branch", "argument_hint": "[env]"}


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


@pytest.fixture
async def bot(world: World) -> dict:
    return await install_bot(world.admin, world.acme)


@pytest.fixture
async def bot_client(api: Api, world: World, bot: dict) -> AsyncClient:
    client, _ = await bot_token(api, world.admin, bot)
    response = await client.put("/bots/me/commands", json=[DEPLOY])
    assert response.status_code == 200, response.text
    return client


@pytest.fixture
async def channel(world: World, bot: dict, peer: Actor) -> dict:
    channel = await create_channel(world.editor, world.general, "deploys")
    await add_member(world.editor, channel, peer)
    await add_bot(world.editor, channel, bot)
    return channel


async def invoke(actor: Actor, conversation: dict, text: str, **fields):
    return await actor.client.post(
        f"/conversations/{conversation['id']}/commands", json={"text": text, **fields}
    )


# --- Registering ------------------------------------------------------------


async def test_names_are_unique_in_the_workspace_and_some_are_reserved(
    api: Api, world: World, bot_client: AsyncClient
) -> None:
    me = await bot_client.get("/bots/me")
    assert me.json()["commands"] == [DEPLOY]
    reserved = await bot_client.put("/bots/me/commands", json=[{"name": "help"}])
    assert reserved.json()["code"] == "command.reserved"
    twice = await bot_client.put("/bots/me/commands", json=[DEPLOY, DEPLOY])
    assert twice.json()["code"] == "command.duplicate"
    bad = await bot_client.put("/bots/me/commands", json=[{"name": "no spaces"}])
    assert bad.status_code == 422

    other = await install_bot(world.admin, world.acme, "Other bot")
    other_client, _ = await bot_token(api, world.admin, other)
    taken = await other_client.put("/bots/me/commands", json=[{"name": "DEPLOY"}])
    assert taken.json()["code"] == "command.name_taken"
    # Another workspace has its own names.
    foreign = await install_bot(world.owner, world.other, "Foreign")
    foreign_client, _ = await bot_token(api, world.owner, foreign)
    assert (await foreign_client.put("/bots/me/commands", json=[DEPLOY])).status_code == 200


async def test_the_composer_offers_the_commands_of_the_bots_in_the_conversation(
    world: World, bot: dict, bot_client: AsyncClient, channel: dict
) -> None:
    offered = await world.editor.client.get(f"/conversations/{channel['id']}/commands")
    assert [(item["name"], item["bot"]["id"]) for item in offered.json()] == [("deploy", bot["id"])]
    elsewhere = await create_channel(world.editor, world.general, "elsewhere")
    assert (
        await world.editor.client.get(f"/conversations/{elsewhere['id']}/commands")
    ).json() == []
    await world.admin.client.post(f"/bots/{bot['id']}/deactivate")
    assert (await world.editor.client.get(f"/conversations/{channel['id']}/commands")).json() == []


# --- Invoking ---------------------------------------------------------------


async def test_unknown_commands_and_absent_bots_post_nothing(
    world: World, bot_client: AsyncClient, channel: dict
) -> None:
    unknown = await invoke(world.editor, channel, "/deplot staging")
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "command.unknown"
    assert unknown.json()["params"] == {"name": "deplot"}

    elsewhere = await create_channel(world.editor, world.general, "elsewhere")
    absent = await invoke(world.editor, elsewhere, "/deploy staging")
    assert absent.json()["code"] == "command.bot_not_member"
    assert (await history(world.editor, elsewhere))["items"] == []
    assert (await history(world.editor, channel))["items"] == []
    # A message starting with a slash is text.
    await post(world.editor, channel, "/deploy is the command")
    assert len((await history(world.editor, channel))["items"]) == 1
    # Bots do not invoke commands.
    refused = await bot_client.post(
        f"/conversations/{channel['id']}/commands", json={"text": "/deploy"}
    )
    assert refused.json()["code"] == "bot.not_allowed"


async def test_the_bot_answers_the_invoker_alone_and_nothing_is_stored(
    api: Api,
    world: World,
    bot: dict,
    bot_client: AsyncClient,
    channel: dict,
    peer: Actor,
    streams: Streams,
    db: AsyncSession,
) -> None:
    _, token = await bot_token(api, world.admin, bot)
    robot = await bot_stream(streams, token)
    editor = await streams.connect(world.editor)
    other = await streams.connect(peer)

    invoked = await invoke(world.editor, channel, "/Deploy  staging --fast")
    assert invoked.status_code == 202, invoked.text
    assert invoked.json()["bot"]["id"] == bot["id"]
    event = (await robot.expect("command.invoked"))["data"]
    assert event["command"] == "deploy"
    assert event["arguments"] == "staging --fast"
    assert event["user_id"] == str(world.editor.id)
    assert event["conversation_id"] == channel["id"]

    answer = await bot_client.post(
        "/commands/responses",
        json={"handle": event["response_handle"], "body": "zebra-secret-answer"},
    )
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"visibility": "ephemeral", "message": None}
    shown = (await editor.expect("message.ephemeral"))["data"]
    assert shown["body"] == "zebra-secret-answer"
    assert shown["bot"]["id"] == bot["id"]

    # The other member never receives it.
    await post(world.editor, channel, "marker")
    frames = await other.until("message.created")
    assert "message.ephemeral" not in [frame["type"] for frame in frames]
    # Nowhere stored: history, the replay log, search, memory.
    assert [m["body"] for m in (await history(world.editor, channel))["items"]] == ["marker"]
    stored = await db.scalar(
        select(func.count())
        .select_from(RealtimeEvent)
        .where(cast(RealtimeEvent.payload, Text).contains("zebra-secret-answer"))
    )
    assert stored == 0
    found = await world.editor.client.get(
        f"/workspaces/{world.acme}/messages/search", params={"q": "zebra"}
    )
    assert found.json()["items"] == []
    await tasks.sync_memory.func(conversation_id=channel["id"])
    assert "zebra" not in str(await search(world.editor.client, "zebra"))
    items = await db.scalars(select(MemoryItem.body))
    assert not any("zebra" in body for body in items)
    # Answered: the handle is not replayed to a resuming bot.
    assert await db.scalar(select(func.count()).where(RealtimeEvent.type == "command.invoked")) == 0


async def test_a_handle_is_used_once_by_its_own_bot_before_it_expires(
    api: Api, world: World, bot: dict, bot_client: AsyncClient, channel: dict, db: AsyncSession
) -> None:
    other = await install_bot(world.admin, world.acme, "Other bot")
    other_client, _ = await bot_token(api, world.admin, other)
    await add_bot(world.editor, channel, other)

    async def handle() -> str:
        await invoke(world.editor, channel, "/deploy")
        event = await db.scalar(
            select(RealtimeEvent.payload)
            .where(RealtimeEvent.type == "command.invoked")
            .order_by(RealtimeEvent.seq.desc())
            .limit(1)
        )
        await db.rollback()
        return event["response_handle"]

    first = await handle()
    stolen = await other_client.post("/commands/responses", json={"handle": first, "body": "hi"})
    assert stolen.json()["code"] == "command.handle_invalid"
    person = await world.editor.client.post(
        "/commands/responses", json={"handle": first, "body": "hi"}
    )
    assert person.json()["code"] == "command.handle_invalid"
    ok = await bot_client.post("/commands/responses", json={"handle": first, "body": "hi"})
    assert ok.status_code == 200
    again = await bot_client.post("/commands/responses", json={"handle": first, "body": "hi"})
    assert again.json()["code"] == "command.handle_used"

    late = await handle()
    await db.execute(
        update(CommandInvocation).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    expired = await bot_client.post("/commands/responses", json={"handle": late, "body": "hi"})
    assert expired.json()["code"] == "command.handle_invalid"

    removed = await handle()
    await world.editor.client.delete(f"/conversations/{channel['id']}/bots/{bot['id']}")
    gone = await bot_client.post("/commands/responses", json={"handle": removed, "body": "hi"})
    assert gone.json()["code"] == "command.handle_invalid"


async def test_the_bot_can_answer_in_the_thread_of_the_command(
    world: World, bot: dict, bot_client: AsyncClient, channel: dict, db: AsyncSession
) -> None:
    root = await post(world.editor, channel, "release thread")
    invoked = await invoke(world.editor, channel, "/deploy prod", thread_root_id=root["id"])
    assert invoked.status_code == 202
    payload = await db.scalar(
        select(RealtimeEvent.payload).where(RealtimeEvent.type == "command.invoked")
    )
    assert payload["thread_root_id"] == root["id"]
    answer = await bot_client.post(
        "/commands/responses",
        json={
            "handle": payload["response_handle"],
            "body": "Deploying prod",
            "visibility": "conversation",
        },
    )
    message = answer.json()["message"]
    assert message["thread_root_id"] == root["id"]
    assert message["author_kind"] == "bot"
    assert message["author_id"] == bot["user_id"]
    bad_thread = await invoke(world.editor, channel, "/deploy", thread_root_id=str(uuid.uuid4()))
    assert bad_thread.json()["code"] == "message.thread_not_found"
