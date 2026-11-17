"""Guests next to bots, webhooks, commands and the assistant: a guest uses what a member who
can post uses, manages none of it, and bounds what the assistant may say where they read."""

import ipaddress
import json
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import net
from syna.ask import service as ask
from syna.memory.access import readable_items
from syna.memory.models import MemoryItem
from syna.messaging import assistant
from syna.messaging.integration_models import BotDelivery
from syna.permissions import Principal

from .ask_support import install_models
from .bot_support import add_bot, bot_token, install_bot
from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, open_direct, post
from .search_support import note, run_jobs
from .test_guests import invite_guest
from .test_messaging_assistant import ASK, answer_all

SECRET = "the launch moves to the ninth of March"


@pytest.fixture
async def channel(world: World) -> dict:
    return await create_channel(world.editor, world.general, "partners", level_rank=0)


@pytest.fixture
async def guest(api: Api, world: World, channel: dict) -> Actor:
    return await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)


@pytest.fixture
async def bot(api: Api, world: World, channel: dict) -> dict:
    bot = await install_bot(world.admin, world.acme)
    client, _ = await bot_token(api, world.admin, bot)
    registered = await client.put("/bots/me/commands", json=[{"name": "deploy"}])
    assert registered.status_code == 200, registered.text
    assert (await add_bot(world.editor, channel, bot)).status_code == 200
    return bot


async def test_a_guest_uses_commands_where_they_post(
    world: World, channel: dict, guest: Actor, bot: dict
) -> None:
    listed = await guest.client.get(f"/conversations/{channel['id']}/commands")
    assert [c["name"] for c in listed.json()] == ["deploy"]
    invoked = await guest.client.post(
        f"/conversations/{channel['id']}/commands", json={"text": "/deploy staging"}
    )
    assert invoked.status_code == 202, invoked.text
    assert invoked.json()["command"] == "deploy"
    bots = await guest.client.get(f"/conversations/{channel['id']}/bots")
    assert [b["id"] for b in bots.json()] == [bot["id"]]


async def test_a_guest_who_is_a_member_elsewhere_adds_no_bot_and_creates_no_webhook(
    api: Api, world: World, channel: dict, bot: dict
) -> None:
    invited = await world.owner.client.post(
        f"/workspaces/{world.acme}/guests",
        json={"emails": [world.outsider.email], "conversation_ids": [channel["id"]]},
    )
    token = invited.json()["invites"][0]["token"]
    accepted = await world.outsider.client.post(f"/auth/invites/{token}/accept", json={})
    assert accepted.status_code == 200, accepted.text
    other = await install_bot(world.admin, world.acme, "Other bot")
    # Past the gate (a member somewhere), refused by the rules of the channel.
    added = await world.outsider.client.put(f"/conversations/{channel['id']}/bots/{other['id']}")
    assert added.status_code in (403, 404), added.text
    removed = await world.outsider.client.delete(f"/conversations/{channel['id']}/bots/{bot['id']}")
    assert removed.status_code in (403, 404), removed.text
    hook = await world.outsider.client.post(
        f"/conversations/{channel['id']}/webhooks", json={"name": "CI", "auth": "header"}
    )
    assert hook.status_code in (403, 404), hook.text
    assert (await world.outsider.client.get(f"/bots/{bot['id']}")).status_code in (403, 404)


async def test_events_to_a_bot_about_a_guest_carry_what_a_member_sees(
    world: World,
    channel: dict,
    bot: dict,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    api: Api,
) -> None:
    async def resolve(host: str, port: int) -> list:
        return [ipaddress.ip_address("93.184.215.14")]

    monkeypatch.setattr(net, "_resolve", resolve)
    configured = await world.admin.client.put(
        f"/bots/{bot['id']}/events", json={"url": "https://bot.example.com/events"}
    )
    assert configured.status_code == 200, configured.text
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    await post(guest, channel, "hello from the partner")
    await guest.client.post(f"/conversations/{channel['id']}/commands", json={"text": "/deploy"})
    payloads = [
        row.payload
        for row in await db.scalars(
            select(BotDelivery).where(BotDelivery.bot_id == uuid.UUID(bot["id"]))
        )
    ]
    await db.commit()
    types = [payload["type"] for payload in payloads]
    assert {"membership.added", "message.created", "command.invoked"} <= set(types)
    text = json.dumps(payloads)
    assert str(guest.id) in text
    for hidden in (guest.email, "partner.example.com", '"guest"', "clearance"):
        assert hidden not in text, hidden
    [added] = [p["data"] for p in payloads if p["type"] == "membership.added"]
    assert set(added) == {"conversation_id", "user_id", "is_manager", "conversation"}


class EveryReader:
    """Answers from an item only when every principal can read it, as the engine must."""

    def __init__(self, item_id: uuid.UUID) -> None:
        self.item_id = item_id
        self.readers: list[set[uuid.UUID]] = []

    async def __call__(
        self,
        session,
        principals: list[Principal],
        question: str,
        *,
        workspace_id,
        audience_id,
        level_rank,
    ) -> dict:
        self.readers.append({principal.user_id for principal in principals})
        for principal in principals:
            found = await session.scalar(
                readable_items(principal, workspace_id=workspace_id)
                .with_only_columns(MemoryItem.id)
                .where(MemoryItem.id == self.item_id)
            )
            if found is None:
                return {"outcome": "not_covered", "text": "", "sources": []}
        return {
            "outcome": "answered",
            "text": f"{SECRET} [1]",
            "sources": [{"number": 1, "item_id": self.item_id}],
        }


async def test_the_engine_covers_nothing_for_readers_that_include_a_guest(
    world: World, guest: Actor, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real engine behind ``@Syna``: a guest reads no project, so nothing is common."""
    fake = install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    workspace_id = uuid.UUID(world.acme)
    question = "When does the launch move?"

    alone = await ask.answer_shared(
        db, [world.editor.principal], question, workspace_id=workspace_id
    )
    asked = len(fake.calls())
    with_guest = await ask.answer_shared(
        db,
        [world.editor.principal, Principal(user_id=guest.id)],
        question,
        workspace_id=workspace_id,
    )

    assert alone.outcome == "answered"
    assert with_guest.outcome == "not_covered"
    assert not with_guest.sources
    assert not any(SECRET in prompt for prompt in fake.prompts()[asked:])


async def test_no_memory_text_reaches_a_channel_with_a_guest(
    api: Api, world: World, channel: dict, db: AsyncSession
) -> None:
    item = await note(db, world.editor, world.general, "Launch", SECRET, level_rank=0)
    await db.refresh(item)
    item_id = item.id
    await db.commit()
    responder = EveryReader(item_id)
    previous = assistant.register_responder(responder)
    assistant.person_limiter.clear()
    assistant.conversation_limiter.clear()
    try:
        # Without the guest, every reader can open the item: it is cited.
        before = await post(world.editor, channel, ASK)
        await answer_all(db)
        guest = await invite_guest(
            api, world.owner, world.acme, "gina@partner.example.com", channel
        )
        after = await post(world.editor, channel, ASK)
        await answer_all(db)
    finally:
        assistant.register_responder(previous)
    replies = {}
    for question in (before, after):
        thread = await world.editor.client.get(f"/messages/{question['id']}/thread")
        [reply] = thread.json()["replies"]
        replies[question["id"]] = reply["body"]
    assert SECRET in replies[before["id"]]
    assert guest.id in responder.readers[1]
    assert SECRET not in replies[after["id"]]
    assert str(item_id) not in replies[after["id"]]
    assert replies[after["id"]] == assistant.REPLIES["not_covered"]


async def test_tokens_add_no_bot_or_guest_to_a_private_audience(api: Api, world: World) -> None:
    """Granting a private channel or a direct conversation to someone takes a browser
    session, as adding a member does."""
    private = await create_channel(
        world.editor, world.general, "inner", is_private=True, level_rank=0
    )
    public = await create_channel(world.editor, world.general, "open", level_rank=0)
    direct = await open_direct(world.editor, world.acme, world.viewer)
    bot = await install_bot(world.admin, world.acme)
    editor, _ = await api.token(world.editor, include_conversations=True)
    for conversation in (private, direct):
        refused = await editor.put(f"/conversations/{conversation['id']}/bots/{bot['id']}")
        assert refused.json()["code"] == "auth.session_required", conversation["id"]
    assert (await editor.put(f"/conversations/{public['id']}/bots/{bot['id']}")).is_success
    assert (await add_bot(world.editor, private, bot)).status_code == 200

    assert (await add_member(world.editor, private, world.admin)).status_code == 200
    admin, _ = await api.token(world.admin, include_conversations=True)
    body = {"emails": ["gina@partner.example.com"]}
    refused = await admin.post(
        f"/workspaces/{world.acme}/guests", json={**body, "conversation_ids": [private["id"]]}
    )
    assert refused.json()["code"] == "auth.session_required"
    # A public channel too: a guest invitation is always a grant to someone outside.
    public_invite = await admin.post(
        f"/workspaces/{world.acme}/guests", json={**body, "conversation_ids": [public["id"]]}
    )
    assert public_invite.json()["code"] == "auth.session_required"
