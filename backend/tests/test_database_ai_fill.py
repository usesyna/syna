"""Properties a model fills in from what the row says."""

import json
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import ai_fill
from syna.llm.models import LlmUsage

from .ask_support import FAST_MODEL, FakeChat, install_models
from .conftest import Api, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import connect, ok
from .search_support import run_jobs
from .test_llm import set_ceiling


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    fake = install_models(monkeypatch)
    fake.answers = {}
    monkeypatch.setattr(
        fake,
        "_text",
        lambda body: json.dumps({"value": fake.answers.get(_record(body)["property"])}),
    )
    return fake


def _record(body: dict) -> dict[str, Any]:
    return json.loads(body["messages"][-1]["content"])


async def _calls(world: World, **config: Any) -> tuple[dict, dict, dict]:
    editor = world.editor
    calls = await create_database(editor, world.general, "Calls")
    notes = await add_property(editor, calls, "Notes", "text")
    mood = await add_property(
        editor,
        calls,
        "Mood",
        "select",
        options=[{"name": "Good"}, {"name": "Bad"}],
        ai_prompt="How did the call go?",
        **config,
    )
    return calls, notes, mood


async def _fill(actor, row: dict, prop: dict):
    return await actor.client.post(f"/database-rows/{row['id']}/fill/{prop['id']}")


async def test_a_cell_is_filled_from_the_row_alone(
    world: World, db: AsyncSession, model: FakeChat
) -> None:
    editor = world.editor
    calls, notes, mood = await _calls(world)
    people = await create_database(editor, world.general, "People")
    link = await add_property(editor, calls, "With", "relation", database_id=people["id"])
    anna = await create_row(editor, people, "Anna the secret")
    row = await create_row(
        editor, calls, "Kickoff", values={notes["id"]: "They loved it", link["id"]: [anna["id"]]}
    )
    model.answers = {"Mood": "good"}
    filled = await _fill(editor, row, mood)
    assert filled.status_code == 200, filled.text
    assert filled.json()["filled"] is True
    good = next(item["id"] for item in mood["config"]["options"] if item["name"] == "Good")
    assert (await get_row(editor, row))["values"][mood["id"]] == good
    [request] = model.calls(FAST_MODEL)
    sent = _record(request)
    assert sent["options"] == ["Good", "Bad"]
    assert sent["row"]["values"] == {"Notes": "They loved it"}
    # The rows it links to are not everyone's to read.
    assert not model.sent("Anna the secret")
    usage = await db.scalar(select(LlmUsage).where(LlmUsage.feature == "database.fill"))
    assert usage is not None
    assert usage.user_id == editor.id


async def test_an_answer_that_does_not_fit_leaves_the_cell_as_it_is(
    world: World, model: FakeChat
) -> None:
    editor = world.editor
    calls, notes, mood = await _calls(world)
    row = await create_row(editor, calls, "Kickoff", values={notes["id"]: "x"})
    for answer in ("Ecstatic", None, " "):
        model.answers = {"Mood": answer}
        assert (await _fill(editor, row, mood)).json()["filled"] is False
    assert (await get_row(editor, row))["values"][mood["id"]] is None
    # Without instructions there is nothing to ask.
    assert (await _fill(editor, row, notes)).status_code == 422


async def test_only_who_edits_fills_and_the_ceiling_holds(world: World, model: FakeChat) -> None:
    calls, _, mood = await _calls(world)
    row = await create_row(world.editor, calls, "Kickoff")
    assert (await _fill(world.viewer, row, mood)).status_code in (403, 404)
    await set_ceiling(world, 0)
    blocked = await _fill(world.editor, row, mood)
    assert blocked.status_code == 403, blocked.text
    url = f"/databases/{calls['id']}/properties/{mood['id']}/fill"
    assert (await world.editor.client.post(url, json={})).status_code == 403
    assert not model.requests


async def test_the_empty_rows_are_filled_in_the_background(
    api: Api, world: World, model: FakeChat
) -> None:
    editor = world.editor
    calls, _, mood = await _calls(world)
    bad = next(item["id"] for item in mood["config"]["options"] if item["name"] == "Bad")
    held = await create_row(editor, calls, "Held", values={mood["id"]: bad})
    empty = [await create_row(editor, calls, title) for title in ("One", "Two")]
    model.answers = {"Mood": "Good"}
    async with connect((await api.token(editor))[1]["token"]) as client:
        asked = await ok(client, "fill_property", database_id=calls["id"], property="Mood")
    assert (asked.data["queued"], asked.data["remaining"]) == (2, 0)
    await run_jobs()
    for row in empty:
        assert (await get_row(editor, row))["values"][mood["id"]] not in (None, bad)
    assert (await get_row(editor, held))["values"][mood["id"]] == bad
    # A row named is written over.
    url = f"/databases/{calls['id']}/properties/{mood['id']}/fill"
    again = await editor.client.post(url, json={"row_ids": [held["id"]]})
    assert (again.status_code, again.json()["queued"]) == (202, 1)
    await run_jobs()
    assert (await get_row(editor, held))["values"][mood["id"]] != bad


async def test_a_row_fills_itself_once_written(
    world: World, db: AsyncSession, model: FakeChat
) -> None:
    editor = world.editor
    calls, notes, mood = await _calls(world, ai_auto=True)
    model.answers = {"Mood": "Good"}

    async def waiting() -> int:
        return await db.scalar(
            text(
                "SELECT count(*) FROM procrastinate_jobs WHERE status = 'todo' AND task_name = :n"
            ),
            {"n": ai_fill.FILL},
        )

    row = await create_row(editor, calls, "Kickoff")
    await update_row(editor, row, {notes["id"]: "They loved it"})
    # One call for the whole of what was written, a moment later.
    assert await waiting() == 1
    await db.execute(text("UPDATE procrastinate_jobs SET scheduled_at = now()"))
    await db.commit()
    await run_jobs()
    value = (await get_row(editor, row))["values"][mood["id"]]
    assert value is not None
    # Emptied by hand it stays empty, and a full one asks for nothing.
    await update_row(editor, row, {notes["id"]: "More"})
    await update_row(editor, row, {mood["id"]: None})
    assert await waiting() == 0


async def test_the_instructions_are_checked_and_can_go(world: World) -> None:
    editor = world.editor
    calls, _, mood = await _calls(world, ai_auto=True)
    url = f"/databases/{calls['id']}/properties/{mood['id']}"
    too_long = await editor.client.patch(url, json={"config": {"ai_prompt": "x" * 2001}})
    assert too_long.status_code == 422
    kept = await editor.client.patch(url, json={"config": {"options": mood["config"]["options"]}})
    assert kept.json()["config"]["ai_auto"] is True
    gone = await editor.client.patch(url, json={"config": {"ai_prompt": ""}})
    assert "ai_prompt" not in gone.json()["config"]
    assert "ai_auto" not in gone.json()["config"]
