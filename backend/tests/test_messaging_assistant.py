"""The assistant in conversations: a mention asks, every current reader bounds what the
answer may use, the answer is a reply with citations each reader resolves for themselves."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import engine
from syna.memory.models import MemoryItem
from syna.messaging import assistant, tasks
from syna.messaging.integration_models import AssistantRequest
from syna.notifications.service import list_notifications
from syna.permissions import Principal
from syna.realtime.models import RealtimeEvent

from .automation_support import install_model, only_defaults, run_due
from .bot_support import add_bot, bot_post, bot_token, install_bot
from .conftest import BACKEND_DIR, Actor, Api, World
from .messaging import add_member, create_channel, open_direct, post
from .search_support import note
from .test_pages import create, write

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
    level_rank: int | None = None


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
    item = await note(db, world.editor, world.general, "Launch plan", "on Friday", level_rank=0)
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


async def test_upgraded_replies_require_provable_historical_mirror_inputs(
    world: World, api: Api, responder: FakeResponder, db: AsyncSession, monkeypatch
) -> None:
    install_model(monkeypatch)
    await only_defaults(world.acme)
    project = await api.create_project(world.owner, world.acme, "Vendors")
    source = await note(db, world.owner, project["id"], "Contract", "vendor risk", level_rank=0)
    source_id = source.id
    page = await create(world.owner, world.general, "Risks", level_rank=0)
    await write(world.owner, page, "Risk register.")
    block = await world.owner.client.post(
        f"/pages/{page['id']}/living-blocks",
        json={"instruction": "vendor risk", "trigger": {"type": "manual"}},
    )
    assert block.is_success, block.text
    await run_due()
    await run_due()
    # A synchronous mirror refresh gives the historical generation a matching timestamp.
    renamed = await world.owner.client.patch(f"/pages/{page['id']}", json={"title": "Risk log"})
    assert renamed.is_success, renamed.text
    mirror_id = await db.scalar(select(MemoryItem.id).where(MemoryItem.external_id == page["id"]))
    assert mirror_id is not None
    assert (await world.owner.client.get(f"/memory/items/{mirror_id}")).is_success
    responder.result = Result("answered", "Historical risk statement.", [Source(1, mirror_id)])
    channel = await create_channel(world.owner, world.general, "risks", level_rank=0)
    older = await post(world.owner, channel, ASK)
    current = await post(world.owner, channel, ASK)
    requests = await answer_all(db)
    for request in requests:
        assert request.item_ids == [mirror_id]
    await db.execute(
        update(AssistantRequest)
        .where(AssistantRequest.message_id == uuid.UUID(older["id"]))
        .values(created_at=datetime.now(UTC) - timedelta(days=1))
    )
    await db.commit()

    script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))
    revision = script.get_revision("b85f571b1a78")
    assert revision is not None
    async with engine.begin() as connection:

        def upgrade(conn):
            with Operations.context(MigrationContext.configure(conn)):
                revision.module.upgrade()

        await connection.run_sync(upgrade)

    [hidden] = await thread(world.owner.client, older)
    assert (hidden["withheld"], hidden["body"], hidden["mentions"]) == (True, "", [])
    [visible] = await thread(world.owner.client, current)
    assert "Historical risk statement." in visible["body"]
    endpoint = f"/trash/project/{project['id']}"
    assert (await world.owner.client.post(endpoint, json={"name": project["name"]})).is_success
    [now_hidden] = await thread(world.owner.client, current)
    assert now_hidden["withheld"]
    frozen = await db.scalar(
        select(AssistantRequest.item_ids).where(
            AssistantRequest.message_id == uuid.UUID(current["id"])
        )
    )
    assert set(frozen) == {mirror_id, source_id}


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
    # The sources alone: an answer itself is withheld from such a reader (below).
    responder.result = Result("sources_only", "", [Source(1, secret.id)])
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


async def test_answers_of_the_assistant_are_never_in_the_memory(
    world: World, responder: FakeResponder, db: AsyncSession
) -> None:
    responder.result = Result("answered", "The zephyr code is 1234.")
    channel = await create_channel(world.editor, world.general, "core", is_private=True)
    question = await post(world.editor, channel, "[[syna]] what is the falcon code?")
    direct = await open_direct(world.editor, world.acme, world.viewer)
    asked = await post(world.editor, direct, "[[syna]] and the falcon code here?")
    await answer_all(db)
    for conversation in (channel, direct):
        await tasks.sync_memory.func(conversation_id=conversation["id"])

    bodies = []
    for message in (question, asked):
        item = await db.scalar(
            select(MemoryItem).where(MemoryItem.external_id == f"thread:{message['id']}")
        )
        bodies.append(item.body)
    await db.commit()
    for body in bodies:
        # The question stays, as what its person wrote; the answer is not mirrored.
        assert "falcon code" in body
        assert "zephyr" not in body
        assert "Syna (assistant)" not in body


async def test_a_migration_rewrites_mirrors_holding_an_answer(
    world: World, responder: FakeResponder, db: AsyncSession
) -> None:
    from sqlalchemy import update

    from syna.messaging.models import Conversation

    from .migration_support import run_migration

    responder.result = Result("answered", "The zephyr code is 1234.")
    channel = await create_channel(world.editor, world.general, "core", is_private=True)
    question = await post(world.editor, channel, "[[syna]] what is the falcon code?")
    await answer_all(db)
    await tasks.sync_memory.func(conversation_id=channel["id"])
    # A mirror written before answers were left out of the memory.
    external_id = f"thread:{question['id']}"
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.external_id == external_id)
        .values(body=MemoryItem.body + "\n\n**Syna (assistant)**: The zephyr code is 1234.")
    )
    await db.commit()

    await run_migration("91df871d6274")
    marked = await db.scalar(
        select(Conversation.memory_rebuild_requested_at).where(Conversation.id == channel["id"])
    )
    await db.commit()
    assert marked is not None
    await tasks.sync_memory.func(conversation_id=channel["id"])
    body = await db.scalar(select(MemoryItem.body).where(MemoryItem.external_id == external_id))
    await db.commit()
    assert "falcon code" in body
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


# --- Answers whose sources a reader cannot read -------------------------------


def is_withheld(message: dict) -> bool:
    withheld = message["withheld"] is True and message["withheld_reason"] == "sources_unavailable"
    return withheld and message["body"] == "" and message["mentions"] == []


async def test_an_answer_is_withheld_from_a_reader_who_cannot_read_every_source(
    api: Api, world: World, responder: FakeResponder, db: AsyncSession, peer: Actor
) -> None:
    from .mcp_support import connect, ok

    secret_id = (await note(db, world.admin, world.general, "Board notes", "x", level_rank=20)).id
    await db.commit()
    responder.result = Result("answered", "The board meets on Tuesday [1].", [Source(1, secret_id)])
    channel = await create_channel(world.admin, world.general, "board", is_private=True)
    question = await post(world.admin, channel, ASK)
    [request] = await answer_all(db)
    assert request.outcome == "answered"
    assert request.item_ids == [secret_id]
    answer_id = str(request.reply_id)
    assert (await world.admin.client.put(f"/messages/{answer_id}/pin")).status_code == 200
    await add_member(world.admin, channel, peer)
    assert (await peer.client.put(f"/messages/{answer_id}/saved")).status_code == 204

    # The asker reads every source: the answer.
    [seen] = await thread(world.admin.client, question)
    assert "Tuesday" in seen["body"]
    assert seen["withheld"] is False
    # The new member (clearance 10) cannot: the message is there, its text is not.
    [replied] = await thread(peer.client, question)
    assert is_withheld(replied)
    assert replied["author_kind"] == "assistant"
    single = (await peer.client.get(f"/messages/{answer_id}")).json()
    assert is_withheld(single)
    history = (await peer.client.get(f"/conversations/{channel['id']}/messages")).json()
    assert all(is_withheld(m) for m in history["items"] if m["author_kind"] == "assistant")
    [pinned] = (await peer.client.get(f"/conversations/{channel['id']}/pins")).json()
    assert is_withheld(pinned)
    [saved] = (await peer.client.get(f"/workspaces/{world.acme}/saved-messages")).json()
    assert is_withheld(saved["message"])
    found = await peer.client.get(
        f"/workspaces/{world.acme}/messages/search", params={"q": "tuesday"}
    )
    assert found.json()["items"] == []
    references = (await peer.client.get(f"/messages/{answer_id}/references")).json()
    assert references["citations"] == []
    batch = await peer.client.post("/message-references", json={"message_ids": [answer_id]})
    assert batch.json()["references"] == []
    _, created = await api.token(peer, include_conversations=True)
    async with connect(created["token"]) as client:
        read = await ok(client, "read_thread", message_id=question["id"])
    assert "Tuesday" not in read.dump()
    assert read.data["replies"][0]["withheld"] is True
    for response in (single, history, pinned, saved, found.json(), references):
        assert "Tuesday" not in str(response)

    # Once the source is in the trash, the asker no longer reads the answer either.
    assert (await world.admin.client.delete(f"/memory/items/{secret_id}")).status_code == 204
    assert await thread(world.admin.client, question) == []
    notified = (await world.admin.client.get("/notifications")).json()["items"]
    assert "Tuesday" not in str(notified)


async def test_an_answer_is_checked_again_right_before_it_is_posted(
    world: World, responder: FakeResponder, db: AsyncSession
) -> None:
    from sqlalchemy import update

    secret_id = (await note(db, world.admin, world.general, "Board notes", "x", level_rank=20)).id
    await db.commit()
    responder.result = Result("answered", "The board meets on Tuesday [1].", [Source(1, secret_id)])
    original = responder.__call__

    async def trashing(session: AsyncSession, *args, **kwargs) -> Result:
        result = await original(session, *args, **kwargs)
        # Meanwhile, the source is raised above the clearance of the only reader.
        await session.execute(
            update(MemoryItem).where(MemoryItem.id == secret_id).values(level_rank=30)
        )
        return result

    previous = assistant.register_responder(trashing)
    try:
        channel = await create_channel(world.admin, world.general, "board", is_private=True)
        question = await post(world.admin, channel, ASK)
        [request] = await answer_all(db)
    finally:
        assistant.register_responder(previous)
    assert request.outcome == "sources_changed"
    [reply] = await thread(world.admin.client, question)
    assert reply["body"] == assistant.REPLIES["sources_changed"]
    assert "Tuesday" not in str(await db.scalars(select(RealtimeEvent.payload)))


async def test_lowering_an_input_preserves_the_answer_notification_level(
    world: World, responder: FakeResponder, db: AsyncSession
) -> None:
    item_id = (await note(db, world.editor, world.general, "Schedule", "Friday", level_rank=10)).id
    await db.commit()
    responder.result = Result("answered", "On Friday [1].", [Source(1, item_id)], level_rank=10)
    channel = await create_channel(
        world.editor, world.general, "schedule", is_private=True, level_rank=0
    )
    await post(world.editor, channel, ASK)
    [request] = await answer_all(db)
    assert request.level_rank == 10
    response = await world.editor.client.put(
        f"/memory/items/{item_id}/level", json={"level_rank": 0, "lowering": True}
    )
    assert response.status_code == 200, response.text
    notices = await list_notifications(
        db,
        world.editor.principal,
        workspace_id=uuid.UUID(world.acme),
        unread_only=False,
        before=None,
        limit=10,
    )
    [notice] = notices.items
    assert notice.target.id == request.reply_id
    assert "On Friday" in notice.excerpt
    assert notice.level_rank == 10


async def test_unread_badge_drops_a_reply_when_one_source_becomes_unreadable(world, responder, db):
    secret = await note(db, world.owner, world.general, "Schedule", "Dates", level_rank=0)
    await db.commit()
    responder.result = Result("answered", "On Tuesday [1].", [Source(1, secret.id)])
    channel = await create_channel(world.editor, world.general, "schedule", level_rank=0)
    await post(world.editor, channel, ASK)
    [request] = await answer_all(db)
    assert request.outcome == "answered"

    async def counts():
        return (await world.editor.client.get("/notifications/counts")).json()

    assert (await counts())["total"] == 1
    secret.level_rank = 20
    await db.commit()
    assert await counts() == {"total": 0, "workspaces": []}
    assert (await world.editor.client.get("/me/inbox")).json()["notices"] == []


async def test_question_stays_pending_until_channel_project_is_restored(
    world: World, responder: FakeResponder, db: AsyncSession
) -> None:
    from sqlalchemy import text

    from .automation_support import waiting_jobs

    channel = await create_channel(world.editor, world.general, "launch")
    question = await post(world.editor, channel, ASK)
    path = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(path, json={"name": "General"})).is_success
    [request] = await answer_all(db)
    assert request.status == "pending"
    assert request.reply_id is None
    assert not responder.calls
    await db.execute(
        text("DELETE FROM procrastinate_jobs WHERE task_name='messaging.answer_mention'")
    )
    await db.commit()
    assert (await world.owner.client.post(f"{path}/restore")).is_success
    [job] = await waiting_jobs(assistant.ANSWER_TASK)
    assert job["args"]["request_id"] == str(request.id)
    await answer_all(db)
    assert len(responder.calls) == len(await thread(world.editor.client, question)) == 1
