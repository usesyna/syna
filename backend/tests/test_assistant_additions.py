"""What the assistant or an agent adds to something a person made: when a source of it is read
by fewer, the addition goes and what the person made stays."""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.comments.models import Comment
from syna.pages import dependencies
from syna.pages.models import ContentDependency, Page

from .agents_support import call, create_agent, run_now, runs_of
from .conftest import World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .search_support import run_jobs
from .test_agent_writes import text_now, undo
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_ask_proposals import _apply, _conversation, _propose, _url
from .test_pages import create as create_page
from .test_pages import write as write_page
from .test_workspace_agents import falcon, model  # noqa: F401

SECRET = "The falcon nests on the north tower"


async def _trash(world: World, page: dict) -> None:
    trashed = await world.owner.client.delete(f"/pages/{page['id']}")
    assert trashed.status_code < 300, trashed.text


async def _comments(world: World, target_type: str, target_id: str) -> list[dict]:
    found = await world.viewer.client.get(
        "/comment-threads", params={"target_type": target_type, "target_id": target_id}
    )
    assert found.status_code == 200, found.text
    return [comment for thread in found.json()["items"] for comment in thread["comments"]]


async def test_a_page_with_a_block_of_the_assistant_outlives_its_source(
    world: World, db: AsyncSession
) -> None:
    editor = world.editor
    source = await create_page(editor, world.general, "Source")
    mine = await create_page(editor, world.general, "Mine")
    await write_page(editor, mine, "What I wrote.")
    kept = await editor.client.post(f"/pages/{mine['id']}/revisions", json={})
    assert kept.status_code == 201, kept.text
    conversation = await _conversation(db, editor, world.acme)
    for arguments in (
        {"markdown": SECRET, "mode": "append", "title": "From the source"},
        {"markdown": f"What I wrote.\n\n{SECRET} again", "mode": "replace", "base_version": 2},
    ):
        proposal = await _propose(
            editor,
            conversation,
            "update_page",
            {"id": mine["id"], **arguments},
            [(Page, uuid.UUID(source["id"]))],
        )
        applied = await _apply(editor, conversation, proposal.proposal.id)
        assert applied.status_code == 200, applied.text
    assert SECRET in await text_now(mine["id"])
    await _trash(world, source)

    page = await world.owner.client.get(f"/pages/{mine['id']}")
    assert page.status_code == 200, page.text
    assert (await text_now(mine["id"])).split() == ["What", "I", "wrote."]
    assert page.json()["title"] == "Mine"
    # Nor does the history still hold it.
    revisions = await editor.client.get(f"/pages/{mine['id']}/revisions")
    assert {revision["title"] for revision in revisions.json()} <= {"Mine", ""}
    for revision in revisions.json():
        shown = await editor.client.get(f"/pages/{mine['id']}/revisions/{revision['id']}")
        assert SECRET not in shown.text


async def test_a_row_with_a_value_of_the_assistant_outlives_its_source(
    world: World, db: AsyncSession
) -> None:
    editor = world.editor
    source = await create_page(editor, world.general, "Source")
    database = await create_database(editor, world.general, "Birds")
    place = await add_property(editor, database, "Place", "text")
    note = await add_property(editor, database, "Note", "text")
    mine = await add_property(editor, database, "Mine", "text")
    row = await create_row(editor, database, "Falcon", values={mine["id"]: "my own"})
    conversation = await _conversation(db, editor, world.acme)
    proposal = await _propose(
        editor,
        conversation,
        "update_row",
        {"row_id": row["id"], "values": {"Place": SECRET, "Note": "tower"}},
        [(Page, uuid.UUID(source["id"])), (Page, uuid.UUID(database["id"]))],
    )
    applied = await _apply(editor, conversation, proposal.proposal.id)
    assert applied.status_code == 200, applied.text
    # What a person writes over it is theirs.
    await update_row(editor, row, {note["id"]: "checked by me"})
    await _trash(world, source)
    now = await get_row(world.owner, row)
    assert now["title"] == "Falcon"
    assert {key: value for key, value in now["values"].items() if value and key != "title"} == {
        mine["id"]: "my own",
        note["id"]: "checked by me",
    }
    assert place["id"] not in {k for k, v in now["values"].items() if v}


async def test_rows_the_assistant_changed_together_outlive_their_source(
    world: World, db: AsyncSession
) -> None:
    editor = world.editor
    source = await create_page(editor, world.general, "Source")
    database = await create_database(editor, world.general, "Birds")
    place = await add_property(editor, database, "Place", "text")
    mine = await add_property(editor, database, "Mine", "text")
    made = [
        await create_row(editor, database, name, values={mine["id"]: f"my {name}"})
        for name in ("Falcon", "Heron")
    ]
    conversation = await _conversation(db, editor, world.acme)
    proposal = await _propose(
        editor,
        conversation,
        "update_rows",
        {
            "rows": [
                {"row_id": made[0]["id"], "values": {"Place": SECRET}},
                {"row_id": made[1]["id"], "values": {"Place": "lake"}, "title": SECRET},
            ]
        },
        [(Page, uuid.UUID(source["id"])), (Page, uuid.UUID(database["id"]))],
    )
    applied = await _apply(editor, conversation, proposal.proposal.id)
    assert applied.status_code == 200, applied.text
    await _trash(world, source)
    now = [await get_row(world.owner, row) for row in made]
    # The title the assistant gave went with its source, like the values it wrote.
    assert [row["title"] for row in now] == ["Falcon", ""]
    for row, name in zip(now, ("Falcon", "Heron"), strict=True):
        assert row["values"][mine["id"]] == f"my {name}"
        assert not row["values"].get(place["id"])


@pytest.mark.parametrize("tool", ["update_row", "update_rows"])
async def test_a_change_undone_no_longer_depends_on_its_source(
    world: World, db: AsyncSession, tool: str
) -> None:
    editor = world.editor
    source = await create_page(editor, world.general, "Source")
    database = await create_database(editor, world.general, "Birds")
    place = await add_property(editor, database, "Place", "text")
    row = await create_row(editor, database, "Falcon", values={place["id"]: "cliff"})
    conversation = await _conversation(db, editor, world.acme)
    change = {"row_id": row["id"], "values": {"Place": SECRET}}
    proposal = (
        await _propose(
            editor,
            conversation,
            tool,
            change if tool == "update_row" else {"rows": [change]},
            [(Page, uuid.UUID(source["id"]))],
        )
    ).proposal
    applied = await _apply(editor, conversation, proposal.id)
    assert applied.status_code == 200, applied.text
    row_id = uuid.UUID(row["id"])
    assert await db.scalar(select(dependencies.has_inputs(row_id)))
    undone = await editor.client.post(_url(conversation, proposal.id, "undo"))
    assert undone.status_code == 200, undone.text
    assert not await db.scalar(select(dependencies.has_inputs(row_id)))
    # The value a person writes again is theirs, whatever becomes of the source.
    await update_row(editor, await get_row(editor, row), {place["id"]: "cliff side"})
    await _trash(world, source)
    now = await get_row(world.owner, row)
    assert (now["title"], now["values"][place["id"]]) == ("Falcon", "cliff side")


@pytest.mark.parametrize("target_type", ["page", "memory_item"])
async def test_only_the_reply_of_an_agent_goes_with_its_source(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    target_type: str,
) -> None:
    if target_type == "page":
        target = (await create_page(world.owner, world.general, "Mine", level_rank=0))["id"]
    else:
        created = await world.owner.client.post(
            "/memory/items",
            json={
                "project_id": world.general,
                "title": "Mine",
                "body": "What I wrote.",
                "level_rank": 0,
            },
        )
        assert created.status_code == 201, created.text
        target = created.json()["id"]
    helper = await create_agent(world.owner, world, on_mention=True)
    mention = [
        {"type": "userMention", "attrs": {"userId": helper["user_id"]}},
        {"type": "text", "text": " where?", "marks": []},
    ]
    asked = await world.owner.client.post(
        "/comment-threads",
        json={"target_type": target_type, "target_id": target, "body": mention},
    )
    assert asked.status_code == 201, asked.text
    model.script = [call("get_page", id=falcon["id"]), f"{SECRET} [1]."]
    await run_jobs()
    [run] = await runs_of(world.owner, helper)
    assert run["status"] == "succeeded", (run, model.requests)
    assert any(
        SECRET in str(comment["body"]) for comment in await _comments(world, target_type, target)
    )
    await _trash(world, falcon)

    shown = await _comments(world, target_type, target)
    assert len(shown) == 1
    assert SECRET not in str(shown)
    url = f"/pages/{target}" if target_type == "page" else f"/memory/items/{target}"
    assert (await world.viewer.client.get(url)).status_code == 200


async def test_a_page_an_agent_wrote_in_stays_and_undo_forgets_the_source(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    mine = await create_page(world.owner, world.general, "Mine", level_rank=0)
    await write_page(world.owner, mine, "What I wrote.")
    created = await create_agent(world.owner, world)
    add = call("update_page", id=mine["id"], markdown=f"{SECRET} [1].", mode="append")
    for keep in (False, True):
        model.script = [call("get_page", id=falcon["id"]), add, "Added [1]."]
        run = await run_now(world.owner, created)
        assert len(run["changes"]) == 1, run
        if keep:
            continue
        undone = await undo(world.owner, run)
        assert undone.status_code == 200, undone.text
        active = select(func.count()).where(
            ContentDependency.target_id == uuid.UUID(mine["id"]),
            ContentDependency.target_kind == "page_blocks",
        )
        assert await db.scalar(active) == 0
        await db.rollback()
        # A version with the text of the agent brings its source back with it.
        revisions = (await world.owner.client.get(f"/pages/{mine['id']}/revisions")).json()
        for revision in revisions:
            shown = await world.owner.client.get(f"/pages/{mine['id']}/revisions/{revision['id']}")
            if SECRET in shown.text:
                restored = await world.owner.client.post(
                    f"/pages/{mine['id']}/revisions/{revision['id']}/restore",
                )
                assert restored.status_code == 201, restored.text
                assert await db.scalar(active) == 1
                break
        else:
            raise AssertionError(revisions)
    await _trash(world, falcon)
    assert (await world.viewer.client.get(f"/pages/{mine['id']}")).status_code == 200
    assert (await text_now(mine["id"])).split() == ["What", "I", "wrote."]
    assert await db.scalar(select(func.count()).select_from(Comment)) == 0
