"""A reply only moves a message from the item of its day to that of its thread: what was written
from the day stays, until a message is changed or fewer people may read it."""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations import gradual
from syna.automations.models import AutomationRule
from syna.comments.models import Comment, CommentThread
from syna.contradictions import service as contradictions
from syna.contradictions.models import FactContradiction, Relation, Resolution, Status
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import FactOrigin, MemoryItem
from syna.messaging import expunge
from syna.messaging.models import Conversation
from syna.pages import dependencies
from syna.permissions import Principal
from syna.search import service as search_service

from .ask_support import ask, install_models
from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    only_defaults,
    run_due,
    waiting_jobs,
)
from .conftest import World
from .database_support import add_property, create_database, create_row, get_row
from .messaging import add_member, create_channel, post
from .search_support import note, run_jobs, search
from .test_automations_living import add_block, citations, content
from .test_contradictions import listed
from .test_messaging_memory import items, mirror_now
from .test_pages import create as create_page
from .test_pages import write

SAID = "vendor risk: the kestrel supplier is late"
EVERYTHING = {"answer", "comment", "page block", "value", "fact", "living block"}


@dataclass
class Written:
    """What was made from the item of a day whose only message is ``said``."""

    world: World
    db: AsyncSession
    channel: dict
    said: dict
    item_id: uuid.UUID
    turn: dict
    page: dict
    comment_id: uuid.UUID
    row: dict
    fact_id: uuid.UUID
    model: FakeModel

    async def left(self) -> set[str]:
        """What of it is still there."""
        self.db.expire_all()
        owner = self.world.owner
        found = set()
        saved = await owner.client.get(f"/ask/conversations/{self.turn['conversation_id']}")
        assert saved.status_code == 200, saved.text
        if "kestrel" in (saved.json()["turns"][0]["answer"] or ""):
            found.add("answer")
        comment = await self.db.get(Comment, self.comment_id)
        if comment is not None and "kestrel" in json.dumps(comment.body):
            found.add("comment")
        if "late" in (await get_row(owner, self.row))["values"].values():
            found.add("value")
        if (await owner.client.get(f"/memory/items/{self.fact_id}")).is_success:
            found.add("fact")
        text = (await content(owner, self.page))["text"]
        if "on track" in text:
            found.add("living block")
        if "copied from the channel" in text:
            found.add("page block")
        return found

    async def reply(self) -> dict:
        said = await post(
            self.world.viewer, self.channel, "On Friday, then", thread_root_id=self.said["id"]
        )
        await mirror_now(self.channel)
        return said


@pytest.fixture
async def written(world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> Written:
    owner, workspace_id = world.owner, uuid.UUID(world.acme)
    await only_defaults(world.acme)
    channel = await create_channel(owner, world.general, "birds", level_rank=0)
    said = await post(owner, channel, SAID)
    await mirror_now(channel)
    item = (await items(db, channel))["day"]

    install_models(monkeypatch)
    await run_jobs()
    turn = await ask(owner.client, "What about the vendor risk?", workspace_id=world.acme)
    assert [source["item_id"] for source in turn["sources"]] == [str(item.id)]

    page = await create_page(owner, world.general, "Risks", level_rank=0)
    written = await write(owner, page, "The kestrel, copied from the channel")
    block_id = written["content"]["content"][0]["content"][0]["attrs"]["id"]
    opened = await owner.client.post(
        "/comment-threads",
        json={
            "target_type": "page",
            "target_id": page["id"],
            "body": [{"type": "text", "text": "The kestrel supplier is late"}],
        },
    )
    assert opened.is_success, opened.text
    comment_id = await db.scalar(
        select(Comment.id)
        .join(CommentThread, CommentThread.id == Comment.thread_id)
        .where(CommentThread.target_id == uuid.UUID(page["id"]))
    )
    assert comment_id is not None
    database = await create_database(owner, world.general)
    prop = await add_property(owner, database, "Note", "text")
    row = await create_row(owner, database, "Row", values={prop["id"]: "late"})
    for kind, target_id, elements in (
        (dependencies.COMMENT, comment_id, None),
        (dependencies.BLOCKS, uuid.UUID(page["id"]), [block_id]),
        (dependencies.VALUES, uuid.UUID(row["id"]), [dependencies.value_mark(prop["id"], "late")]),
    ):
        await dependencies.record(db, workspace_id, kind, target_id, [item.id], elements=elements)
    # One a rule draws, which goes with its evidence.
    fact = await memory.create_fact(
        db, None, body="The supplier is late.", evidence_ids=[item.id], origin=FactOrigin.AUTO
    )
    await db.commit()

    model = install_model(monkeypatch)
    # Not the fact, which would be a source of its own.
    model.replies = [
        lambda body: {
            "statements": [
                {"text": "Everything is on track.", "source_ids": model.source_ids(body)}
            ]
        }
    ]
    await add_block(owner, page, "vendor risk kestrel")
    await run_due()
    await db.refresh(item)
    await db.refresh(fact)
    assert str(item.id) in citations((await content(owner, page))["content"])
    done = Written(world, db, channel, said, item.id, turn, page, comment_id, row, fact.id, model)
    assert await done.left() == EVERYTHING
    return done


async def test_a_reply_erases_nothing_written_from_the_day(written: Written) -> None:
    calls = len(written.model.bodies)
    await written.reply()
    assert await written.left() == EVERYTHING
    # Nor is anything written again.
    assert await waiting_jobs() == []
    await run_due()
    assert len(written.model.bodies) == calls
    assert await written.left() == EVERYTHING


async def test_the_day_left_empty_is_found_nowhere(written: Written) -> None:
    await written.reply()
    client = written.world.owner.client
    held = await items(written.db, written.channel)
    assert (held["day"].id, held["day"].body) == (written.item_id, "")
    assert held["day"].meta["message_id"] == written.said["id"]
    hits = [hit["item_id"] for hit in (await search(client, "birds"))["hits"]]
    assert str(held["thread"].id) in hits
    assert str(held["day"].id) not in hits
    listed = await client.get(
        "/memory/items", params={"workspace_id": written.world.acme, "source_type": "messaging"}
    )
    assert [item["id"] for item in listed.json()["items"]] == [str(held["thread"].id)]
    # The next message of the day goes there.
    await post(written.world.owner, written.channel, "Lunch is here")
    await mirror_now(written.channel)
    again = (await items(written.db, written.channel))["day"]
    assert again.id == written.item_id
    assert "Lunch is here" in again.body
    assert "kestrel" not in again.body


async def test_a_rule_reads_the_thread_and_not_the_day_left_empty(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_model(monkeypatch)
    await only_defaults(world.acme)
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    said = await post(world.owner, channel, SAID)
    await mirror_now(channel)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Summaries",
        trigger={"type": "memory_item", "events": ["created", "updated"]},
        conditions={"source_types": ["messaging"]},
        action={"type": "summarise"},
    )
    await post(world.viewer, channel, "On Friday, then", thread_root_id=said["id"])
    await mirror_now(channel)
    thread = (await items(db, channel))["thread"]
    assert [job["args"].get("item_id") for job in await waiting_jobs()] == [str(thread.id)]
    assert rule["enabled"]


async def test_the_day_left_empty_is_in_no_disagreement_and_waits_for_no_rule(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_model(monkeypatch)
    await only_defaults(world.acme)
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    said = await post(world.owner, channel, SAID)
    await mirror_now(channel)
    day = (await items(db, channel))["day"]
    other = await note(
        db, world.owner, world.general, "Contract", "The kestrel supplier is on time."
    )
    await run_jobs()
    created = await create_rule(
        world.owner,
        world.acme,
        name="Summaries",
        trigger={"type": "memory_item", "events": ["created"]},
        action={"type": "summarise"},
    )
    rule = await db.get_one(AutomationRule, uuid.UUID(created["id"]))
    await gradual.hold(db, rule, day.id, asked=True)
    said_by = {day.id: SAID, other.id: other.body}
    first, second = sorted(said_by)
    revisions = dict(
        (await db.execute(select(MemoryItem.id, contradictions.text_revision()))).tuples().all()
    )
    db.add(
        FactContradiction(
            first_id=first,
            second_id=second,
            first_revision=revisions[first],
            second_revision=revisions[second],
            relation=Relation.CONTRADICT,
            reason=f"{said_by[first]}\n{said_by[second]}",
            status=Status.RESOLVED,
            resolution=Resolution.BOTH,
            first_context="In March",
            decided_by_id=world.owner.id,
            decided_at=datetime.now(UTC),
        )
    )
    await db.commit()

    async def told() -> tuple[int, dict | None, list]:
        found = await listed(world.owner, status="resolved")
        now = (await world.owner.client.get(f"/automation-rules/{rule.id}")).json()
        async with SessionLocal() as session:
            principal = Principal(world.owner.id)
            decided = await contradictions.deciders(session, principal, [day.id, other.id])
        return len(found), now["waiting"] and now["waiting"]["asked"], decided

    assert await told() == (1, 1, [(first, second, world.owner.id)])
    await post(world.viewer, channel, "On Friday, then", thread_root_id=said["id"])
    await mirror_now(channel)
    assert await told() == (0, None, [])
    assert await gradual.release(db) == 0
    # Its words are found in the thread alone.
    async with SessionLocal() as session:
        found = await search_service.retrieve(
            session,
            Principal(world.owner.id),
            "kestrel late",
            workspace_ids=[uuid.UUID(world.acme)],
            k=10,
            within_ceiling=False,
            lexical_only=True,
        )
    assert day.id not in {passage.item_id for passage in found}


LOSSES = {
    "edited": set(),
    "deleted": set(),
    "raised": {"answer", "fact"},
    "made private": {"answer", "fact"},
    "left out of the memory": set(),
    "expunged": set(),
    "trashed": set(),
}


@pytest.mark.parametrize("moved", [False, True], ids=["in its day", "moved"])
@pytest.mark.parametrize("how", LOSSES)
async def test_a_real_loss_has_the_same_effect_before_and_after_a_reply(
    written: Written, how: str, moved: bool
) -> None:
    world, db, channel, said = written.world, written.db, written.channel, written.said
    owner = world.owner.client
    if moved:
        await written.reply()
        assert await written.left() == EVERYTHING
    place, message = f"/conversations/{channel['id']}", f"/messages/{said['id']}"
    match how:
        case "edited":
            done = await owner.patch(message, json={"body": "Never mind"})
        case "deleted":
            done = await owner.delete(message)
        case "raised":
            done = await owner.patch(place, json={"level_rank": 20})
        case "made private":
            done = await owner.patch(place, json={"is_private": True})
        case "left out of the memory":
            done = await owner.patch(place, json={"exclude_from_memory": True})
        case "trashed":
            done = await owner.delete(f"/memory/items/{written.item_id}")
        case "expunged":
            done = None
            async with SessionLocal() as session:
                conversation = await session.get(
                    Conversation, uuid.UUID(channel["id"]), with_for_update=True
                )
                await expunge.expunge(
                    session, conversation, [uuid.UUID(said["id"])], droppable=true()
                )
                await session.commit()
    assert done is None or done.is_success, done.text
    # In the transaction of the change, before any job.
    assert await written.left() == LOSSES[how]
    item = await db.scalar(select(MemoryItem).where(MemoryItem.id == written.item_id))
    if how == "raised":
        assert item.level_rank == 20
    elif how == "made private":
        assert item.audience_id is not None


@pytest.mark.parametrize("moved", [False, True], ids=["in its day", "moved"])
async def test_who_leaves_a_private_channel_loses_what_was_written_from_it(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, moved: bool
) -> None:
    channel = await create_channel(
        world.owner, world.general, "birds", level_rank=0, is_private=True
    )
    assert (await add_member(world.owner, channel, world.editor)).is_success
    said = await post(world.owner, channel, SAID)
    await mirror_now(channel)
    item = (await items(db, channel))["day"]
    fact = await memory.create_fact(
        db, world.owner.principal, body="The supplier is late.", evidence_ids=[item.id]
    )
    await db.commit()
    install_models(monkeypatch)
    await run_jobs()
    editor = world.editor.client
    turn = await ask(editor, "What about the vendor risk?", workspace_id=world.acme)
    assert "kestrel" in turn["answer"]
    if moved:
        await post(world.owner, channel, "On Friday, then", thread_root_id=said["id"])
        await mirror_now(channel)

    async def answer() -> str | None:
        saved = await editor.get(f"/ask/conversations/{turn['conversation_id']}")
        return saved.json()["turns"][0]["answer"]

    assert "kestrel" in await answer()
    # It is still for the members of the channel alone.
    assert (await editor.get(f"/memory/items/{fact.id}")).is_success
    assert (await world.admin.client.get(f"/memory/items/{fact.id}")).status_code == 404
    left = await world.owner.client.delete(
        f"/conversations/{channel['id']}/members/{world.editor.id}"
    )
    assert left.is_success, left.text
    assert await answer() is None
    assert (await editor.get(f"/memory/items/{fact.id}")).status_code == 404
