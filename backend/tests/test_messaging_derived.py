"""Conversations in what is derived from the memory: rules, living pages, answers and
the agent server. Nothing made from a private channel or a direct conversation reaches
people who do not read it, and chatting does not make the model work."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from syna.automations.models import AutomationRun, RunStatus
from syna.db import SessionLocal
from syna.memory.models import MemoryItem
from syna.messaging import tasks

from .ask_support import FakeChat, install_models
from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    only_defaults,
    run_due,
    runs_of,
)
from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .messaging import add_member, create_channel, open_direct, post
from .search_support import run_jobs, search
from .test_automations_living import add_block, citations, content
from .test_pages import create

TOPIC = "vendor risk"
PUBLIC, PRIVATE, DIRECT = "kestrel", "heron", "osprey"
WORDS = {PUBLIC, PRIVATE, DIRECT}


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def mirror_now(*conversations: dict) -> None:
    """Run the job that new messages enqueue for a few seconds later."""
    for conversation in conversations:
        await tasks.sync_memory.func(conversation_id=conversation["id"])


async def item_ids(conversation: dict) -> set[str]:
    async with SessionLocal() as session:
        rows = await session.scalars(
            select(MemoryItem.id).where(MemoryItem.connection_id == uuid.UUID(conversation["id"]))
        )
        return {str(row) for row in rows}


@pytest.fixture
async def spaces(world: World, peer: Actor) -> dict[str, dict]:
    """A public channel, a private one and a direct conversation of the editor and the peer,
    each with a message on the same topic and a word of its own, mirrored."""
    public = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    await post(world.editor, public, f"{TOPIC}: the {PUBLIC} supplier is late")
    await post(world.editor, private, f"{TOPIC}: the {PRIVATE} supplier is leaving")
    await post(peer, direct, f"{TOPIC}: the {DIRECT} supplier doubled its price")
    await mirror_now(public, private, direct)
    return {"public": public, "private": private, "direct": direct}


# --- Cost: chatting does not make the model work --------------------------------


async def test_fifty_messages_start_no_default_rule_and_no_model_call(
    world: World, spaces: dict[str, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    model: FakeModel = install_model(monkeypatch)
    long_text = "We agreed to move the launch to the third of May. " * 40
    for number in range(50):
        await post(world.editor, spaces["public"], f"{number}: {long_text}")
    await mirror_now(*spaces.values())
    await run_due()

    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(AutomationRun)) == 0
    assert model.prompts == []


# --- Pages written by rules -----------------------------------------------------


async def test_a_living_block_never_carries_a_private_channel_or_a_direct_conversation(
    world: World, spaces: dict[str, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner of the rule reads all three conversations; the readers of the page do not."""
    model: FakeModel = install_model(monkeypatch)
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Risks")
    rule = await add_block(world.editor, page, TOPIC)
    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = " ".join(model.prompts)
    assert WORDS & set(sent.split()) == {PUBLIC}
    stored = await content(world.editor, page)
    assert citations(stored["content"]) == await item_ids(spaces["public"])
    assert not WORDS - {PUBLIC} & set(json.dumps(stored).split())


async def test_a_digest_never_carries_a_private_channel_or_a_direct_conversation(
    world: World, spaces: dict[str, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    model: FakeModel = install_model(monkeypatch)
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Weekly")
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "17:00"},
        action={"type": "digest", "page_id": page["id"]},
    )
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = " ".join(model.prompts)
    assert WORDS & set(sent.split()) == {PUBLIC}
    hidden = await item_ids(spaces["private"]) | await item_ids(spaces["direct"])
    assert not any(item_id in sent for item_id in hidden)
    cited = citations((await content(world.editor, page))["content"])
    assert await item_ids(spaces["public"]) <= cited
    assert not cited & hidden


# --- Answers and the agent server -----------------------------------------------


async def answered_with(fake: FakeChat, client: AsyncClient) -> set[str]:
    """The conversations whose text reached the model or the answer of a question."""
    since = len(fake.calls())
    response = await client.post("/ask", json={"question": f"What about the {TOPIC}?"})
    assert response.status_code == 200, response.text
    seen = " ".join(fake.prompts()[since:]) + json.dumps(response.json())
    return {word for word in WORDS if word in seen}


async def found_by(client: AsyncClient) -> set[str]:
    page = await search(client, TOPIC)
    return {word for word in WORDS if word in json.dumps(page)}


async def agent_reads(token: str, spaces: dict[str, dict]) -> set[str]:
    """The conversations an agent gets text of, with every tool that reads the memory."""
    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    received = ""
    async with connect(token) as client:
        received += (await ok(client, "search", query=TOPIC)).dump()
        received += (await ok(client, "ask", question=f"What about the {TOPIC}?")).dump()
        received += (await ok(client, "recent_changes", since=since)).dump()
        for conversation in spaces.values():
            for item_id in await item_ids(conversation):
                received += (await call(client, "get_memory_item", id=item_id)).dump()
                received += (await call(client, "find_related", id=item_id)).dump()
    return {word for word in WORDS if word in received}


async def test_answers_use_a_conversation_only_for_the_people_who_read_it(
    world: World, peer: Actor, spaces: dict[str, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch)
    await run_jobs()

    assert await answered_with(fake, world.editor.client) == WORDS
    assert await answered_with(fake, peer.client) == WORDS
    # A role opens nothing private: not for the admin, not for the owner.
    assert await answered_with(fake, world.admin.client) == {PUBLIC}
    assert await answered_with(fake, world.owner.client) == {PUBLIC}
    assert await answered_with(fake, world.viewer.client) == {PUBLIC}

    removed = await world.editor.client.delete(
        f"/conversations/{spaces['private']['id']}/members/{peer.id}"
    )
    assert removed.status_code == 204, removed.text
    assert await answered_with(fake, peer.client) == {PUBLIC, DIRECT}


@pytest.mark.parametrize(
    ("fields", "reached"),
    [
        # Without the option: nothing restricted to an audience.
        ({}, {PUBLIC}),
        ({"include_conversations": True}, {PUBLIC, PRIVATE, DIRECT}),
        # Limited to projects or capped at a level: never a direct conversation.
        ({"include_conversations": True, "project_ids": "general"}, {PUBLIC, PRIVATE}),
        ({"include_conversations": True, "max_level_rank": 10}, {PUBLIC, PRIVATE}),
    ],
)
async def test_tokens_reach_conversations_in_search_answers_and_tools_by_their_option(
    api: Api,
    world: World,
    spaces: dict[str, dict],
    monkeypatch: pytest.MonkeyPatch,
    fields: dict,
    reached: set[str],
) -> None:
    fake = install_models(monkeypatch)
    await run_jobs()
    if "project_ids" in fields:
        fields = {**fields, "project_ids": [world.general]}
    client, created = await api.token(world.editor, **fields)

    assert await found_by(client) == reached
    assert await answered_with(fake, client) == reached
    assert await agent_reads(created["token"], spaces) == reached
