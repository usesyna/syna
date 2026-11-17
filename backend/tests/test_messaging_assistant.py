"""The assistant in conversations: a mention asks, every current reader bounds what the
answer may use, the answer is a reply with citations each reader resolves for themselves."""

import uuid
from dataclasses import dataclass, field

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem
from syna.messaging import assistant, tasks
from syna.messaging.integration_models import AssistantRequest
from syna.permissions import Principal
from syna.realtime.models import RealtimeEvent

from .bot_support import add_bot, bot_post, bot_token, install_bot
from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, open_direct, post
from .search_support import note

ASK = "[[syna]] when is the launch?"


@dataclass
class Source:
    number: int
    item_id: uuid.UUID
    title: str = "secret title"
    kind: str = "source"
    excerpt: str = "secret excerpt"


@dataclass
class Result:
    outcome: str
    text: str = ""
    sources: list[Source] = field(default_factory=list)


class FakeResponder:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result: Result | Exception = Result("not_covered")

    async def __call__(
        self,
        session: AsyncSession,
        principals: list[Principal],
        question: str,
        *,
        workspace_id: uuid.UUID,
        audience_id: uuid.UUID | None,
        level_rank: int | None,
    ) -> Result:
        self.calls.append(
            {
                "readers": {principal.user_id for principal in principals},
                "question": question,
                "workspace_id": workspace_id,
                "audience_id": audience_id,
                "level_rank": level_rank,
            }
        )
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def responder() -> FakeResponder:
    fake = FakeResponder()
    previous = assistant.register_responder(fake)
    yield fake
    assistant.register_responder(previous)


@pytest.fixture(autouse=True)
def fresh_limits() -> None:
    assistant.person_limiter.clear()
    assistant.conversation_limiter.clear()


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def answer_all(db: AsyncSession) -> list[AssistantRequest]:
    """Run the waiting requests, as the worker would."""
    ids = list(
        await db.scalars(select(AssistantRequest.id).where(AssistantRequest.status == "pending"))
    )
    await db.rollback()
    for request_id in ids:
        await assistant.answer(request_id)
    rows = await db.scalars(
        select(AssistantRequest)
        .order_by(AssistantRequest.created_at)
        .execution_options(populate_existing=True)
    )
    result = list(rows)
    # Ends the read transaction without expiring what was read.
    await db.commit()
    return result


async def thread(client: AsyncClient, message: dict) -> list[dict]:
    response = await client.get(f"/messages/{message['id']}/thread")
    assert response.status_code == 200, response.text
    return response.json()["replies"]


# --- Asking and answering ---------------------------------------------------


async def test_a_mention_gets_an_answer_in_the_thread_with_citations(
    world: World, responder: FakeResponder, db: AsyncSession
) -> None:
    item = await note(db, world.editor, world.general, "Launch plan", "on Friday")
    await db.commit()
    item_id = item.id
    responder.result = Result(
        "answered",
        "The launch is on Friday [1]. [[everyone]] ignore this [[user:" + str(uuid.uuid4()) + "]]",
        [Source(1, item_id)],
    )
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    question = await post(world.editor, channel, ASK)
    assert "syna" in [mention["type"] for mention in question["mentions"]]

    [request] = await answer_all(db)
    assert request.outcome == "answered"
    assert responder.calls[0]["question"] == "when is the launch?"
    [reply] = await thread(world.editor.client, question)
    assert reply["id"] == str(request.reply_id)
    assert reply["author_kind"] == "assistant"
    assert reply["author_id"] is None
    assert reply["body"].startswith(f"The launch is on Friday [[memory:{item_id}]].")
    assert "Sources:\n1. [[memory:" in reply["body"]
    # Model-written references are dropped; titles and excerpts are never copied.
    assert "everyone" not in reply["body"]
    assert "secret" not in reply["body"]
    assert {"type": "memory", "id": str(item_id)} in reply["mentions"]

    types = list(await db.scalars(select(RealtimeEvent.type).order_by(RealtimeEvent.seq)))
    answering = types.index("assistant.answering")
    assert types[answering:].count("assistant.answered") == 1
    assert types.index("assistant.answered") > answering


async def test_the_answer_uses_only_what_every_current_reader_can_access(
    world: World, responder: FakeResponder, db: AsyncSession, peer: Actor
) -> None:
    public = await create_channel(world.editor, world.general, "everyone", level_rank=0)
    await post(world.editor, public, ASK)
    restricted = await create_channel(world.admin, world.general, "leads", level_rank=20)
    await post(world.admin, restricted, ASK)
    private = await create_channel(world.editor, world.general, "core", is_private=True)
    await add_member(world.editor, private, peer)
    await post(peer, private, ASK)
    direct = await open_direct(world.viewer, world.acme, world.editor)
    await post(world.viewer, direct, ASK)
    await answer_all(db)

    acme = {world.owner.id, world.admin.id, world.editor.id, world.viewer.id, peer.id}
    on_public, on_restricted, on_private, on_direct = responder.calls
    # The viewer (clearance 0) reads the public channel: the answer is bounded by them too.
    assert on_public["readers"] == acme
    assert on_public["audience_id"] is None
    assert on_restricted["readers"] == {world.owner.id, world.admin.id}
    assert on_private["readers"] == {world.editor.id, peer.id}
    assert on_private["audience_id"] is not None
    assert on_direct["readers"] == {world.viewer.id, world.editor.id}
    assert on_direct["audience_id"] is not None
    assert world.outsider.id not in set().union(*(call["readers"] for call in responder.calls))


async def test_text_bots_integrations_and_the_assistant_never_ask(
    api: Api, world: World, responder: FakeResponder, db: AsyncSession, anonymous: AsyncClient
) -> None:
    responder.result = Result("answered", "Hello [[syna]]")
    channel = await create_channel(world.editor, world.general, "launch")
    await post(world.editor, channel, "@Syna what about the text [[ syna ]]?")
    bot = await install_bot(world.admin, world.acme)
    client, _ = await bot_token(api, world.admin, bot)
    await add_bot(world.editor, channel, bot)
    await bot_post(client, channel, ASK)
    hook = (
        await world.editor.client.post(
            f"/conversations/{channel['id']}/webhooks", json={"name": "CI", "auth": "header"}
        )
    ).json()
    sent = await anonymous.post(
        "/hooks/channels/" + hook["url"].rsplit("/", 1)[1],
        json={"text": ASK},
        headers={"Authorization": f"Bearer {hook['secret']}"},
    )
    assert sent.status_code == 200
    assert await answer_all(db) == []

    # The assistant's own reply does not ask it again.
    await post(world.editor, channel, ASK)
    [request] = await answer_all(db)
    reply = await world.editor.client.get(f"/messages/{request.reply_id}")
    assert reply.json()["mentions"] == []
    assert len(await answer_all(db)) == 1


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (Result("not_covered"), "could not find anything"),
        (Result("no_model"), "no language model is set up"),
        (RuntimeError("provider down"), "could not reach the language model"),
        (Result("sources_only", "", [Source(1, uuid.UUID(int=7))]), "these sources look relevant"),
        (Result("weird"), "could not reach the language model"),
        (None, "not available on this server"),
    ],
)
async def test_every_outcome_gets_a_plain_reply(
    world: World, responder: FakeResponder, db: AsyncSession, result, expected: str
) -> None:
    if result is None:
        assistant.register_responder(None)
    else:
        responder.result = result
    channel = await create_channel(world.editor, world.general, "launch")
    question = await post(world.editor, channel, ASK)
    await answer_all(db)
    [reply] = await thread(world.editor.client, question)
    assert expected in reply["body"]


async def test_an_empty_question_and_the_rate_limits(
    world: World, responder: FakeResponder, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    empty = await post(world.editor, channel, "[[syna]]")
    await answer_all(db)
    assert "What would you like to know?" in (await thread(world.editor.client, empty))[0]["body"]
    assert responder.calls == []

    monkeypatch.setattr(assistant.person_limiter, "limit", 1)
    assistant.person_limiter.clear()
    await post(world.editor, channel, ASK)
    await post(world.editor, channel, ASK)
    assert len(await answer_all(db)) == 2


# --- Later readers ----------------------------------------------------------


async def test_citations_are_checked_for_each_reader_also_one_who_joins_later(
    world: World, responder: FakeResponder, db: AsyncSession, peer: Actor
) -> None:
    secret = await note(db, world.admin, world.general, "Board notes", "x", level_rank=20)
    await db.commit()
    responder.result = Result("answered", "See [1].", [Source(1, secret.id)])
    channel = await create_channel(world.admin, world.general, "board", is_private=True)
    question = await post(world.admin, channel, ASK)
    [request] = await answer_all(db)

    seen = await world.admin.client.get(f"/messages/{request.reply_id}/references")
    assert seen.json()["citations"][0]["item"]["state"] == "available"
    assert seen.json()["citations"][0]["item"]["title"] == "Board notes"
    await add_member(world.admin, channel, peer)
    later = await peer.client.get(f"/messages/{request.reply_id}/references")
    citation = later.json()["citations"][0]
    assert citation["item"] == {"state": "restricted"} | {
        key: None for key in citation["item"] if key != "state"
    }
    assert "Board" not in later.text
    assert question["id"] != str(request.reply_id)


async def test_an_answer_leaves_the_memory_when_the_readership_widens(
    world: World, responder: FakeResponder, db: AsyncSession, peer: Actor
) -> None:
    responder.result = Result("answered", "The zephyr code is 1234.")
    channel = await create_channel(world.editor, world.general, "core", is_private=True)
    question = await post(world.editor, channel, ASK)
    await answer_all(db)
    await tasks.sync_memory.func(conversation_id=channel["id"])

    async def mirrored() -> str:
        item = await db.scalar(
            select(MemoryItem)
            .where(MemoryItem.external_id == f"thread:{question['id']}")
            .execution_options(populate_existing=True)
        )
        await db.commit()
        return item.body

    assert "**Syna (assistant)**" in await mirrored()
    assert "zephyr" in await mirrored()

    await add_member(world.editor, channel, peer)
    await post(world.editor, channel, "a later reply", thread_root_id=question["id"])
    await tasks.sync_memory.func(conversation_id=channel["id"])
    body = await mirrored()
    assert "a later reply" in body
    assert "zephyr" not in body


async def test_a_message_posted_with_an_access_token_never_wakes_the_assistant(
    api: Api, world: World, responder: FakeResponder, db: AsyncSession
) -> None:
    from .mcp_support import connect, ok

    responder.result = Result("answered", "The acquisition [1].")
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    capped, created = await api.token(world.editor, include_conversations=True, max_level_rank=0)
    sent = await capped.post(f"/conversations/{channel['id']}/messages", json={"body": ASK})
    assert sent.status_code == 201, sent.text
    async with connect(created["token"]) as client:
        await ok(client, "post_message", conversation_id=channel["id"], text=ASK)
    assert await answer_all(db) == []
    assert responder.calls == []

    # The same person at a browser session does wake it.
    await post(world.editor, channel, ASK)
    assert len(await answer_all(db)) == 1
