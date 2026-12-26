"""Asking from the screen of a database: rows shown in its table, changes proposed and undone."""

import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import Page

from .ask_support import ask_stream
from .conftest import Actor, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    option_id,
    run_query,
    titles,
    update_row,
)
from .test_ask_agent import ScriptedAgent, _events, _result, agent, tool_results  # noqa: F401
from .test_ask_proposals import _apply, _conversation, _propose, _url


async def _suppliers(world: World) -> tuple[dict, dict, list[dict]]:
    database = await create_database(world.editor, world.general, "Suppliers")
    state = await add_property(
        world.editor,
        database,
        "State",
        "select",
        options=[{"name": "Late"}, {"name": "Done"}],
    )
    late = option_id(state, "Late")
    rows = [
        await create_row(world.editor, database, title, values={state["id"]: late})
        for title in ("Rossi", "Bianchi")
    ]
    rows.append(await create_row(world.editor, database, "Verdi"))
    return database, state, rows


def _from(world: World, database: dict, **fields) -> dict:
    return {
        "workspace_id": world.acme,
        "project_id": world.general,
        "database": {"id": database["id"], "view_id": database["views"][0]["id"], **fields},
    }


async def test_rows_are_shown_in_the_table_and_cited(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    database, state, rows = await _suppliers(world)
    leaf = {"property": "State", "operator": "equals", "value": "Late"}
    agent.script = [
        ("", [("show_rows", {"filter": leaf, "group_by": "State"})]),
        "Two are late: Bianchi [1] and Rossi [2].",
    ]

    events = await ask_stream(
        world.editor.client,
        "Which suppliers are late?",
        **_from(world, database, row_ids=[rows[0]["id"]]),
    )

    system = agent.requests[0]["messages"][0]["content"]
    assert database["id"] in system
    assert rows[0]["id"] in system
    assert "Suppliers" not in system
    [view] = _events(events, "view")
    assert view["filter"] == {
        "property": state["id"],
        "operator": "equals",
        "value": option_id(state, "Late"),
    }
    assert (view["changes"], view["group_by"]) == (["filter", "group_by"], state["id"])
    [told] = tool_results(agent.requests[1])
    assert "Rossi" in told
    assert "Verdi" not in told
    result = _result(events)
    assert result["outcome"] == "answered"
    read = {rows[0]["id"], rows[1]["id"], database["id"]}
    assert read >= {s["page_id"] for s in result["sources"]}
    [step] = result["steps"]
    assert step["view"] == view
    # Nothing was saved in the view.
    current = await world.editor.client.get(f"/databases/{database['id']}")
    assert current.json()["views"][0]["config"]["filter"] is None


async def test_rows_are_read_as_the_screen_shows_them(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    database, state, _ = await _suppliers(world)
    leaf = {"property": state["id"], "operator": "equals", "value": option_id(state, "Late")}
    view = database["views"][0]
    current = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    saved = await world.editor.client.patch(
        f"/database-views/{view['id']}",
        json={
            "config": {"filter": leaf, "group_by": state["id"]},
            "filter_revision": view["filter_revision"],
            "schema_version": current["schema_version"],
        },
    )
    assert saved.status_code == 200, saved.text
    # The filter and the grouping are taken off on the screen alone, and Rossi is looked for.
    named = {"property": "title", "operator": "contains", "value": "e"}
    unsaved = {"filter": {"and": [named]}, "group_by": None}
    agent.script = [
        ("", [("show_rows", {})]),
        ("", [("show_rows", {"sorts": [{"property": "title"}]})]),
        ("", [("show_rows", {"filter": None})]),
        "Here.",
    ]

    events = await ask_stream(
        world.editor.client, "How many?", **_from(world, database, unsaved=unsaved)
    )

    assert "without saving" in agent.requests[0]["messages"][0]["content"]
    for request in agent.requests[1:3]:
        told = tool_results(request)[-1]
        assert "Verdi" in told
        assert "Rossi" not in told
        assert "Groups:" not in told
    assert "Rossi" in tool_results(agent.requests[3])[-1]
    # Reading what is there shows nothing new.
    assert [shown["changes"] for shown in _events(events, "view")] == [["sorts"], ["filter"]]
    # Each keeps what it was asked with, to be put back as it was, also from a saved answer.
    assert [shown["unsaved"] for shown in _events(events, "view")] == [unsaved, unsaved]
    kept = [step["view"] for step in _result(events)["steps"] if step.get("view")]
    assert [shown["unsaved"] for shown in kept] == [unsaved, unsaved]


async def test_a_view_grouped_on_screen_stays_so_until_it_is_cleared(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    database, state, _ = await _suppliers(world)
    view = database["views"][0]["id"]
    config = {"config": {"group_by": state["id"]}}
    saved = await world.editor.client.patch(f"/database-views/{view}", json=config)
    assert saved.status_code == 200, saved.text
    agent.script = [
        ("", [("show_rows", {"filter": None})]),
        ("", [("show_rows", {"group_by": None})]),
        "Here.",
    ]

    await ask_stream(world.editor.client, "Show them", **_from(world, database))

    assert "Groups:" in tool_results(agent.requests[1])[-1]
    assert "Groups:" not in tool_results(agent.requests[2])[-1]


async def test_showing_rows_needs_no_citation(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    database, _, _ = await _suppliers(world)
    agent.script = [("", [("show_rows", {"group_by": "State"})]), "Grouped by state."]

    result = _result(
        await ask_stream(world.editor.client, "Group by state", **_from(world, database))
    )

    assert (result["outcome"], result["answer"]) == ("answered", "Grouped by state.")


async def test_a_filter_the_database_does_not_take_shows_nothing(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    database, _, _ = await _suppliers(world)
    agent.script = [("", [("show_rows", {"group_by": "City"})]), ("", [("show_rows", {})]), "No."]

    events = await ask_stream(world.editor.client, "Group by city", **_from(world, database))

    assert _events(events, "view") == []
    assert [step["outcome"] for step in _result(events)["steps"]] == [
        "database.invalid",
        "request.invalid",
    ]


async def test_show_rows_is_offered_only_beside_a_database(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    agent.script = [("", [("show_rows", {"filter": None})]), "No."]
    result = _result(await ask_stream(world.editor.client, "Show them", workspace_id=world.acme))

    names = {tool["function"]["name"] for tool in agent.requests[0]["tools"]}
    assert "show_rows" not in names
    assert "query_database" in names
    assert result["steps"][0]["outcome"] == "tool.not_available"


async def test_a_database_out_of_reach_or_elsewhere_is_refused(
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    secret = await create_database(world.admin, world.general, "Secret", level_rank=20)
    body = {"question": "What is here?", "workspace_id": world.acme, "database": {"id": ""}}
    body["database"]["id"] = secret["id"]
    assert (await world.editor.client.post("/ask/stream", json=body)).status_code == 404
    body["database"]["id"] = str(uuid.uuid4())
    assert (await world.editor.client.post("/ask/stream", json=body)).status_code == 404


async def test_rows_the_person_does_not_read_never_reach_the_model(
    db: AsyncSession,
    world: World,
    agent: ScriptedAgent,  # noqa: F811
) -> None:
    database, _state, _ = await _suppliers(world)
    hidden = await create_row(world.admin, database, "Hidden supplier")
    await db.execute(update(Page).where(Page.id == uuid.UUID(hidden["id"])).values(level_rank=20))
    await db.commit()
    agent.script = [("", [("show_rows", {"filter": None})]), "All of them [1]."]

    await ask_stream(world.editor.client, "Show everything", **_from(world, database))

    [told] = tool_results(agent.requests[1])
    assert "Verdi" in told
    assert "Hidden supplier" not in told


async def test_availability_follows_the_model(
    db: AsyncSession,
    world: World,
    agent: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = f"/workspaces/{world.acme}/ask/availability"
    assert (await world.editor.client.get(url)).json() == {"agent": True}

    from syna.llm import config as llm_config

    none = llm_config.ModelEnvironment.model_construct()
    monkeypatch.setattr(llm_config, "get_environment", lambda: none)
    assert (await world.editor.client.get(url)).json() == {"agent": False}


# --- Several rows at once ---------------------------------------------------------------


async def _undo(actor: Actor, conversation, proposal_id: uuid.UUID):
    return await actor.client.post(_url(conversation, proposal_id, "undo"))


async def test_several_rows_are_changed_once_confirmed_and_put_back(
    db: AsyncSession, world: World
) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    _database, state, rows = await _suppliers(world)
    changes = [{"row_id": row["id"], "values": {"State": "Done"}} for row in rows]
    changes[0] |= {"title": "Rossi srl", "base_version": rows[0]["version"]}
    proposed = await _propose(world.editor, conversation, "update_rows", {"rows": changes})

    preview = proposed.proposal.preview
    assert [row["name"] for row in preview["rows"]] == ["Rossi", "Bianchi", "Verdi"]
    assert preview["target"]["title"] == "Suppliers"
    assert (await get_row(world.editor, rows[0]))["title"] == "Rossi"

    applied = await _apply(world.editor, conversation, proposed.proposal.id)
    assert applied.status_code == 200, applied.text
    assert applied.json()["can_undo"] is True
    assert "undo" not in applied.json()["preview"]
    done = option_id(state, "Done")
    after = [await get_row(world.editor, row) for row in rows]
    assert {row["values"][state["id"]] for row in after} == {done}
    assert after[0]["title"] == "Rossi srl"

    undone = await _undo(world.editor, conversation, proposed.proposal.id)
    assert undone.status_code == 200, undone.text
    assert (undone.json()["can_undo"], undone.json()["undone"]) == (False, True)
    back = [await get_row(world.editor, row) for row in rows]
    late = option_id(state, "Late")
    assert [row["values"].get(state["id"]) for row in back] == [late, late, None]
    assert back[0]["title"] == "Rossi"
    again = await _undo(world.editor, conversation, proposed.proposal.id)
    assert again.json()["code"] == "ask.proposal_not_undoable"


async def test_a_row_changed_since_is_not_undone(db: AsyncSession, world: World) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    _, state, rows = await _suppliers(world)
    proposed = await _propose(
        world.editor,
        conversation,
        "update_rows",
        {"rows": [{"row_id": row["id"], "values": {"State": "Done"}} for row in rows]},
    )
    assert (await _apply(world.editor, conversation, proposed.proposal.id)).status_code == 200
    await update_row(world.editor, rows[1], {state["id"]: None})

    refused = await _undo(world.editor, conversation, proposed.proposal.id)

    assert refused.status_code == 409
    assert refused.json()["code"] == "ask.proposal_undo_refused"
    assert refused.json()["params"] == {"code": "database.conflict"}
    assert (await get_row(world.editor, rows[0]))["values"][state["id"]] == option_id(state, "Done")
    listed = await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    assert listed.json()[0]["status"] == "applied"


async def test_a_row_edited_since_the_preview_makes_the_batch_stale(
    db: AsyncSession, world: World
) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    _, state, rows = await _suppliers(world)
    proposed = await _propose(
        world.editor,
        conversation,
        "update_rows",
        {"rows": [{"row_id": row["id"], "values": {"State": "Done"}} for row in rows]},
    )
    await update_row(world.editor, rows[2], {state["id"]: option_id(state, "Late")})

    refused = await _apply(world.editor, conversation, proposed.proposal.id)

    assert refused.json()["code"] == "ask.proposal_outdated"
    assert (await get_row(world.editor, rows[0]))["values"][state["id"]] == option_id(state, "Late")


async def test_a_view_and_new_rows_are_proposed_and_taken_back(
    db: AsyncSession, world: World
) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    database, _, rows = await _suppliers(world)
    view = await _propose(
        world.editor,
        conversation,
        "create_view",
        {"database_id": database["id"], "name": "By state", "config": {"group_by": "State"}},
        [],
    )
    added = await _propose(
        world.editor,
        conversation,
        "create_rows",
        {"database_id": database["id"], "rows": [{"title": "Neri"}]},
    )
    for proposed in (view, added):
        assert (await _apply(world.editor, conversation, proposed.proposal.id)).status_code == 200
    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    assert [item["name"] for item in detail["views"]][-1] == "By state"
    assert "Neri" in await titles(world.editor, database)

    for proposed in (view, added):
        undone = await _undo(world.editor, conversation, proposed.proposal.id)
        assert undone.status_code == 200, undone.text
    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    assert "By state" not in [item["name"] for item in detail["views"]]
    assert (await run_query(world.editor, database))["total"] == len(rows)


async def test_what_is_given_by_id_is_shown_by_name(db: AsyncSession, world: World) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    database, state, rows = await _suppliers(world)
    owner = await add_property(world.editor, database, "Owner", "person")
    await add_property(world.editor, database, "About", "mention")
    note = await add_property(world.editor, database, "Note", "text")
    done, me, other = option_id(state, "Done"), str(world.editor.id), rows[1]["id"]
    values = {state["id"]: done, owner["id"]: [me], "About": [f"@{me}", other], note["id"]: other}

    proposed = await _propose(
        world.editor, conversation, "update_row", {"row_id": rows[0]["id"], "values": values}
    )

    editor = (await world.editor.client.get("/auth/me")).json()["user"]["name"]
    preview = proposed.proposal.preview
    assert preview["names"] == {
        state["id"]: "State",
        f"{state['id']}:{done}": "Done",
        owner["id"]: "Owner",
        f"{owner['id']}:{me}": editor,
        f"About:@{me}": editor,
        note["id"]: "Note",
    }
    # The same id written in a text stays the text it is.
    assert preview["linked"] == [{"id": other, "name": "Bianchi", "value": f"About:{other}"}]


async def _applied(actor: Actor, conversation, tool: str, arguments: dict) -> uuid.UUID:
    proposed = await _propose(actor, conversation, tool, arguments, [])
    applied = await _apply(actor, conversation, proposed.proposal.id)
    assert applied.status_code == 200, applied.text
    return proposed.proposal.id


async def _refused(actor: Actor, conversation, proposal_id: uuid.UUID) -> None:
    refused = await _undo(actor, conversation, proposal_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "ask.proposal_undo_refused"
    assert refused.json()["params"] == {"code": "database.conflict"}


async def test_added_rows_someone_has_worked_on_are_not_taken_back(
    db: AsyncSession, world: World
) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    database, state, _ = await _suppliers(world)
    given = {"database_id": database["id"], "rows": [{"title": "Neri"}, {"title": "Gialli"}]}
    for change in ("values", "page under it"):
        added = await _applied(world.editor, conversation, "create_rows", given)
        found = (await run_query(world.editor, database))["rows"]
        row = next(row for row in reversed(found) if row["title"] == "Neri")
        if change == "values":
            await update_row(world.editor, row, {state["id"]: option_id(state, "Late")})
        else:
            made = await world.editor.client.post(
                f"/projects/{world.general}/pages", json={"title": "Notes", "parent_id": row["id"]}
            )
            assert made.status_code == 201, made.text
        await _refused(world.editor, conversation, added)
    left = await titles(world.editor, database)
    assert (left.count("Neri"), left.count("Gialli")) == (2, 2)


async def test_rows_trashed_again_since_are_not_restored(db: AsyncSession, world: World) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    database, _, rows = await _suppliers(world)
    ids = [row["id"] for row in rows[:2]]
    given = {"database_id": database["id"], "row_ids": ids}
    first = await _applied(world.editor, conversation, "trash_rows", given)
    restored = await world.editor.client.post(f"/pages/{ids[0]}/restore")
    assert restored.status_code in (200, 204), restored.text
    assert (await world.editor.client.delete(f"/pages/{ids[0]}")).status_code in (200, 204)

    await _refused(world.editor, conversation, first)
    assert await titles(world.editor, database) == ["Verdi"]


async def test_a_view_changed_since_is_not_taken_back(db: AsyncSession, world: World) -> None:
    conversation = await _conversation(db, world.editor, world.acme)
    database, _, _ = await _suppliers(world)
    given = {"database_id": database["id"], "name": "By state", "config": {"group_by": "State"}}
    made = await _applied(world.editor, conversation, "create_view", given)
    url = f"/databases/{database['id']}"
    view = (await world.editor.client.get(url)).json()["views"][-1]
    renamed = await world.editor.client.patch(
        f"/database-views/{view['id']}", json={"name": "Mine"}
    )
    assert renamed.status_code == 200, renamed.text

    await _refused(world.editor, conversation, made)
    assert (await world.editor.client.get(url)).json()["views"][-1]["name"] == "Mine"
