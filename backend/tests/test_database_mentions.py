"""The mention property: cells that name people, pages, rows, databases and days."""

import csv
import io
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.access import Reader, load_database
from syna.databases.compute import Computer, Used, row_from, rows_select
from syna.databases.models import DatabaseRow
from syna.databases.properties import Property, PropertyType, Schema, clean_value, mention_texts
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.mcp.tools import depend_on
from syna.pages.models import Page

from .conftest import Actor, Api, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    run_query,
    update_row,
)
from .mcp_support import call, connect, ok
from .test_database_page_property import page, write

DAY = "2026-03-09"


async def cell(actor: Actor, row: dict, key: str) -> list[dict[str, Any]]:
    return (await get_row(actor, row))["values"][key]


async def scene(world: World) -> SimpleNamespace:
    """A database with a mention property, and things of several projects and levels to name."""
    owner = world.owner
    database = await create_database(owner, world.general, "Decisions", level_rank=0)
    prop = await add_property(owner, database, "About", "mention")
    clients = await create_database(owner, world.general, "Clients", level_rank=0)
    return SimpleNamespace(
        database=database,
        key=prop["id"],
        clients=clients,
        client=await create_row(owner, clients, "Acme, Inc.", level_rank=0),
        handbook=await page(owner, world.general, "Handbook", icon="📘", level_rank=0),
        secret=await page(owner, world.general, "Board minutes", level_rank=20),
        elsewhere=await page(owner, world.secret, "Merger", level_rank=0),
        person=f"@{world.editor.id}",
        row=await create_row(owner, database, "Launch", level_rank=0),
    )


def test_a_mention_is_written_as_it_is_stored_or_by_its_address() -> None:
    prop = Property("m", "About", PropertyType.MENTION)
    some = str(uuid.uuid4())
    written = [
        some.upper(),
        f"syna://page/{some}",
        f"@{some}",
        f"syna://user/{some}",
        DAY,
        f"syna://date/{DAY}",
    ]
    assert clean_value(prop, written) == [some, f"@{some}", DAY]
    assert clean_value(prop, None) == []
    for wrong in (["Ada"], ["2026-02-31"], ["@me"], ["@"], [7], some, [some] * 101):
        with pytest.raises(ApiError):
            clean_value(prop, wrong)


def test_the_text_of_a_cell_splits_in_its_mentions() -> None:
    some = str(uuid.uuid4())
    text = f"@Ada Lovelace, {DAY}, Acme ({some}), Handbook"
    assert mention_texts(text) == ["@Ada Lovelace", DAY, some, "Handbook"]
    assert mention_texts(f"'@Ada, @home ({some})") == ["@Ada", some]
    # A title before one with its id is a mention of its own, never part of that title.
    assert mention_texts(f"Handbook, Plan ({some})") == ["Handbook", some]
    assert mention_texts(f"@Ada, roadmap ({some}), {some}") == ["@Ada", some, some]
    assert mention_texts("") == []


async def test_each_reader_sees_only_what_they_may_read(world: World) -> None:
    owner, editor, viewer = world.owner, world.editor, world.viewer
    s = await scene(world)
    everything = [
        s.person,
        s.handbook["id"],
        s.client["id"],
        s.clients["id"],
        DAY,
        s.secret["id"],
        s.elsewhere["id"],
    ]
    await update_row(owner, s.row, {s.key: everything})
    shown = await cell(owner, s.row, s.key)
    assert [item["id"] for item in shown] == everything
    assert [item["kind"] for item in shown] == [
        "person",
        "doc",
        "row",
        "database",
        "date",
        "doc",
        "doc",
    ]
    assert shown[1] == {"id": s.handbook["id"], "kind": "doc", "title": "Handbook", "icon": "📘"}
    for reader in (editor, viewer):
        answer = await reader.client.get(f"/database-rows/{s.row['id']}")
        assert [item["id"] for item in answer.json()["values"][s.key]] == everything[:5]
        assert "Board minutes" not in answer.text
        assert s.secret["id"] not in answer.text
        assert "Merger" not in answer.text
        assert s.elsewhere["id"] not in answer.text

    # An editor replaces what they see: what is hidden from them stays.
    await update_row(editor, s.row, {s.key: [DAY]})
    assert [item["id"] for item in await cell(owner, s.row, s.key)] == [
        DAY,
        s.secret["id"],
        s.elsewhere["id"],
    ]
    # And names only what they reach: no page above them, no stranger.
    stranger = f"@{world.outsider.id}"
    for target in (s.secret["id"], s.elsewhere["id"], str(uuid.uuid4()), stranger, "Ada"):
        assert await write(editor, s.row, {s.key: [target]}) == 422
    # What goes to the trash leaves every cell.
    await update_row(owner, s.row, {s.key: [s.handbook["id"], DAY]})
    assert (await owner.client.delete(f"/pages/{s.handbook['id']}")).status_code == 204
    assert [item["id"] for item in await cell(owner, s.row, s.key)] == [DAY]


async def test_a_table_read_before_the_column_can_fill_its_first_cell(world: World) -> None:
    s = await scene(world)
    change = {"row_id": s.row["id"], "property_id": s.key, "expected_version": 0}
    written = await world.owner.client.post(
        f"/databases/{s.database['id']}/rows/spreadsheet",
        json={"cells": [{**change, "expected_value": None, "value": [DAY]}]},
    )
    assert written.status_code == 200, written.text
    assert written.json()["skipped"] == []
    assert [item["id"] for item in await cell(world.owner, s.row, s.key)] == [DAY]


async def test_mentions_filter_without_telling_what_is_hidden(world: World) -> None:
    owner, editor = world.owner, world.editor
    s = await scene(world)
    await update_row(owner, s.row, {s.key: [s.person, s.client["id"]]})
    dated = await create_row(owner, s.database, "Dated", level_rank=0)
    await update_row(owner, dated, {s.key: [DAY]})
    hidden = await create_row(owner, s.database, "Hidden", level_rank=0)
    await update_row(owner, hidden, {s.key: [s.secret["id"]]})
    await create_row(owner, s.database, "Empty", level_rank=0)

    async def matching(actor: Actor, operator: str, value: str | None = None) -> list[str]:
        condition = {"property": s.key, "operator": operator, "value": value}
        result = await run_query(actor, s.database, filter=condition, sorts=[])
        return sorted(row["title"] for row in result["rows"])

    assert await matching(editor, "contains", s.client["id"]) == ["Launch"]
    assert await matching(editor, "contains", s.person) == ["Launch"]
    assert await matching(editor, "contains", "me") == ["Launch"]
    assert await matching(owner, "contains", "me") == []
    assert await matching(editor, "contains", DAY) == ["Dated"]
    assert await matching(owner, "contains", s.secret["id"]) == ["Hidden"]
    assert await matching(editor, "contains", s.secret["id"]) == []
    assert await matching(editor, "does_not_contain", DAY) == ["Empty", "Hidden", "Launch"]
    assert await matching(owner, "is_empty") == ["Empty"]
    assert await matching(editor, "is_empty") == ["Empty", "Hidden"]
    assert await matching(editor, "is_not_empty") == ["Dated", "Launch"]

    refused = await owner.client.post(
        f"/databases/{s.database['id']}/query",
        json={"sorts": [{"property": s.key, "direction": "ascending"}]},
    )
    assert refused.status_code == 422

    # A view saved with a page someone cannot read says neither its id nor its title.
    condition = {"property": s.key, "operator": "contains", "value": s.secret["id"]}
    view = s.database["views"][0]["id"]
    saved = await owner.client.patch(
        f"/database-views/{view}",
        json={"config": {"filter": condition}, "filter_revision": 0, "schema_version": 2},
    )
    if saved.status_code == 409:
        fresh = (await owner.client.get(f"/databases/{s.database['id']}")).json()
        saved = await owner.client.patch(
            f"/database-views/{view}",
            json={
                "config": {"filter": condition},
                "filter_revision": fresh["views"][0]["filter_revision"],
                "schema_version": fresh["schema_version"],
            },
        )
    assert saved.status_code == 200, saved.text
    seen = await editor.client.get(f"/databases/{s.database['id']}")
    assert s.secret["id"] not in seen.text
    assert "(hidden page)" in seen.text


async def test_mentions_are_exported_and_imported_as_text(world: World) -> None:
    owner, editor = world.owner, world.editor
    s = await scene(world)
    values = [s.person, s.client["id"], DAY, s.handbook["id"]]
    await update_row(owner, s.row, {s.key: [*values, s.secret["id"]]})

    async def exported(actor: Actor) -> str:
        answer = await actor.client.get(f"/databases/{s.database['id']}/export")
        assert answer.status_code == 200, answer.text
        return answer.text

    assert "Board minutes" in await exported(owner)
    text = await exported(editor)
    assert "Board minutes" not in text
    assert s.secret["id"] not in text
    record = next(csv.DictReader(io.StringIO(text)))
    person, rest = record["About"].split(", ", 1)
    # Quoted, as every cell a spreadsheet could run.
    assert person == "'@Editor"
    # Its title holds a comma, which would read as two mentions.
    assert rest == f"{s.client['id']}, {DAY}, Handbook ({s.handbook['id']})"

    copy = await create_database(owner, world.general, "Copy", level_rank=0)
    key = (await add_property(owner, copy, "About", "mention"))["id"]
    # By hand, a title is enough; one nobody can reach is counted, not told apart.
    written = f'Name,About\nBack,"{record["About"]}"\nHand,"handbook, 2026-04-01"\n'
    written += f"Lost,Board minutes\nGuess,Something ({s.secret['id']})\n"
    url = f"/databases/{copy['id']}/import"
    body = {"csv": written, "mapping": {"Name": "title"}}
    preview = await editor.client.post(url, json=body | {"dry_run": True})
    assert preview.status_code == 200, preview.text
    column = next(item for item in preview.json()["columns"] if item["name"] == "About")
    assert column["invalid"] == 2
    done = await editor.client.post(url, json=body | {"dry_run": False})
    assert done.status_code == 200, done.text
    rows = {
        row["title"]: [item["id"] for item in row["values"][key]]
        for row in (await run_query(owner, copy))["rows"]
    }
    assert rows == {
        "Back": values,
        "Hand": [s.handbook["id"], "2026-04-01"],
        "Lost": [],
        "Guess": [],
    }


async def test_agents_write_read_and_filter_mentions(api: Api, world: World) -> None:
    s = await scene(world)
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        made = await ok(
            client,
            "create_rows",
            database_id=s.database["id"],
            rows=[{"title": "Talk", "values": {"About": [s.person, s.client["id"], DAY]}}],
        )
        shown = await ok(client, "get_row", row_id=made.data["rows"][0]["id"])
        value = shown.data["row"]["values"][s.key]["value"]
        assert [(item["kind"], item["title"]) for item in value] == [
            ("person", value[0]["title"]),
            ("row", "Acme, Inc."),
            ("date", DAY),
        ]
        found = await ok(
            client,
            "query_database",
            database_id=s.database["id"],
            filter={"property": "About", "operator": "contains", "value": "@me"},
        )
        assert [row["title"] for row in found.data["rows"]] == ["Talk"]
        refused = await call(
            client,
            "create_rows",
            database_id=s.database["id"],
            rows=[{"title": "No", "values": {"About": [s.secret["id"]]}}],
        )
        assert refused.is_error
        assert "Board minutes" not in refused.text


async def test_an_answer_depends_on_what_its_mentions_name(world: World, db: AsyncSession) -> None:
    s = await scene(world)
    await update_row(world.owner, s.row, {s.key: [s.handbook["id"], s.client["id"], s.person]})
    schema = Schema((await load_database(db, uuid.UUID(s.database["id"]))).properties)
    computer = Computer(db, Reader(world.editor.principal))
    record = (await db.execute(rows_select().where(DatabaseRow.id == uuid.UUID(s.row["id"])))).one()
    text = await computer.text(row_from(record), schema, schema.require(s.key))
    assert text.startswith("Handbook, Acme, Inc., ")
    used = Used()
    used.take(computer)
    named = {uuid.UUID(s.handbook["id"]), uuid.UUID(s.client["id"])}
    assert set(used.mentions) == named
    assert named <= set(used.rows)
    noted: dict[str, list] = {"depend": [], "recheck": []}
    authorization = SimpleNamespace(
        depend=lambda model, key, **place: noted["depend"].append(key),
        recheck=lambda query, expected, refusal: noted["recheck"].append(expected),
    )
    depend_on(
        SimpleNamespace(principal=world.editor.principal, authorization=authorization),  # type: ignore[arg-type]
        used,
        uuid.UUID(world.acme),
    )
    assert named <= set(noted["depend"])
    assert any({key for key, _ in expected} == named for expected in noted["recheck"])
    assert await computer.pages_unchanged()
    # Raised above the reader's clearance meanwhile.
    async with SessionLocal.begin() as other:
        await other.execute(
            update(Page).where(Page.id == uuid.UUID(s.handbook["id"])).values(level_rank=20)
        )
    await db.rollback()
    assert not await computer.pages_unchanged()


async def test_titles_that_read_as_something_else_come_back_from_a_csv(world: World) -> None:
    at, owner = await scene(world), world.owner
    titles = ("@Editor, roadmap", "@Editor", "'Quoted", "Plan, Handbook", "Notes (old)", " ")
    named = [(await page(owner, world.general, title, level_rank=0))["id"] for title in titles]
    await update_row(owner, at.row, {at.key: named})
    text = (await owner.client.get(f"/databases/{at.database['id']}/export")).text
    body = {"csv": text, "mapping": {"Name": "title", "About": at.key}, "dry_run": False}
    done = await owner.client.post(f"/databases/{at.database['id']}/import", json=body)
    assert done.status_code == 200, done.text
    found = (await run_query(owner, at.database))["rows"]
    assert [[item["id"] for item in row["values"][at.key]] for row in found] == [named, named]


async def test_a_title_no_page_has_before_one_with_its_id_is_told(world: World) -> None:
    at, owner = await scene(world), world.owner
    given = f'Name,About\nOne,"Nowhere, Handbook ({at.handbook["id"]})"\n'
    preview = await owner.client.post(
        f"/databases/{at.database['id']}/import", json={"csv": given, "dry_run": True}
    )
    column = next(item for item in preview.json()["columns"] if item["name"] == "About")
    assert column["invalid"] == 1


async def test_a_person_who_left_stays_where_they_are_named(world: World) -> None:
    at, owner = await scene(world), world.owner
    who = await add_property(owner, at.database, "Who", "person")
    left, named = str(world.editor.id), at.person
    values = {at.key: [named], who["id"]: [left]}
    await update_row(owner, at.row, values)
    templates = f"/databases/{at.database['id']}/templates"
    template = await owner.client.post(templates, json={"name": "Usual", "values": values})
    assert template.status_code == 201, template.text
    gone = await owner.client.delete(f"/workspaces/{world.acme}/members/{left}")
    assert gone.status_code in (200, 204), gone.text

    # The same cell, with something else added to it.
    changed = {at.key: [named, DAY], who["id"]: [left, str(world.owner.id)]}
    saved = await update_row(owner, at.row, changed)
    assert [item["id"] for item in saved["values"][at.key]] == [named, DAY]
    copied = await owner.client.post(f"/database-rows/{at.row['id']}/duplicate")
    assert copied.status_code == 201, copied.text
    made = await create_row(owner, at.database, "New", template_id=template.json()["id"])
    assert [item["id"] for item in made["values"][at.key]] == [named]
    edited = await owner.client.patch(
        f"/database-templates/{template.json()['id']}", json={"values": {at.key: [named, DAY]}}
    )
    assert edited.status_code == 200, edited.text

    # Named anew, they are a stranger.
    for key, value in ((at.key, [named]), (who["id"], [left])):
        other = await create_row(owner, at.database, "Other", level_rank=0)
        refused = await owner.client.patch(
            f"/database-rows/{other['id']}", json={"values": {key: value}}
        )
        assert refused.status_code == 422, refused.text
