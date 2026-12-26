"""CSV export and import of databases."""

import csv
import io
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import rows as rows_service
from syna.databases import service
from syna.databases.access import DatabaseAccess, get_database
from syna.db import engine
from syna.errors import ApiError
from syna.memory.models import MemoryItem
from syna.pages import tasks
from syna.pages.models import Page, PageKind

from .conftest import Actor, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    option_id,
    run_query,
    titles,
    update_row,
)
from .search_support import search
from .search_support import titles as hit_titles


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


@pytest.mark.parametrize("name", ["Andrea Rossi", "Rossi, Andrea"])
async def test_import_requires_an_email_for_a_shared_person_name(
    world: World, andreas: tuple[Actor, Actor], name: str
) -> None:
    first, second = andreas
    if "," in name:
        for actor, display in [
            (first, name),
            (second, name),
            (world.admin, "Rossi"),
            (world.viewer, "Andrea"),
        ]:
            renamed = await actor.client.patch("/auth/me", json={"name": display})
            assert renamed.status_code == 200, renamed.text
    database = await create_database(world.editor, world.general)
    owner = await add_property(world.editor, database, "Owner", "person")
    url = f"/databases/{database['id']}/import"
    csv_text = f'Name,Owner\nFirst,{first.email}\nSecond,"{name}"\n'

    preview = await world.editor.client.post(url, json={"csv": csv_text})
    assert preview.status_code == 200, preview.text
    column = next(c for c in preview.json()["columns"] if c["name"] == "Owner")
    assert column["invalid"] == 1
    assert name in column["reason"]
    assert column["blocking_reason"]["code"] == "database_property.ambiguous_person"
    assert column["blocking_reason"]["params"] == {"name": name}
    assert "email" in column["reason"]
    [namesake] = column["ambiguous_people"]
    assert namesake["name"] == name
    assert set(namesake["user_ids"]) == {str(first.id), str(second.id)}

    refused = await world.editor.client.post(url, json={"csv": csv_text, "dry_run": False})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == column["reason"]
    assert await titles(world.editor, database) == []

    clarified = await world.editor.client.post(
        url, json={"csv": csv_text.replace(name, second.email), "dry_run": False}
    )
    assert clarified.status_code == 200, clarified.text
    imported = (await run_query(world.editor, database))["rows"]
    assert {r["title"]: r["values"][owner["id"]] for r in imported} == {
        "First": [str(first.id)],
        "Second": [str(second.id)],
    }


async def test_import_reads_a_shared_person_name_as_the_member_chosen_for_it(
    world: World, andreas: tuple[Actor, Actor]
) -> None:
    _first, second = andreas
    database = await create_database(world.editor, world.general)
    owner = await add_property(world.editor, database, "Owner", "person")
    url = f"/databases/{database['id']}/import"
    csv_text = "Name,Owner\nOne,Andrea Rossi\nTwo,andrea rossi\n"

    # A member without that name cannot be chosen for it.
    wrong = await world.editor.client.post(
        url, json={"csv": csv_text, "people": {"Andrea Rossi": str(world.viewer.id)}}
    )
    column = next(c for c in wrong.json()["columns"] if c["name"] == "Owner")
    assert column["blocking_reason"]["code"] == "database_property.person_choice_changed"

    people = {"Andrea Rossi": str(second.id)}
    preview = await world.editor.client.post(url, json={"csv": csv_text, "people": people})
    column = next(c for c in preview.json()["columns"] if c["name"] == "Owner")
    assert (column["blocking_reason"], column["ambiguous_people"], column["invalid"]) == (
        None,
        [],
        0,
    )

    done = await world.editor.client.post(
        url, json={"csv": csv_text, "people": people, "dry_run": False}
    )
    assert done.status_code == 200, done.text
    imported = (await run_query(world.editor, database))["rows"]
    assert {r["title"]: r["values"][owner["id"]] for r in imported} == {
        "One": [str(second.id)],
        "Two": [str(second.id)],
    }


async def test_import_asks_again_when_the_chosen_namesake_changed_name(
    world: World, andreas: tuple[Actor, Actor]
) -> None:
    first, second = andreas
    database = await create_database(world.editor, world.general)
    await add_property(world.editor, database, "Owner", "person")
    url = f"/databases/{database['id']}/import"
    csv_text = "Name,Owner\nOne,Andrea Rossi\n"
    people = {"Andrea Rossi": str(second.id)}
    preview = await world.editor.client.post(url, json={"csv": csv_text, "people": people})
    assert preview.json()["columns"][1]["blocking_reason"] is None

    # Between the preview and the import, the chosen one renames: the other is left alone
    # with the name, and the import does not settle on them.
    renamed = await second.client.patch("/auth/me", json={"name": "Andrea Bianchi"})
    assert renamed.status_code == 200, renamed.text
    refused = await world.editor.client.post(
        url, json={"csv": csv_text, "people": people, "dry_run": False}
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "database_property.person_choice_changed"
    assert await titles(world.editor, database) == []
    # The preview asks again, offering whoever still has the name.
    again = await world.editor.client.post(url, json={"csv": csv_text, "people": people})
    column = again.json()["columns"][1]
    assert column["blocking_reason"]["code"] == "database_property.person_choice_changed"
    assert column["ambiguous_people"] == [{"name": "Andrea Rossi", "user_ids": [str(first.id)]}]


async def test_import_reads_a_shared_name_in_a_mention_as_the_member_chosen_for_it(
    world: World, andreas: tuple[Actor, Actor]
) -> None:
    _first, second = andreas
    database = await create_database(world.editor, world.general)
    about = await add_property(world.editor, database, "About", "mention")
    url = f"/databases/{database['id']}/import"
    body = {"csv": 'Name,About\nOne,"@Andrea Rossi, 2026-03-09"\n'}

    asked = await world.editor.client.post(url, json=body)
    column = next(c for c in asked.json()["columns"] if c["name"] == "About")
    assert [entry["name"] for entry in column["ambiguous_people"]] == ["Andrea Rossi"]

    body |= {"people": {"Andrea Rossi": str(second.id)}, "dry_run": False}
    done = await world.editor.client.post(url, json=body)
    assert done.status_code == 200, done.text
    [row] = (await run_query(world.editor, database))["rows"]
    named = [item["id"] for item in row["values"][about["id"]]]
    assert named == [f"@{second.id}", "2026-03-09"]


async def test_person_columns_share_one_lookup_and_preserve_distinct_emails(
    world: World, api, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await api.join(world.owner, world.acme, "gross@example.com")
    second = await api.join(world.owner, world.acme, "groß@example.com")
    database = await create_database(world.editor, world.general)
    owner = await add_property(world.editor, database, "Owner", "person")
    reviewer = await add_property(world.editor, database, "Reviewer", "person")
    source = await add_property(world.editor, database, "Source", "text")
    text = "Name,Owner,Reviewer,Source\n"
    for actor in (first, second):
        email = actor.email.replace("gro", "GRO")
        text += f"{actor.id},{email},{email},{email}\n"
    lookup = AsyncMock(wraps=service.member_lookup)
    monkeypatch.setattr(service, "member_lookup", lookup)
    for dry_run in (True, False):
        response = await world.editor.client.post(
            f"/databases/{database['id']}/import", json={"csv": text, "dry_run": dry_run}
        )
        assert response.status_code == 200, response.text
        lookup.assert_awaited_once()
        lookup.reset_mock()

    converted = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{source['id']}/convert", json={"type": "person"}
    )
    assert converted.status_code == 200, converted.text
    records = (await run_query(world.editor, database))["rows"]
    assert {row["title"] for row in records} == {str(first.id), str(second.id)}
    for row in records:
        for prop in (owner, reviewer, source):
            assert row["values"][prop["id"]] == [row["title"]]


async def test_export_preserves_person_whose_name_is_another_members_email(world: World) -> None:
    renamed = await world.viewer.client.patch("/auth/me", json={"name": world.admin.email})
    assert renamed.status_code == 200, renamed.text
    database = await create_database(world.editor, world.general)
    owner = await add_property(world.editor, database, "Owner", "person")
    intended = [str(world.viewer.id), str(world.admin.id)]
    # Another display name also collides with the comma-separated fallback IDs.
    renamed = await world.owner.client.patch("/auth/me", json={"name": ", ".join(intended)})
    assert renamed.status_code == 200, renamed.text
    await create_row(world.editor, database, "Original", values={owner["id"]: intended})

    url = f"/databases/{database['id']}"
    exported = await world.editor.client.get(f"{url}/export")
    assert exported.status_code == 200
    imported = await world.editor.client.post(
        f"{url}/import", json={"csv": exported.text, "dry_run": False}
    )
    assert imported.status_code == 200, imported.text
    records = (await run_query(world.editor, database))["rows"]
    assert [row["values"][owner["id"]] for row in records] == [intended, intended]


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
    assert columns["Score"]["blocking_reason"] is None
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


def csv_of(rows: list[list[str]]) -> str:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()


async def test_import_writes_rows_in_batches(world: World) -> None:
    projects = await create_database(world.editor, world.general, "Projects")
    apollo = await create_row(world.editor, projects, "Apollo")
    database = await create_database(world.editor, world.general, "Tasks")
    await add_property(world.editor, database, "Hours", "number")
    await add_property(world.editor, database, "Owner", "person")
    await add_property(world.editor, database, "Ref", "unique_id")
    await add_property(world.editor, database, "Project", "relation", database_id=projects["id"])
    count = 300
    body = csv_of(
        [["Name", "Hours", "Owner", "Project"]]
        + [[f"Row {i}", str(i), "admin@example.com", "Apollo"] for i in range(count)]
    )
    statements = 0

    def counted(*_: object) -> None:
        nonlocal statements
        statements += 1

    event.listen(engine.sync_engine, "before_cursor_execute", counted)
    try:
        done = await world.editor.client.post(
            f"/databases/{database['id']}/import", json={"csv": body, "dry_run": False}
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", counted)

    assert done.status_code == 200, done.text
    assert done.json()["created"] == count
    # A page and an audit event per row, the rest once: it was about 34 statements per row.
    assert statements < 3 * count + 60
    result = await run_query(world.editor, database, limit=200)
    assert result["total"] == count
    # In the order of the file, numbered one after the other, with their values.
    assert [row["title"] for row in result["rows"]] == [f"Row {i}" for i in range(200)]
    detail = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    ref = next(p for p in detail["properties"] if p["type"] == "unique_id")
    hours = next(p for p in detail["properties"] if p["name"] == "Hours")
    owner = next(p for p in detail["properties"] if p["name"] == "Owner")
    project = next(p for p in detail["properties"] if p["name"] == "Project")
    assert [row["values"][ref["id"]] for row in result["rows"]] == list(range(1, 201))
    last = result["rows"][-1]["values"]
    assert last[hours["id"]] == 199
    assert last[owner["id"]] == [str(world.admin.id)]
    assert [item["id"] for item in last[project["id"]]] == [apollo["id"]]
    # The next row made by hand continues the numbering.
    later = await create_row(world.editor, database, "Later")
    assert later["values"][ref["id"]] == count + 1


async def test_a_batch_of_rows_is_checked_row_by_row(world: World, db: AsyncSession) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    owner = await add_property(world.editor, database, "Owner", "person")
    database_id = uuid.UUID(database["id"])

    async def access(actor: Actor) -> DatabaseAccess:
        return await get_database(db, actor.principal, database_id)

    good = {owner["id"]: [str(world.admin.id)]}
    stranger = {owner["id"]: [str(world.outsider.id)]}
    for entries in (
        [("Fine", {}), ("Fine too", good), ("Bad", stranger)],
        [("Fine", {}), ("Odd", {"nope": 1})],
    ):
        with pytest.raises(ApiError) as refused:
            await rows_service.create_rows(
                db, world.editor.principal, await access(world.editor), entries
            )
        assert refused.value.status_code == 422
        await db.rollback()
        assert await titles(world.editor, database) == []

    # Viewers cannot create rows, and an empty batch creates none.
    with pytest.raises(ApiError):
        await rows_service.create_rows(
            db, world.viewer.principal, await access(world.viewer), [("x", {})]
        )
    await db.rollback()
    editor = await access(world.editor)
    assert await rows_service.create_rows(db, world.editor.principal, editor, []) == []
    ids = await rows_service.create_rows(
        db, world.editor.principal, editor, [("One", {}), ("Two", good)]
    )
    await db.commit()
    assert len(ids) == 2
    assert await titles(world.editor, database) == ["One", "Two"]


async def test_an_import_has_a_row_limit(world: World) -> None:
    database = await create_database(world.editor, world.general)
    url = f"/databases/{database['id']}/import"
    rows = [["Name"]] + [[f"R{i}"] for i in range(5001)]

    refused = await world.editor.client.post(url, json={"csv": csv_of(rows), "dry_run": False})

    assert refused.status_code == 422
    assert await titles(world.editor, database) == []
    allowed = await world.editor.client.post(url, json={"csv": csv_of(rows[:6]), "dry_run": False})
    assert allowed.json()["created"] == 5


async def test_imported_rows_reach_the_memory_by_the_sweeper(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general, "Suppliers")
    await add_property(world.editor, database, "Notes", "text")
    body = csv_of([["Name", "Notes"], ["Acme Farms", "organic watercress"]])

    done = await world.editor.client.post(
        f"/databases/{database['id']}/import", json={"csv": body, "dry_run": False}
    )
    assert done.json()["created"] == 1

    # Marked for the mirror, which nobody can read before it exists.
    row = await db.scalar(
        select(Page).where(Page.parent_id == uuid.UUID(database["id"]), Page.kind == PageKind.ROW)
    )
    assert row is not None
    assert row.memory_sync_requested_at is not None
    mirrors = await db.scalar(
        select(func.count()).select_from(MemoryItem).where(MemoryItem.external_id == str(row.id))
    )
    assert mirrors == 0
    assert hit_titles(await search(world.editor.client, "watercress")) == []
    row_id = row.id
    await db.rollback()

    await tasks.sync_memory.func(page_id=str(row_id))

    assert hit_titles(await search(world.editor.client, "watercress")) == ["Acme Farms"]
    assert hit_titles(await search(world.viewer.client, "watercress")) == []
