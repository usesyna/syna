"""CSV export and import of databases."""

import csv
import io

from .conftest import World
from .database_support import (
    add_property,
    create_database,
    create_row,
    option_id,
    run_query,
    titles,
    update_row,
)


async def build(world: World) -> tuple[dict, dict]:
    projects = await create_database(world.editor, world.general, "Projects")
    await create_row(world.editor, projects, "Apollo")
    await create_row(world.editor, projects, "Gemini")
    database = await create_database(world.editor, world.general, "Tasks")
    props = {
        "Notes": await add_property(world.editor, database, "Notes", "text"),
        "Hours": await add_property(world.editor, database, "Hours", "number"),
        "Kind": await add_property(
            world.editor, database, "Kind", "select", options=[{"name": "Bug"}, {"name": "Idea"}]
        ),
        "Tags": await add_property(
            world.editor, database, "Tags", "multi_select", options=[{"name": "a"}, {"name": "b"}]
        ),
        "Due": await add_property(world.editor, database, "Due", "date"),
        "Done": await add_property(world.editor, database, "Done", "checkbox"),
        "Link": await add_property(world.editor, database, "Link", "url"),
        "Owner": await add_property(world.editor, database, "Owner", "person"),
        "Project": await add_property(
            world.editor, database, "Project", "relation", database_id=projects["id"]
        ),
        "Twice": await add_property(
            world.editor, database, "Twice", "formula", expression='prop("Hours") * 2'
        ),
    }
    apollo = (await run_query(world.editor, projects, search="Apollo"))["rows"][0]
    gemini = (await run_query(world.editor, projects, search="Gemini"))["rows"][0]
    await create_row(
        world.editor,
        database,
        'Fix "login", now',
        values={
            props["Notes"]["id"]: "Line one\nLine two",
            props["Hours"]["id"]: 1.5,
            props["Kind"]["id"]: "Bug",
            props["Tags"]["id"]: ["a", "b"],
            props["Due"]["id"]: {"start": "2026-11-17T09:30:00Z", "end": "2026-11-17T11:00:00Z"},
            props["Done"]["id"]: True,
            props["Link"]["id"]: "https://example.com",
            props["Owner"]["id"]: [str(world.admin.id)],
            props["Project"]["id"]: [apollo["id"], gemini["id"]],
        },
    )
    await create_row(world.editor, database, "Plan", values={props["Due"]["id"]: "2026-12-01"})
    return database, props


def parse(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


async def test_export_writes_readable_text(world: World, api) -> None:
    database, _ = await build(world)

    response = await world.editor.client.get(f"/databases/{database['id']}/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'filename="Tasks.csv"' in response.headers["content-disposition"]
    records = parse(response.text)
    assert records[0] == [
        "Name",
        "Notes",
        "Hours",
        "Kind",
        "Tags",
        "Due",
        "Done",
        "Link",
        "Owner",
        "Project",
        "Twice",
    ]
    assert records[1] == [
        'Fix "login", now',
        "Line one\nLine two",
        "1.5",
        "Bug",
        "a, b",
        "2026-11-17 09:30 → 2026-11-17 11:00",
        "Yes",
        "https://example.com",
        "Admin",
        "Apollo, Gemini",
        "3",
    ]
    assert records[2][:1] + records[2][5:7] == ["Plan", "2026-12-01", "No"]
    actions = [event["action"] for event in await api.audit(world.owner, world.acme)]
    assert "database.export" in actions


async def test_export_follows_a_view(world: World) -> None:
    database, props = await build(world)
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={
                "name": "Bugs",
                "config": {
                    "visible_properties": [props["Kind"]["id"], props["Hours"]["id"]],
                    "filter": {
                        "property": props["Kind"]["id"],
                        "operator": "equals",
                        "value": "Bug",
                    },
                },
            },
        )
    ).json()

    response = await world.editor.client.get(
        f"/databases/{database['id']}/export", params={"view_id": view["id"]}
    )
    assert parse(response.text) == [["Name", "Kind", "Hours"], ['Fix "login", now', "Bug", "1.5"]]


async def test_round_trip(world: World) -> None:
    database, _ = await build(world)
    exported = (await world.editor.client.get(f"/databases/{database['id']}/export")).text

    preview = await world.editor.client.post(
        f"/databases/{database['id']}/import", json={"csv": exported}
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert (body["applied"], body["rows"], body["created"]) == (False, 2, 0)
    actions = {column["name"]: column["action"] for column in body["columns"]}
    assert actions["Twice"] == "skip"
    assert all(action == "map" for name, action in actions.items() if name != "Twice")
    assert all(column["invalid"] == 0 for column in body["columns"])
    assert len(await titles(world.editor, database)) == 2

    done = await world.editor.client.post(
        f"/databases/{database['id']}/import", json={"csv": exported, "dry_run": False}
    )
    assert (done.json()["applied"], done.json()["created"]) == (True, 2)
    again = (await world.editor.client.get(f"/databases/{database['id']}/export")).text
    records = parse(again)
    assert records[3:] == records[1:3]


async def test_import_maps_creates_and_reports(world: World, api) -> None:
    database = await create_database(world.editor, world.general, "Contacts")
    kind = await add_property(world.editor, database, "Kind", "select", options=[{"name": "Lead"}])
    score = await add_property(world.editor, database, "Score", "number")
    csv_text = "﻿Full name,Type,Score,City\nAda,Lead,10,London\nGrace,Partner,lots,Arlington\n"

    preview = await world.editor.client.post(
        f"/databases/{database['id']}/import",
        json={
            "csv": csv_text,
            "mapping": {"Full name": "title", "Type": kind["id"]},
            "create_missing": True,
        },
    )
    columns = {column["name"]: column for column in preview.json()["columns"]}
    assert columns["Full name"]["property_id"] == "title"
    assert columns["Type"]["new_options"] == ["Partner"]
    assert columns["Score"]["invalid"] == 1
    assert (columns["City"]["action"], columns["City"]["type"]) == ("create", "text")

    done = await world.editor.client.post(
        f"/databases/{database['id']}/import",
        json={
            "csv": csv_text,
            "mapping": {"Full name": "title", "Type": kind["id"]},
            "create_missing": True,
            "dry_run": False,
        },
    )
    assert done.json()["created"] == 2
    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    city = next(p for p in detail["properties"] if p["name"] == "City")
    kind_now = next(p for p in detail["properties"] if p["id"] == kind["id"])
    rows = {row["title"]: row for row in (await run_query(world.editor, database))["rows"]}
    assert rows["Grace"]["values"][kind["id"]] == option_id(kind_now, "Partner")
    assert rows["Grace"]["values"][score["id"]] is None
    assert rows["Ada"]["values"][city["id"]] == "London"
    actions = [event["action"] for event in await api.audit(world.owner, world.acme)]
    assert "database.import" in actions


async def test_import_rejects_bad_files(world: World) -> None:
    database = await create_database(world.editor, world.general)
    url = f"/databases/{database['id']}/import"
    for body in (
        {"csv": ""},
        {"csv": "A,A\n1,2"},
        {"csv": "Nothing,Matches\n1,2"},
        {"csv": "Name\nx", "mapping": {"Name": "missing"}},
    ):
        response = await world.editor.client.post(url, json=body)
        assert response.status_code == 422, response.text


async def test_export_never_writes_a_formula(world: World) -> None:
    database = await create_database(world.editor, world.general, "=Ledger")
    notes = await add_property(world.editor, database, "+Notes", "text")
    for title, value in (
        ('=HYPERLINK("https://evil.example")', "@SUM(A1)"),
        ("-2+3", "\tcmd"),
        ("Plain", "\rreturn"),
    ):
        row = await create_row(world.editor, database, title)
        await update_row(world.editor, row, {notes["id"]: value})

    response = await world.editor.client.get(f"/databases/{database['id']}/export")
    records = parse(response.text)
    assert records[0] == ["Name", "'+Notes"]
    assert sorted(records[1:]) == sorted(
        [
            ['\'=HYPERLINK("https://evil.example")', "'@SUM(A1)"],
            ["'-2+3", "'\tcmd"],
            ["Plain", "'\rreturn"],
        ]
    )
