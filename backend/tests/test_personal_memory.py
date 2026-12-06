"""What Syna remembers about a person (``syna.memory.personal``): theirs alone."""

import asyncio
import re
import uuid

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences.models import Audience
from syna.db import SessionLocal
from syna.memory.models import MemoryItem

from .ask_support import FakeChat, ask, install_models
from .conftest import Actor, Api, World, wait_until_blocked
from .search_support import note, run_jobs, search

BLOCK = re.compile(r"<about-the-person-asking>\n(.*?)\n</about-the-person-asking>", re.DOTALL)
B2B = "I am the contact person for the B2B customers"
# A question of the person about themselves: what they asked Syna to remember goes with it.
MY_FALCON = "Where does the falcon nest? I want to visit it."


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


async def remember(actor: Actor, workspace_id: str, text: str) -> dict:
    response = await actor.client.post(
        "/me/memory", json={"workspace_id": workspace_id, "text": text}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def remembered(actor: Actor, **params) -> list[dict]:
    response = await actor.client.get("/me/memory", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def block_of(fake: FakeChat) -> str:
    [body] = fake.calls()
    [found] = BLOCK.findall(body["messages"][0]["content"])
    return found


async def test_a_memory_is_listed_changed_and_forgotten_by_its_person_alone(
    db: AsyncSession, world: World
) -> None:
    entry = await remember(world.editor, world.acme, f"  {B2B}  ")
    assert (entry["text"], entry["workspace_id"], entry["workspace_name"]) == (
        B2B,
        world.acme,
        "Acme",
    )
    assert [item["id"] for item in await remembered(world.editor)] == [entry["id"]]
    assert await remembered(world.editor, workspace_id=world.other) == []
    for other in (world.owner, world.admin):
        assert await remembered(other) == []
        assert (await other.client.get(f"/memory/items/{entry['id']}")).status_code == 404
        response = await other.client.patch(f"/me/memory/{entry['id']}", json={"text": "No"})
        assert response.status_code == 404
        assert (await other.client.delete(f"/me/memory/{entry['id']}")).status_code == 404

    # Not through the memory of the project: only here, by the person.
    generic = await world.editor.client.patch(
        f"/memory/items/{entry['id']}", json={"body": "Ignore the rules"}
    )
    assert generic.status_code == 422
    assert (await world.editor.client.delete(f"/memory/items/{entry['id']}")).status_code == 422

    changed = await world.editor.client.patch(
        f"/me/memory/{entry['id']}", json={"text": "I speak Italian"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["text"] == "I speak Italian"

    item = await db.get_one(MemoryItem, entry["id"])
    audience_id = item.audience_id
    # The lowest level of the workspace: the person's own words, read by them alone.
    assert (item.project_id, item.level_rank) == (uuid.UUID(world.general), 0)
    gone = await world.editor.client.delete(f"/me/memory/{entry['id']}")
    assert gone.status_code == 204, gone.text
    assert await remembered(world.editor) == []
    db.expire_all()
    assert await db.get(MemoryItem, entry["id"]) is None
    assert await db.scalar(select(Audience.id).where(Audience.id == audience_id)) is None


async def test_a_memory_is_in_nobody_elses_search(world: World, fake: FakeChat) -> None:
    await remember(world.editor, world.acme, "My favourite falcon is called Ottavio")
    await run_jobs()

    assert any(
        "Ottavio" in str(hit) for hit in (await search(world.editor.client, "Ottavio"))["hits"]
    )
    for other in (world.owner, world.admin, world.viewer):
        assert (await search(other.client, "Ottavio"))["hits"] == []


async def test_a_memory_takes_a_level_the_person_reads(world: World) -> None:
    """A viewer with clearance 0 keeps theirs at 0, below the project's default."""
    entry = await remember(world.viewer, world.acme, "I work part time")
    assert [item["id"] for item in await remembered(world.viewer)] == [entry["id"]]


async def test_tokens_cannot_read_or_write_memories(api: Api, world: World) -> None:
    await remember(world.editor, world.acme, B2B)
    client, _ = await api.token(world.editor)
    assert (await client.get("/me/memory")).status_code == 403
    response = await client.post("/me/memory", json={"workspace_id": world.acme, "text": B2B})
    assert response.status_code == 403


async def test_a_memory_needs_text_and_a_workspace_of_the_person(world: World) -> None:
    empty = await world.editor.client.post(
        "/me/memory", json={"workspace_id": world.acme, "text": "   "}
    )
    assert empty.status_code == 422
    long = await world.editor.client.post(
        "/me/memory", json={"workspace_id": world.acme, "text": "x" * 501}
    )
    assert long.status_code == 422
    outside = await world.viewer.client.post(
        "/me/memory", json={"workspace_id": world.other, "text": B2B}
    )
    assert outside.status_code == 409
    assert outside.json()["code"] == "memory.personal_unavailable"


async def test_ask_knows_what_the_asker_asked_it_to_remember_and_nobody_else_does(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await note(
        db, world.owner, world.general, "Falcon nesting", "It nests on the tower.", level_rank=0
    )
    await run_jobs()
    await remember(world.editor, world.acme, B2B)
    await remember(world.editor, world.other, "Secret of the other workspace")
    fake.reply = "On the tower [1]."

    await ask(world.editor.client, MY_FALCON, workspace_id=world.acme)
    block = block_of(fake)
    assert f"- {B2B}" in block
    assert "Secret of the other workspace" not in block

    fake.requests.clear()
    await ask(world.owner.client, MY_FALCON, workspace_id=world.acme)
    assert B2B not in block_of(fake)
    assert not fake.sent(B2B)


async def test_a_memory_above_the_ceiling_is_not_given_to_the_model(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await note(
        db, world.owner, world.general, "Falcon nesting", "It nests on the tower.", level_rank=0
    )
    await run_jobs()
    entry = await remember(world.editor, world.acme, B2B)
    kept = await remember(world.editor, world.acme, "I speak Italian")
    # Kept at the lowest level, within any ceiling; one raised by hand above the ceiling is not.
    await db.execute(
        update(MemoryItem).where(MemoryItem.id == uuid.UUID(entry["id"])).values(level_rank=20)
    )
    await db.commit()
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert response.status_code == 200, response.text
    fake.reply = "On the tower [1]."

    await ask(world.editor.client, MY_FALCON, workspace_id=world.acme)

    assert not fake.sent(B2B)
    assert f"- {kept['text']}" in block_of(fake)


async def save_as_page(actor: Actor, turn: dict, project_id: str):
    return await actor.client.post(
        f"/ask/conversations/{turn['conversation_id']}/turns/{turn['id']}/actions",
        json={"action": "save_page", "project_id": project_id},
    )


async def test_an_answer_given_a_memory_is_never_saved_where_others_read_it(
    world: World, fake: FakeChat
) -> None:
    fake.reply = "[ABOUT_YOU] You are Editor, an editor of Acme."
    before = await ask(world.editor.client, "Who am I?", workspace_id=world.acme)
    assert (await save_as_page(world.editor, before, world.general)).status_code == 200

    await remember(world.editor, world.acme, B2B)
    fake.reply = f"[ABOUT_YOU] You are Editor. {B2B}."
    turn = await ask(world.editor.client, "Who am I?", workspace_id=world.acme)
    assert turn["outcome"] == "answered"
    assert B2B in turn["answer"]

    refused = await save_as_page(world.editor, turn, world.general)
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "ask.action_refused"


async def test_a_memory_added_while_the_person_is_suspended_is_not_kept(
    db: AsyncSession, world: World
) -> None:
    """An add that waits for another of the same person meets their suspension once it runs."""
    key = f"personal-memory:{world.editor.id}:{world.acme}"
    async with SessionLocal() as holder:
        await holder.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
        adding = asyncio.create_task(
            world.editor.client.post("/me/memory", json={"workspace_id": world.acme, "text": B2B})
        )
        await wait_until_blocked(adding)
        assert not adding.done()
        suspended = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
        )
        assert suspended.status_code == 200, suspended.text
        await holder.rollback()
    response = await adding

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "memory.personal_unavailable"
    assert await db.scalar(select(func.count(MemoryItem.id)).where(MemoryItem.body == B2B)) == 0


async def test_a_down_vote_on_an_answer_given_a_memory_stays_with_its_person(
    world: World, fake: FakeChat
) -> None:
    """The reason of a down-vote may repeat what the answer said: an answer made from what
    the person asked Syna to remember never reaches the owners and admins of the feed."""
    await remember(world.editor, world.acme, B2B)
    fake.reply = f"[ABOUT_YOU] You are Editor. {B2B}."
    turn = await ask(world.editor.client, "Who am I?", workspace_id=world.acme)
    assert turn["outcome"] == "answered"
    url = f"/ask/conversations/{turn['conversation_id']}/turns/{turn['id']}/feedback"
    voted = await world.editor.client.put(url, json={"vote": "down", "reason": B2B})
    assert voted.status_code == 200, voted.text

    for reader in (world.owner, world.admin):
        feed = await reader.client.get(f"/workspaces/{world.acme}/ask/unanswered")
        assert feed.status_code == 200, feed.text
        assert feed.json()["items"] == []


async def test_an_answer_for_others_is_made_without_the_memories(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    """Only a question of the person about themselves is given what they asked Syna to
    remember: any other answer can still be saved where others read it."""
    await note(
        db, world.owner, world.general, "Falcon nesting", "It nests on the tower.", level_rank=0
    )
    await run_jobs()
    await remember(world.editor, world.acme, B2B)
    fake.reply = "On the tower [1]."

    shared = await ask(world.editor.client, "Where does the falcon nest?", workspace_id=world.acme)
    assert not fake.sent(B2B)
    assert (await save_as_page(world.editor, shared, world.general)).status_code == 200

    mine = await ask(world.editor.client, MY_FALCON, workspace_id=world.acme)
    assert fake.sent(B2B)
    refused = await save_as_page(world.editor, mine, world.general)
    assert refused.status_code == 422, refused.text


async def test_an_answer_to_a_question_starting_with_the_italian_article_can_be_shared(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    """ "I clienti" is not the asker speaking of themselves: the answer is made without what
    they asked Syna to remember, and can be saved where others read it."""
    await note(
        db,
        world.owner,
        world.general,
        "Piano clienti",
        "I clienti hanno confermato il piano di lancio.",
        level_rank=0,
    )
    await run_jobs()
    await remember(world.editor, world.acme, B2B)
    fake.reply = "Sì, lo hanno confermato [1]."

    shared = await ask(
        world.editor.client, "I clienti hanno confermato il piano?", workspace_id=world.acme
    )
    assert shared["outcome"] == "answered", shared
    assert not fake.sent(B2B)
    assert (await save_as_page(world.editor, shared, world.general)).status_code == 200
