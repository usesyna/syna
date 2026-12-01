"""The page property: rows that point at standalone pages of their project."""

import csv
import io
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.compute import Computer, Used
from syna.databases.models import DatabaseRow
from syna.db import SessionLocal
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
from .mcp_support import connect, ok
from .test_page_memory import mirror_of, settle


async def page(actor: Actor, project_id: str, title: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def write(actor: Actor, row: dict, values: dict) -> int:
    current = await get_row(actor, row)
    response = await actor.client.patch(
        f"/database-rows/{row['id']}",
        json={"base_version": current["version"], "values": values},
    )
    return response.status_code


async def test_page_cells_name_readable_pages_of_the_project_only(world: World) -> None:
    owner, editor, viewer = world.owner, world.editor, world.viewer
    database = await create_database(owner, world.general, level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    assert prop["type"] == "page"
    assert prop["config"] == {}
    public = await page(owner, world.general, "Handbook", icon="📘", level_rank=0)
    internal = await page(owner, world.general, "Plan", level_rank=10)
    secret = await page(owner, world.general, "Board minutes", level_rank=20)
    row = await create_row(owner, database, "Launch", level_rank=0)
    key = prop["id"]

    await update_row(owner, row, {key: [public["id"], internal["id"], secret["id"]]})
    assert [item["title"] for item in (await get_row(owner, row))["values"][key]] == [
        "Handbook",
        "Plan",
        "Board minutes",
    ]
    assert (await get_row(editor, row))["values"][key] == [
        {"id": public["id"], "title": "Handbook", "icon": "📘"},
        {"id": internal["id"], "title": "Plan", "icon": None},
    ]
    assert [item["id"] for item in (await get_row(viewer, row))["values"][key]] == [public["id"]]

    # An editor replaces what it sees: the page hidden from it stays.
    await update_row(editor, row, {key: [internal["id"]]})
    assert [item["id"] for item in (await get_row(owner, row))["values"][key]] == [
        internal["id"],
        secret["id"],
    ]

    # Only standalone pages of the project the editor can read.
    other_row = await create_row(owner, database, "Other")
    elsewhere = await page(owner, world.secret, "Elsewhere")
    trashed = await page(owner, world.general, "Old")
    assert (await owner.client.delete(f"/pages/{trashed['id']}")).status_code == 204
    for target in (secret["id"], elsewhere["id"], trashed["id"], other_row["id"], database["id"]):
        assert await write(editor, row, {key: [target]}) == 422
    assert await write(editor, row, {key: ["not an id"]}) == 422

    # A trashed page leaves the cell of every reader.
    assert (await owner.client.delete(f"/pages/{internal['id']}")).status_code == 204
    assert [item["id"] for item in (await get_row(owner, row))["values"][key]] == [secret["id"]]


async def test_page_cells_filter_but_do_not_sort(world: World) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    key = prop["id"]
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    secret = await page(owner, world.general, "Board minutes", level_rank=20)
    linked = await create_row(owner, database, "Linked")
    hidden = await create_row(owner, database, "Hidden link")
    await create_row(owner, database, "Empty")
    await update_row(owner, linked, {key: [handbook["id"]]})
    await update_row(owner, hidden, {key: [secret["id"]]})

    async def matching(actor: Actor, operator: str, value: str | None = None) -> list[str]:
        condition = {"property": key, "operator": operator, "value": value}
        result = await run_query(actor, database, filter=condition, sorts=[])
        return sorted(row["title"] for row in result["rows"])

    assert await matching(editor, "contains", handbook["id"]) == ["Linked"]
    assert await matching(editor, "does_not_contain", handbook["id"]) == ["Empty", "Hidden link"]
    # A page the reader cannot read is never found, and a cell of only hidden pages is empty.
    assert await matching(editor, "contains", secret["id"]) == []
    assert await matching(editor, "is_empty") == ["Empty", "Hidden link"]
    assert await matching(owner, "is_not_empty") == ["Hidden link", "Linked"]

    response = await owner.client.post(
        f"/databases/{database['id']}/query",
        json={"sorts": [{"property": key, "direction": "ascending"}]},
    )
    assert response.status_code == 422


async def test_page_cells_import_by_title_and_export_readable_titles(world: World) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    plan = await page(owner, world.general, "Plan", level_rank=0)
    await page(owner, world.general, "Board minutes", level_rank=20)
    await page(owner, world.secret, "Elsewhere")

    body = io.StringIO()
    csv.writer(body).writerows(
        [
            ["Name", "Docs"],
            ["Both", "Handbook, plan"],
            ["Hidden", "Board minutes"],
            ["Other project", "Elsewhere"],
        ]
    )
    preview = await editor.client.post(
        f"/databases/{database['id']}/import", json={"csv": body.getvalue(), "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    column = next(item for item in preview.json()["columns"] if item["name"] == "Docs")
    assert column["invalid"] == 2
    done = await editor.client.post(
        f"/databases/{database['id']}/import", json={"csv": body.getvalue(), "dry_run": False}
    )
    assert done.status_code == 200, done.text
    result = await run_query(editor, database)
    cells = {row["title"]: row["values"].get(prop["id"]) for row in result["rows"]}
    assert [item["id"] for item in cells["Both"]] == [handbook["id"], plan["id"]]
    assert cells["Hidden"] == []
    assert cells["Other project"] == []

    exported = (await editor.client.get(f"/databases/{database['id']}/export")).text
    records = list(csv.reader(io.StringIO(exported)))
    docs = records[0].index("Docs")
    assert {record[0]: record[docs] for record in records[1:]}["Both"] == (
        f"Handbook ({handbook['id']}), Plan ({plan['id']})"
    )


async def test_the_picker_lists_readable_pages_of_the_project(world: World) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, level_rank=0)
    await create_row(owner, database, "Plan row")
    roadmap = await page(owner, world.general, "Roadmap", level_rank=0)
    plan = await page(owner, world.general, "Plan", level_rank=0)
    await page(owner, world.general, "Plan of the board", level_rank=20)
    await page(owner, world.secret, "Plan elsewhere")
    path = f"/databases/{database['id']}/linkable-pages"

    listed = await editor.client.get(path)
    assert listed.status_code == 200, listed.text
    assert {item["id"] for item in listed.json()} == {roadmap["id"], plan["id"]}
    found = await editor.client.get(path, params={"q": "pla"})
    assert [item["title"] for item in found.json()] == ["Plan"]
    assert (await world.outsider.client.get(path)).status_code == 404

    # A choice made earlier is found by id past the first results, and only when linkable.
    for index in range(35):
        await page(owner, world.general, f"Note {index}", level_rank=0)
    first = await editor.client.get(path)
    assert len(first.json()) == 30
    assert roadmap["id"] not in {item["id"] for item in first.json()}
    board = await page(owner, world.general, "Board plan", level_rank=20)
    chosen = await editor.client.get(
        path, params={"ids": [roadmap["id"], board["id"], database["id"]], "q": "zzz"}
    )
    assert chosen.status_code == 200, chosen.text
    assert [item["title"] for item in chosen.json()] == ["Roadmap"]


async def test_rows_that_name_a_page_are_among_its_readable_backlinks(
    world: World, db: AsyncSession
) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    open_row = await create_row(owner, database, "Open row", level_rank=0)
    secret_row = await create_row(owner, database, "Secret row", level_rank=20)
    await create_row(owner, database, "Unrelated", level_rank=0)
    for row in (open_row, secret_row):
        await update_row(owner, row, {prop["id"]: [handbook["id"]]})

    await settle(handbook["id"], ["How we work"])
    mirror = await mirror_of(db, handbook["id"])
    assert mirror is not None

    async def backlinks(actor: Actor) -> list[str]:
        response = await actor.client.get(f"/pages/{handbook['id']}/backlinks")
        assert response.status_code == 200, response.text
        # The page and its memory mirror are one target.
        mirrored = await actor.client.get(f"/memory/items/{mirror.id}/backlinks")
        assert mirrored.status_code == 200, mirrored.text
        assert mirrored.json() == response.json()
        return sorted(item["title"] for item in response.json())

    assert await backlinks(owner) == ["Open row", "Secret row"]
    assert await backlinks(editor) == ["Open row"]
    # A deleted property no longer links.
    removed = await owner.client.delete(f"/databases/{database['id']}/properties/{prop['id']}")
    assert removed.status_code == 200, removed.text
    assert await backlinks(owner) == []


async def move(actor: Actor, item: dict, project_id: str) -> None:
    response = await actor.client.post(
        f"/pages/{item['id']}/move",
        json={"project_id": project_id, "parent_id": None, "confirm_widening": True},
    )
    assert response.status_code == 200, response.text


async def test_a_page_or_a_database_moved_to_another_project_unlinks_for_every_reader(
    world: World,
) -> None:
    owner = world.owner
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    key = prop["id"]
    titles = await add_property(owner, database, "Titles", "formula", expression='prop("Docs")')
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    plan = await page(owner, world.general, "Plan", level_rank=0)
    row = await create_row(owner, database, "Launch", level_rank=0)
    await update_row(owner, row, {key: [handbook["id"], plan["id"]]})
    template = await owner.client.post(
        f"/databases/{database['id']}/templates",
        json={"name": "Linked", "values": {key: [handbook["id"], plan["id"]]}},
    )
    assert template.status_code == 201, template.text

    async def shown() -> dict:
        cell = (await get_row(owner, row))["values"]
        exported = (await owner.client.get(f"/databases/{database['id']}/export")).text
        templates = (await owner.client.get(f"/databases/{database['id']}/templates")).json()
        found = await run_query(
            owner,
            database,
            filter={"property": key, "operator": "contains", "value": handbook["id"]},
        )
        return {
            "cell": [item["id"] for item in cell[key]],
            "formula": cell[titles["id"]],
            "export": exported,
            "template": templates[0]["values"].get(key, []),
            "found": [item["id"] for item in found["rows"]],
        }

    # The owner reads both projects: the moved page is still readable, just elsewhere.
    await move(owner, handbook, world.secret)
    after = await shown()
    assert after["cell"] == [plan["id"]]
    assert "Handbook" not in str(after["formula"])
    assert "Handbook" not in after["export"]
    assert handbook["id"] not in after["export"]
    assert after["template"] == [plan["id"]]
    assert after["found"] == []
    # A copy of the row does not take it, and an edit keeps it as a link it cannot see.
    copied = await owner.client.post(f"/database-rows/{row['id']}/duplicate")
    assert copied.status_code in (200, 201), copied.text
    copy = await get_row(owner, {"id": copied.json()["id"]})
    assert [item["id"] for item in copy["values"].get(key, [])] == [plan["id"]]
    await update_row(owner, row, {key: [plan["id"]]})
    # Back in the project, the link it kept shows again.
    await move(owner, handbook, world.general)
    assert (await shown())["cell"] == [plan["id"], handbook["id"]]

    # The database moved away: its rows no longer name the pages it left behind.
    await move(owner, database, world.secret)
    after = await shown()
    assert after["cell"] == []
    assert "Plan" not in str(after["formula"])
    assert after["template"] == []
    assert after["found"] == []
    empty = await run_query(owner, database, filter={"property": key, "operator": "is_empty"})
    assert [item["title"] for item in empty["rows"]] == ["Launch", "Launch"]


async def test_an_export_reads_cells_naming_more_pages_than_a_statement_takes(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    rows = [await create_row(owner, database, f"Row {index}") for index in range(2)]
    # Written past the API, which takes 100 at a time: 70,000 distinct ids in all.
    for index, row in enumerate(rows):
        named = [str(uuid.uuid4()) for _ in range(35_000)]
        if index == 0:
            named.append(handbook["id"])
        await db.execute(
            update(DatabaseRow)
            .where(DatabaseRow.id == row["id"])
            .values(values={prop["id"]: named})
        )
    await db.commit()

    exported = await owner.client.get(f"/databases/{database['id']}/export")
    assert exported.status_code == 200, exported.text
    records = list(csv.reader(io.StringIO(exported.text)))
    docs = records[0].index("Docs")
    assert {record[0]: record[docs] for record in records[1:]} == {
        "Row 0": f"Handbook ({handbook['id']})",
        "Row 1": "",
    }


async def test_links_hidden_from_an_editor_do_not_count_against_its_choice(world: World) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    key = prop["id"]
    hidden = [
        (await page(owner, world.general, f"Minutes {index}", level_rank=20))["id"]
        for index in range(100)
    ]
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    row = await create_row(owner, database, "Launch", level_rank=0)
    await update_row(owner, row, {key: hidden})

    # The cell looks empty to the editor, and takes a link like any empty cell.
    assert (await get_row(editor, row))["values"][key] == []
    assert await write(editor, row, {key: [handbook["id"]]}) == 200
    stored = [item["id"] for item in (await get_row(owner, row))["values"][key]]
    assert stored == [handbook["id"], *hidden]
    # What one chooses is still at most 100 pages.
    assert await write(owner, row, {key: stored}) == 422


async def test_an_export_imports_back_to_the_same_pages(world: World) -> None:
    owner = world.owner
    source = await create_database(owner, world.general, "Tasks", level_rank=0)
    target = await create_database(owner, world.general, "Copy", level_rank=0)
    key = (await add_property(owner, source, "Docs", "page"))["id"]
    copied_key = (await add_property(owner, target, "Docs", "page"))["id"]
    plan = await page(owner, world.general, "Plan, Q1", level_rank=0)
    older = await page(owner, world.general, "Brief", level_rank=0)
    newer = await page(owner, world.general, "Brief", level_rank=0)
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    linked = {
        "Comma": [plan["id"]],
        "Newer": [newer["id"]],
        "Plain": [older["id"], handbook["id"]],
    }
    for title, ids in linked.items():
        await update_row(owner, await create_row(owner, source, title), {key: ids})

    exported = (await owner.client.get(f"/databases/{source['id']}/export")).text
    records = list(csv.reader(io.StringIO(exported)))
    docs = records[0].index("Docs")
    cells = {record[0]: record[docs] for record in records[1:]}
    assert cells["Comma"] == f"Plan, Q1 ({plan['id']})"
    assert cells["Newer"] == f"Brief ({newer['id']})"
    assert cells["Plain"] == f"Brief ({older['id']}), Handbook ({handbook['id']})"

    done = await owner.client.post(
        f"/databases/{target['id']}/import", json={"csv": exported, "dry_run": False}
    )
    assert done.status_code == 200, done.text
    result = await run_query(owner, target)
    imported = {
        row["title"]: [item["id"] for item in row["values"][copied_key]] for row in result["rows"]
    }
    assert imported == linked

    # An id that is not a readable page of the project is not taken.
    secret = await page(owner, world.general, "Board minutes", level_rank=20)
    body = f"Name,Docs\nHidden,{secret['id']}\n"
    preview = await world.editor.client.post(
        f"/databases/{target['id']}/import", json={"csv": body, "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    column = next(item for item in preview.json()["columns"] if item["name"] == "Docs")
    assert column["invalid"] == 1


async def test_a_link_stored_by_a_reader_with_more_access_leaves_nothing_for_another(
    api: Api, world: World
) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    prop = await add_property(owner, database, "Docs", "page")
    titles = await add_property(owner, database, "Titles", "formula", expression='prop("Docs")')
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    minutes = await page(owner, world.general, "Board minutes", level_rank=20)
    # At the editor's level, but in the audience of its author alone.
    notes = await page(owner, world.general, "Private notes", level_rank=0, private=True)
    row = await create_row(owner, database, "Launch", level_rank=0)
    await update_row(owner, row, {prop["id"]: [handbook["id"], minutes["id"], notes["id"]]})
    assert len((await get_row(owner, row))["values"][prop["id"]]) == 3

    detail = await editor.client.get(f"/database-rows/{row['id']}")
    exported = await editor.client.get(f"/databases/{database['id']}/export")
    text = await editor.client.get(f"/database-rows/{row['id']}/text")
    _, created = await api.token(editor)
    async with connect(created["token"]) as client:
        markdown = await ok(client, "get_page", id=row["id"])
        listed = await ok(client, "query_database", database_id=database["id"])
    outputs = [detail.text, exported.text, text.text, markdown.dump(), listed.dump()]
    assert all("Handbook" in output for output in outputs)
    for output in outputs:
        for hidden in (minutes, notes):
            assert hidden["id"] not in output
            assert hidden["title"] not in output
    assert detail.json()["values"][titles["id"]]["value"] == ["Handbook"]


async def filtered_view(actor: Actor, database: dict, condition: dict) -> dict:
    created = await actor.client.post(
        f"/databases/{database['id']}/views",
        json={"name": "Docs", "layout": "table", "config": {"filter": {"or": [condition]}}},
    )
    assert created.status_code == 201, created.text
    return created.json()


async def saved_filter(actor: Actor, database: dict, view: dict) -> tuple[dict, str]:
    listed = await actor.client.get(f"/databases/{database['id']}/views")
    assert listed.status_code == 200, listed.text
    [config] = [item["config"] for item in listed.json() if item["id"] == view["id"]]
    return config["filter"], listed.text


async def test_a_saved_filter_hides_a_page_moved_out_of_the_project(api: Api, world: World) -> None:
    owner = world.owner
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    key = (await add_property(owner, database, "Docs", "page"))["id"]
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    condition = {"property": key, "operator": "contains", "value": handbook["id"]}
    view = await filtered_view(owner, database, condition)

    # The owner still reads the page in the other project, but the rows no longer find it.
    await move(owner, handbook, world.secret)
    shown, listed = await saved_filter(owner, database, view)
    _, created = await api.token(owner)
    async with connect(created["token"]) as client:
        described = await ok(client, "get_database", id=database["id"])
    for text in (listed, described.dump()):
        assert handbook["id"] not in text
        assert "(hidden page)" in text

    # Edited, the condition comes back as it was saved.
    schema_version = (await owner.client.get(f"/databases/{database['id']}")).json()[
        "schema_version"
    ]
    edited = {"property": key, "operator": "is_empty"}
    kept = await owner.client.patch(
        f"/database-views/{view['id']}",
        json={
            "config": {"filter": {"or": [shown["or"][0], edited]}},
            "filter_revision": view["filter_revision"],
            "schema_version": schema_version,
        },
    )
    assert kept.status_code == 200, kept.text
    assert handbook["id"] not in kept.text
    await move(owner, handbook, world.general)
    shown, _ = await saved_filter(owner, database, view)
    assert shown["or"] == [condition, {**edited, "value": None}]


async def test_a_suspended_filter_hides_its_page_even_once_purged(api: Api, world: World) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    key = (await add_property(owner, database, "Docs", "page"))["id"]
    minutes = await page(owner, world.general, "Board minutes", level_rank=20)
    view = await filtered_view(
        owner, database, {"property": key, "operator": "contains", "value": minutes["id"]}
    )
    converted = await owner.client.post(
        f"/databases/{database['id']}/properties/{key}/convert", json={"type": "text"}
    )
    assert converted.status_code == 200, converted.text

    async def shown_to_editor() -> list[str]:
        shown, listed = await saved_filter(editor, database, view)
        _, created = await api.token(editor)
        async with connect(created["token"]) as client:
            described = await ok(client, "get_database", id=database["id"])
        texts = [listed, described.dump()]
        assert all(minutes["id"] not in text for text in texts)
        assert shown["or"][0]["needs_repair"] is True
        return [shown["or"][0]["value"], *("(hidden page)" in text for text in texts)]

    assert await shown_to_editor() == ["(hidden page)", True, True]
    assert (await owner.client.delete(f"/pages/{minutes['id']}")).status_code == 204
    assert (await world.admin.client.post(f"/pages/{minutes['id']}/purge")).status_code == 204
    assert await shown_to_editor() == ["(hidden page)", True, True]


async def test_a_view_filter_tried_with_a_hidden_page_finds_what_the_saved_one_finds(
    world: World,
) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    key = (await add_property(owner, database, "Docs", "page"))["id"]
    minutes = await page(owner, world.general, "Board minutes", level_rank=20)
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    for title, linked in (("Minutes", minutes), ("Handbook", handbook)):
        await update_row(owner, await create_row(owner, database, title), {key: [linked["id"]]})
    await create_row(owner, database, "Empty")
    view = await filtered_view(
        owner, database, {"property": key, "operator": "contains", "value": minutes["id"]}
    )
    shown, _ = await saved_filter(editor, database, view)
    hidden = shown["or"][0]
    assert hidden["value"] == "(hidden page)"

    async def tried(actor: Actor, condition: dict) -> list[str]:
        result = await run_query(
            actor, database, view_id=view["id"], filter=condition, filter_mode="replace"
        )
        return sorted(row["title"] for row in result["rows"])

    # As the saved filter: the editor cannot read the page, so no row is found.
    assert await tried(editor, shown) == []
    either = {"property": key, "operator": "contains", "value": handbook["id"]}
    assert await tried(editor, {"or": [hidden, either]}) == ["Handbook"]
    assert await tried(owner, {"or": [{**hidden, "value": minutes["id"]}, either]}) == [
        "Handbook",
        "Minutes",
    ]
    # Only a condition of the view comes back: one it does not have is refused.
    refused = await editor.client.post(
        f"/databases/{database['id']}/query",
        json={
            "view_id": view["id"],
            "filter": {**hidden, "operator": "does_not_contain"},
            "filter_mode": "replace",
        },
    )
    assert refused.status_code == 422, refused.text


async def test_the_pages_an_agent_answer_names_are_checked_again_in_one_statement(
    world: World, db: AsyncSession
) -> None:
    handbook = await page(world.owner, world.general, "Handbook", level_rank=0)
    general = uuid.UUID(world.general)
    used = Used()
    # More pages than a statement takes parameters, as an is_not_empty filter can read.
    used.pages = {uuid.uuid4(): (general, 0) for _ in range(70_000)}
    used.pages[uuid.UUID(handbook["id"])] = (general, 0)
    rechecks: list[tuple[Any, frozenset]] = []
    authorization = SimpleNamespace(
        depend=lambda *args, **kwargs: None,
        recheck=lambda query, rows, refusal: rechecks.append((query, frozenset(rows))),
    )
    call: Any = SimpleNamespace(principal=world.owner.principal, authorization=authorization)

    depend_on(call, used, uuid.UUID(world.acme))
    [(query, expected)] = rechecks
    assert len(expected) == 70_001
    assert set(await db.execute(query)) == {(uuid.UUID(handbook["id"]), general)}


async def test_an_export_is_made_again_when_a_page_it_names_is_raised_meanwhile(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, "Tasks", level_rank=0)
    key = (await add_property(owner, database, "Docs", "page"))["id"]
    await add_property(owner, database, "Titles", "formula", expression='prop("Docs")')
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    plan = await page(owner, world.general, "Plan", level_rank=0)
    row = await create_row(owner, database, "Launch", level_rank=0)
    await update_row(owner, row, {key: [handbook["id"], plan["id"]]})

    prepared = Computer.prepare
    calls = 0

    async def raise_meanwhile(self: Computer, *args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        await prepared(self, *args, **kwargs)
        if calls == 1:
            # Read as the editor may, then raised above its clearance before the export leaves.
            async with SessionLocal() as other:
                await other.execute(
                    update(Page).where(Page.id == handbook["id"]).values(level_rank=20)
                )
                await other.commit()

    monkeypatch.setattr(Computer, "prepare", raise_meanwhile)
    exported = await editor.client.get(f"/databases/{database['id']}/export")
    assert exported.status_code == 200, exported.text
    assert calls == 2
    assert "Plan" in exported.text
    assert handbook["id"] not in exported.text
    assert "Handbook" not in exported.text


async def test_an_export_names_the_same_pages_for_an_importer_who_reads_more(
    world: World,
) -> None:
    owner, editor = world.owner, world.editor
    source = await create_database(owner, world.general, "Tasks", level_rank=0)
    target = await create_database(owner, world.general, "Copy", level_rank=0)
    key = (await add_property(owner, source, "Docs", "page"))["id"]
    copied_key = (await add_property(owner, target, "Docs", "page"))["id"]
    # The older "Brief" is above the editor's clearance: to it, the title names the newer.
    older = await page(owner, world.general, "Brief", level_rank=20)
    newer = await page(owner, world.general, "Brief", level_rank=0)
    await update_row(owner, await create_row(owner, source, "Launch"), {key: [newer["id"]]})

    exported = (await editor.client.get(f"/databases/{source['id']}/export")).text
    assert older["id"] not in exported
    done = await owner.client.post(
        f"/databases/{target['id']}/import", json={"csv": exported, "dry_run": False}
    )
    assert done.status_code == 200, done.text
    [row] = (await run_query(owner, target))["rows"]
    assert [item["id"] for item in row["values"][copied_key]] == [newer["id"]]

    # Written by hand, a title still names the oldest page of that title the importer reads.
    body = "Name,Docs\nBy hand,Brief\n"
    done = await owner.client.post(
        f"/databases/{target['id']}/import", json={"csv": body, "dry_run": False}
    )
    assert done.status_code == 200, done.text
    rows = (await run_query(owner, target))["rows"]
    by_hand = next(row for row in rows if row["title"] == "By hand")
    assert [item["id"] for item in by_hand["values"][copied_key]] == [older["id"]]


async def test_a_copy_takes_every_stored_link_past_what_one_chooses_at_a_time(
    world: World,
) -> None:
    owner, editor = world.owner, world.editor
    database = await create_database(owner, world.general, level_rank=0)
    key = (await add_property(owner, database, "Docs", "page"))["id"]
    hidden = [
        (await page(owner, world.general, f"Minutes {index}", level_rank=20))["id"]
        for index in range(100)
    ]
    handbook = await page(owner, world.general, "Handbook", level_rank=0)
    row = await create_row(owner, database, "Launch", level_rank=0)
    await update_row(owner, row, {key: hidden})
    assert await write(editor, row, {key: [handbook["id"]]}) == 200
    stored = [item["id"] for item in (await get_row(owner, row))["values"][key]]
    assert len(stored) == 101

    copied = await owner.client.post(f"/database-rows/{row['id']}/duplicate")
    assert copied.status_code in (200, 201), copied.text
    copy = await get_row(owner, {"id": copied.json()["id"]})
    assert [item["id"] for item in copy["values"][key]] == stored


async def test_a_csv_preview_counts_a_cell_the_import_would_refuse(world: World) -> None:
    owner = world.owner
    source = await create_database(owner, world.general, "Tasks", level_rank=0)
    target = await create_database(owner, world.general, "Copy", level_rank=0)
    key = (await add_property(owner, source, "Docs", "page"))["id"]
    copied_key = (await add_property(owner, target, "Docs", "page"))["id"]
    named = [
        (await page(owner, world.general, f"Note {index}", level_rank=20 if index < 100 else 0))[
            "id"
        ]
        for index in range(101)
    ]
    full = await create_row(owner, source, "Full")
    await update_row(owner, full, {key: named[:100]})
    await update_row(owner, await create_row(owner, source, "One"), {key: named[:1]})
    # More pages than one chooses at a time: the editor adds one to those hidden from it.
    await update_row(world.editor, full, {key: named[100:]})
    exported = (await owner.client.get(f"/databases/{source['id']}/export")).text

    preview = await owner.client.post(
        f"/databases/{target['id']}/import", json={"csv": exported, "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    column = next(item for item in preview.json()["columns"] if item["name"] == "Docs")
    assert column["invalid"] == 1
    done = await owner.client.post(
        f"/databases/{target['id']}/import", json={"csv": exported, "dry_run": False}
    )
    assert done.status_code == 200, done.text
    cells = {
        row["title"]: [item["id"] for item in row["values"][copied_key]]
        for row in (await run_query(owner, target))["rows"]
    }
    assert cells == {"Full": [], "One": named[:1]}
