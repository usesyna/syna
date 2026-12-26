"""Databases: creation, properties, value validation and type changes."""

import asyncio
import uuid

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history
from syna.databases import access, rows, service
from syna.databases.models import DatabaseRow
from syna.databases.properties import PropertyType
from syna.db import SessionLocal
from syna.pages import service as pages
from syna.pages.models import Page

from .conftest import Actor, World, wait_for_waiters, wait_until_blocked
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    option_id,
    update_row,
)

# --- Databases --------------------------------------------------------------


async def test_a_database_is_a_page_with_a_title_property_and_a_table_view(world: World) -> None:
    handbook = (
        await world.editor.client.post(f"/projects/{world.general}/pages", json={"title": "Hub"})
    ).json()
    database = await create_database(
        world.editor,
        world.general,
        "Tasks",
        icon="✅",
        description="What we do",
        parent_id=handbook["id"],
        properties=[{"name": "Estimate", "type": "number", "config": {"format": "number"}}],
    )

    assert (database["title"], database["icon"], database["description"]) == (
        "Tasks",
        "✅",
        "What we do",
    )
    assert database["level_rank"] == 10
    assert database["parent_id"] == handbook["id"]
    assert database["breadcrumbs"] == [{"id": handbook["id"], "title": "Hub", "icon": None}]
    assert [(p["name"], p["type"]) for p in database["properties"]] == [
        ("Name", "title"),
        ("Estimate", "number"),
    ]
    assert [(v["name"], v["layout"]) for v in database["views"]] == [("Table", "table")]
    assert database["role"] == "editor"
    # It sits in the page tree like any page.
    children = (await world.editor.client.get(f"/pages/{handbook['id']}/children")).json()
    assert [(child["title"], child["kind"]) for child in children] == [("Tasks", "database")]

    renamed = await world.editor.client.patch(
        f"/databases/{database['id']}", json={"title": "Work", "description": "All of it"}
    )
    assert (renamed.json()["title"], renamed.json()["description"]) == ("Work", "All of it")
    listed = (await world.viewer.client.get(f"/workspaces/{world.acme}/databases")).json()
    assert [item["title"] for item in listed] == []  # level 10 is above the viewer's clearance
    listed = (await world.editor.client.get(f"/workspaces/{world.acme}/databases")).json()
    assert [item["title"] for item in listed] == ["Work"]


async def test_schema_changes_are_recorded_in_the_audit_log(world: World, api) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Secret plan", "text")
    await world.editor.client.delete(f"/databases/{database['id']}/properties/{prop['id']}")

    events = await api.audit(world.owner, world.acme)
    actions = [event["action"] for event in events]
    assert {"database.create", "database_property.create", "database_property.delete"} <= set(
        actions
    )
    # Names are content: they never reach the audit metadata.
    assert "Secret plan" not in str(events)


# --- Properties -------------------------------------------------------------


async def test_properties_are_added_renamed_reordered_deleted_and_restored(world: World) -> None:
    database = await create_database(world.editor, world.general)
    url = f"/databases/{database['id']}"
    text = await add_property(world.editor, database, "Notes", "text")
    number = await add_property(world.editor, database, "Cost", "number", format="euro")
    total = await add_property(
        world.editor, database, "Total", "formula", expression='prop("Cost") * 2'
    )

    assert number["config"] == {"format": "euro", "precision": None}
    duplicate = await world.editor.client.post(
        f"{url}/properties", json={"name": "notes", "type": "text"}
    )
    assert duplicate.status_code == 409

    # Renaming rewrites the formulas that read the property.
    renamed = await world.editor.client.patch(
        f"{url}/properties/{number['id']}", json={"name": "Price"}
    )
    assert renamed.json()["name"] == "Price"
    detail = (await world.editor.client.get(url)).json()
    formula_prop = next(p for p in detail["properties"] if p["id"] == total["id"])
    assert formula_prop["config"]["expression"] == 'prop("Price") * 2'

    moved = await world.editor.client.post(
        f"{url}/properties/{total['id']}/move", json={"before_id": text["id"]}
    )
    assert moved.status_code == 200
    detail = (await world.editor.client.get(url)).json()
    assert [p["name"] for p in detail["properties"]] == ["Name", "Total", "Notes", "Price"]

    row = await create_row(world.editor, database, "A", values={text["id"]: "keep me"})
    deleted = await world.editor.client.delete(f"{url}/properties/{text['id']}")
    assert deleted.json()["deleted_at"] is not None
    detail = (await world.editor.client.get(url)).json()
    assert [p["name"] for p in detail["deleted_properties"]] == ["Notes"]
    assert text["id"] not in (await get_row(world.editor, row))["values"]

    restored = await world.editor.client.post(f"{url}/properties/{text['id']}/restore")
    assert restored.json()["deleted_at"] is None
    assert (await get_row(world.editor, row))["values"][text["id"]] == "keep me"

    title = await world.editor.client.delete(f"{url}/properties/title")
    assert title.status_code == 422


async def test_property_configurations_are_checked(world: World) -> None:
    database = await create_database(world.editor, world.general)
    url = f"/databases/{database['id']}/properties"

    async def refused(type_: str, config: dict) -> str:
        response = await world.editor.client.post(
            url, json={"name": "x", "type": type_, "config": config}
        )
        assert response.status_code == 422, response.text
        return response.json()["detail"]

    assert "Number formats" in await refused("number", {"format": "roman"})
    assert "Colors are" in await refused("select", {"options": [{"name": "A", "color": "teal"}]})
    assert "twice" in await refused("select", {"options": [{"name": "A"}, {"name": "a"}]})
    assert "commas" in await refused("multi_select", {"options": [{"name": "a,b"}]})
    assert "Status groups" in await refused(
        "status", {"options": [{"name": "A", "group": "someday"}]}
    )
    assert "prefix" in await refused("unique_id", {"prefix": "no spaces"})
    assert "unknown property" in await refused("formula", {"expression": 'prop("Nope")'})
    assert "Formula" in await refused("formula", {"expression": "1 +"})
    assert "related database" in await refused("relation", {})
    assert "relation property" in await refused("rollup", {"function": "count"})
    assert (
        "title"
        in (await world.editor.client.post(url, json={"name": "T2", "type": "title"})).json()[
            "detail"
        ]
    )

    status_prop = await add_property(world.editor, database, "Status", "status")
    assert [(o["name"], o["group"]) for o in status_prop["config"]["options"]] == [
        ("Not started", "to_do"),
        ("In progress", "in_progress"),
        ("Done", "complete"),
    ]
    assert status_prop["config"]["default_option_id"] == status_prop["config"]["options"][0]["id"]
    row = await create_row(world.editor, database)
    assert row["values"][status_prop["id"]] == status_prop["config"]["default_option_id"]


async def test_removing_an_option_clears_it_from_rows(world: World) -> None:
    database = await create_database(world.editor, world.general)
    tags = await add_property(
        world.editor, database, "Tags", "multi_select", options=[{"name": "a"}, {"name": "b"}]
    )
    kind = await add_property(
        world.editor, database, "Kind", "select", options=[{"name": "x"}, {"name": "y"}]
    )
    row = await create_row(world.editor, database, values={tags["id"]: ["a", "b"], kind["id"]: "x"})

    kept_a = [o for o in tags["config"]["options"] if o["name"] == "a"]
    await world.editor.client.patch(
        f"/databases/{database['id']}/properties/{tags['id']}",
        json={"config": {"options": kept_a}},
    )
    await world.editor.client.patch(
        f"/databases/{database['id']}/properties/{kind['id']}",
        json={"config": {"options": [{"name": "z"}]}},
    )

    values = (await get_row(world.editor, row))["values"]
    assert values[tags["id"]] == [option_id(tags, "a")]
    assert values[kind["id"]] is None


# --- Values -----------------------------------------------------------------

VALID = [
    ("text", {}, "hello", "hello"),
    ("number", {}, 3.5, 3.5),
    ("number", {}, -2, -2),
    ("checkbox", {}, True, True),
    ("url", {}, "https://example.com/a?b=1", "https://example.com/a?b=1"),
    ("url", {}, "example.com", "example.com"),
    ("url", {}, "localhost:8080/x", "localhost:8080/x"),
    ("email", {}, "ada@example.com", "ada@example.com"),
    ("phone", {}, "+39 02 1234 5678", "+39 02 1234 5678"),
    ("date", {}, "2026-11-17", {"start": "2026-11-17", "end": None}),
    (
        "date",
        {},
        {"start": "2026-11-17T10:30:00+01:00", "end": "2026-11-17T12:00:00Z"},
        {"start": "2026-11-17T09:30:00Z", "end": "2026-11-17T12:00:00Z"},
    ),
    ("date", {}, {"start": "2026-11-17", "end": "2026-11-20"}, None),
]


@pytest.mark.parametrize(("type_", "config", "value", "stored"), VALID)
async def test_values_are_validated_and_normalized(
    world: World, type_: str, config: dict, value: object, stored: object
) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "P", type_, **config)
    row = await create_row(world.editor, database, values={prop["id"]: value})

    assert row["values"][prop["id"]] == (stored if stored is not None else value)


INVALID = [
    ("text", "x" * 10_001),
    ("text", 3),
    ("number", "3"),
    ("number", True),
    ("number", 1e16),
    ("checkbox", "yes"),
    ("url", "javascript:alert(1)"),
    ("url", "has space.com"),
    ("email", "not-an-email"),
    ("phone", "call me"),
    ("date", "17/11/2026"),
    ("date", {"start": "2026-11-17", "end": "2026-11-16"}),
    ("date", {"start": "2026-11-17", "end": "2026-11-18T10:00:00Z"}),
    ("select", "missing"),
    ("multi_select", "a"),
    ("person", ["not-a-uuid"]),
    ("person", ["7f1c2e7a-0000-4000-8000-000000000000"]),
    ("files", ["7f1c2e7a-0000-4000-8000-000000000000"]),
    ("created_time", "2026-11-17"),
    ("formula", 1),
    ("unique_id", 3),
]


@pytest.mark.parametrize(("type_", "value"), INVALID)
async def test_invalid_values_are_refused(world: World, type_: str, value: object) -> None:
    database = await create_database(world.editor, world.general)
    config = {"options": [{"name": "a"}]} if "select" in type_ else {}
    if type_ == "formula":
        config = {"expression": "1"}
    prop = await add_property(world.editor, database, "P", type_, **config)

    response = await world.editor.client.post(
        f"/databases/{database['id']}/rows", json={"title": "x", "values": {prop["id"]: value}}
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"].startswith("P")


async def test_options_people_and_titles_are_read_by_id_or_name(world: World) -> None:
    database = await create_database(world.editor, world.general)
    tags = await add_property(
        world.editor, database, "Tags", "multi_select", options=[{"name": "Red"}, {"name": "Blue"}]
    )
    owner = await add_property(world.editor, database, "Owner", "person")
    row = await create_row(
        world.editor,
        database,
        "",
        values={"Name": "From values", "Tags": ["red", option_id(tags, "Blue"), "Red"]},
    )
    assert row["title"] == "From values"
    assert row["values"][tags["id"]] == [option_id(tags, "Red"), option_id(tags, "Blue")]

    updated = await update_row(world.editor, row, {owner["id"]: [str(world.admin.id)]})
    assert updated["values"][owner["id"]] == [str(world.admin.id)]
    assert {"id": str(world.admin.id), "name": "Admin", "invited": False} in updated["users"]
    unknown = await world.editor.client.patch(
        f"/database-rows/{row['id']}",
        json={"base_version": updated["version"], "values": {"Nope": 1}},
    )
    assert unknown.status_code == 422


async def test_unique_ids_count_up_with_a_prefix(world: World) -> None:
    database = await create_database(world.editor, world.general)
    ticket = await add_property(world.editor, database, "Ticket", "unique_id", prefix="tsk")
    first = await create_row(world.editor, database, "A")
    second = await create_row(world.editor, database, "B")

    assert ticket["config"] == {"prefix": "TSK"}
    assert (first["number"], second["number"]) == (1, 2)
    assert second["values"][ticket["id"]] == 2
    text = (await world.editor.client.get(f"/database-rows/{second['id']}/text")).json()["text"]
    assert text == "B\nTicket: TSK-2"


# --- Type changes -----------------------------------------------------------


async def convert(world: World, database: dict, prop: dict, type_: str, **body) -> dict:
    url = f"/databases/{database['id']}/properties/{prop['id']}/convert"
    payload = {"type": type_, **body}
    if not body.get("dry_run") and "preview_token" not in body:
        preview = await world.editor.client.post(url, json={**payload, "dry_run": True})
        assert preview.status_code == 200, preview.text
        payload.update(preview_token=preview.json()["preview_token"], confirm_loss=True)
    response = await world.editor.client.post(url, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def test_text_to_number_reports_losses_in_a_dry_run(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Amount", "text")
    rows = [
        await create_row(world.editor, database, str(i), values={prop["id"]: value})
        for i, value in enumerate(["12", "1,500.5", "€ 3", "twelve"])
    ]
    await create_row(world.editor, database, "empty")

    preview = await convert(world, database, prop, "number", dry_run=True)
    assert (preview["applied"], preview["converted"], preview["lost"], preview["blocked"]) == (
        False,
        3,
        1,
        False,
    )
    assert (await get_row(world.editor, rows[0]))["values"][prop["id"]] == "12"

    done = await convert(
        world, database, prop, "number", preview_token=preview["preview_token"], confirm_loss=True
    )
    assert (done["applied"], done["property"]["type"]) == (True, "number")
    values = [(await get_row(world.editor, row))["values"][prop["id"]] for row in rows]
    assert values == [12, 1500.5, 3, None]


async def test_text_to_select_creates_options_and_back_to_text(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Team", "text")
    first = await create_row(world.editor, database, "1", values={prop["id"]: "Core"})
    second = await create_row(world.editor, database, "2", values={prop["id"]: "Web"})
    await create_row(world.editor, database, "3", values={prop["id"]: "core"})

    done = await convert(world, database, prop, "select")
    assert [o["name"] for o in done["property"]["config"]["options"]] == ["Core", "Web"]
    assert done["lost"] == 0
    assert (await get_row(world.editor, second))["values"][prop["id"]] == option_id(
        done["property"], "Web"
    )

    multi = await convert(world, database, done["property"], "multi_select")
    assert (await get_row(world.editor, first))["values"][prop["id"]] == [
        option_id(multi["property"], "Core")
    ]
    status_ = await convert(world, database, multi["property"], "status")
    assert {o["group"] for o in status_["property"]["config"]["options"]} == {"to_do"}
    back = await convert(world, database, status_["property"], "text")
    assert back["lost"] == 0
    assert (await get_row(world.editor, first))["values"][prop["id"]] == "Core"


@pytest.mark.parametrize(
    ("source", "value", "target", "expected", "lost"),
    [
        ("number", 0, "checkbox", False, 0),
        ("number", 4, "checkbox", True, 0),
        ("checkbox", True, "number", 1, 0),
        ("checkbox", True, "text", "Yes", 0),
        ("number", 7, "text", "7", 0),
        ("date", "2026-11-17", "text", "2026-11-17", 0),
        ("text", "2026-11-17", "date", {"start": "2026-11-17", "end": None}, 0),
        ("text", "November 17, 2026", "date", {"start": "2026-11-17", "end": None}, 0),
        ("text", "yes", "checkbox", True, 0),
        ("text", "maybe", "checkbox", False, 1),
        ("text", "https://example.com", "url", "https://example.com", 0),
        ("text", "nope", "email", None, 1),
        ("number", 3, "formula", None, 1),
    ],
)
async def test_conversions(
    world: World, source: str, value: object, target: str, expected: object, lost: int
) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "P", source)
    row = await create_row(world.editor, database, "r", values={prop["id"]: value})
    body = {"config": {"expression": "1"}} if target == "formula" else {}

    done = await convert(world, database, prop, target, **body)

    assert done["lost"] == lost
    cell = (await get_row(world.editor, row))["values"][prop["id"]]
    if target == "formula":
        assert cell == {"type": "number", "value": 1}
    else:
        assert cell == expected


async def test_person_to_text_and_back(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Owner", "person")
    row = await create_row(world.editor, database, "r", values={prop["id"]: [str(world.admin.id)]})

    await convert(world, database, prop, "text")
    assert (await get_row(world.editor, row))["values"][prop["id"]] == "Admin"
    back = await convert(world, database, prop, "person")
    assert back["lost"] == 0
    assert (await get_row(world.editor, row))["values"][prop["id"]] == [str(world.admin.id)]


async def test_option_to_person_conversion_requires_a_choice_for_a_shared_name(
    world: World, andreas: tuple[Actor, Actor]
) -> None:
    _, intended = andreas
    database = await create_database(world.editor, world.general)
    prop = await add_property(
        world.editor,
        database,
        "Owner",
        "multi_select",
        options=[{"name": "Andrea Rossi"}, {"name": "Editor"}],
    )
    andrea = option_id(prop, "Andrea Rossi")
    editor = option_id(prop, "Editor")
    row = await create_row(world.editor, database, values={prop["id"]: [editor, andrea]})
    url = f"/databases/{database['id']}/properties/{prop['id']}/convert"
    mapping = {editor: [str(world.editor.id)]}
    for partial_mapping in ({}, mapping):
        refused = await world.editor.client.post(
            url, json={"type": "person", "mapping": partial_mapping}
        )
        assert refused.status_code == 422, refused.text
        assert "Andrea Rossi" in refused.json()["detail"]
        assert (await get_row(world.editor, row))["values"][prop["id"]] == [editor, andrea]

    await convert(world, database, prop, "person", mapping={**mapping, andrea: [str(intended.id)]})
    assert (await get_row(world.editor, row))["values"][prop["id"]] == [
        str(world.editor.id),
        str(intended.id),
    ]


async def test_option_to_person_conversion_resolves_each_option_on_its_own(
    world: World, andreas: tuple[Actor, Actor]
) -> None:
    _, intended = andreas
    renamed = await world.admin.client.patch("/auth/me", json={"name": "Editor, Andrea Rossi"})
    assert renamed.status_code == 200, renamed.text
    database = await create_database(world.editor, world.general)
    prop = await add_property(
        world.editor,
        database,
        "Owner",
        "multi_select",
        options=[{"name": "Andrea Rossi"}, {"name": "Editor"}],
    )
    andrea = option_id(prop, "Andrea Rossi")
    editor = option_id(prop, "Editor")
    row = await create_row(world.editor, database, values={prop["id"]: [editor, andrea]})
    url = f"/databases/{database['id']}/properties/{prop['id']}/convert"
    refused = await world.editor.client.post(url, json={"type": "person"})
    assert refused.status_code == 422, refused.text
    assert "Andrea Rossi" in refused.json()["detail"]
    assert (await get_row(world.editor, row))["values"][prop["id"]] == [editor, andrea]

    mapping = {andrea: [str(intended.id)]}
    await convert(world, database, prop, "person", mapping=mapping)
    assert (await get_row(world.editor, row))["values"][prop["id"]] == [
        str(world.editor.id),
        str(intended.id),
    ]


async def test_option_to_person_conversion_counts_two_options_for_one_member_as_a_loss(
    world: World,
) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(
        world.editor,
        database,
        "Owner",
        "multi_select",
        options=[{"name": "Admin"}, {"name": world.admin.email}],
    )
    both = [option_id(prop, "Admin"), option_id(prop, world.admin.email)]
    row = await create_row(world.editor, database, values={prop["id"]: both})

    preview = await convert(world, database, prop, "person", dry_run=True)
    assert (preview["converted"], preview["lost"]) == (0, 1)
    await convert(
        world, database, prop, "person", preview_token=preview["preview_token"], confirm_loss=True
    )
    assert (await get_row(world.editor, row))["values"][prop["id"]] == [str(world.admin.id)]


async def test_mapped_person_conversion_counts_merged_options_as_a_loss(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(
        world.editor,
        database,
        "Owner",
        "multi_select",
        options=[{"name": "Admin"}, {"name": world.admin.email}, {"name": "Lead"}],
    )
    ids = [option_id(prop, name) for name in ("Admin", world.admin.email, "Lead")]
    row = await create_row(world.editor, database, values={prop["id"]: ids})
    mapping = {ids[2]: [str(world.editor.id)]}

    preview = await convert(world, database, prop, "person", mapping=mapping, dry_run=True)
    assert preview["lost"] == 1
    refused = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{prop['id']}/convert",
        json={"type": "person", "mapping": mapping, "preview_token": preview["preview_token"]},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "database_property.conversion_confirmation_required"
    assert (await get_row(world.editor, row))["values"][prop["id"]] == ids


async def test_automatic_person_conversion_does_not_assign_suspended_members(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Assignee", "text")
    row = await create_row(
        world.editor,
        database,
        values={prop["id"]: f"{world.admin.email}, {world.editor.email}"},
    )
    suspended = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"status": "suspended"}
    )
    assert suspended.status_code == 200, suspended.text

    preview = await convert(world, database, prop, "person", dry_run=True)
    assert (preview["converted"], preview["lost"]) == (0, 1)
    await convert(
        world, database, prop, "person", preview_token=preview["preview_token"], confirm_loss=True
    )
    assert (await get_row(world.editor, row))["values"][prop["id"]] == [str(world.editor.id)]


async def test_template_only_loss_requires_a_preview_and_confirmation(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Amount", "text")
    await create_row(world.editor, database)
    templates = f"/databases/{database['id']}/templates"
    response = await world.editor.client.post(
        templates, json={"name": "Example", "values": {prop["id"]: "soon"}}
    )
    assert response.status_code == 201, response.text

    preview = await convert(world, database, prop, "number", dry_run=True)
    assert (preview["lost"], preview["templates_lost"]) == (0, 1)
    url = f"/databases/{database['id']}/properties/{prop['id']}/convert"
    no_preview = await world.editor.client.post(url, json={"type": "number", "confirm_loss": True})
    assert no_preview.status_code == 409
    assert no_preview.json()["code"] == "database_property.conversion_preview_required"
    no_confirmation = await world.editor.client.post(
        url, json={"type": "number", "preview_token": preview["preview_token"]}
    )
    assert no_confirmation.status_code == 409
    assert no_confirmation.json()["code"] == "database_property.conversion_confirmation_required"
    assert (await world.editor.client.get(templates)).json()[0]["values"] == {prop["id"]: "soon"}
    await convert(
        world, database, prop, "number", preview_token=preview["preview_token"], confirm_loss=True
    )
    assert (await world.editor.client.get(templates)).json()[0]["values"] == {}


@pytest.mark.parametrize("target", ["status", "multi_select"])
async def test_missing_destination_options_count_as_loss(world: World, target: str) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(
        world.editor, database, "Stage", "select", options=[{"name": "Open"}, {"name": "Closed"}]
    )
    row = await create_row(world.editor, database, values={prop["id"]: "Open"})
    config = {"options": [{"id": option_id(prop, "Closed"), "name": "Closed"}]}
    preview = await convert(world, database, prop, target, config=config, dry_run=True)
    assert (preview["converted"], preview["lost"], preview["emptied"]) == (0, 1, 1)
    assert (await get_row(world.editor, row))["values"][prop["id"]] == option_id(prop, "Open")
    apply = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{prop['id']}/convert",
        json={"type": target, "config": config, "preview_token": preview["preview_token"]},
    )
    assert apply.status_code == 409
    assert apply.json()["code"] == "database_property.conversion_confirmation_required"


async def test_apply_rejects_a_preview_when_another_editor_changes_the_impact(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Estimate", "text")
    row = await create_row(world.editor, database, values={prop["id"]: "3"})
    preview = await convert(world, database, prop, "number", dry_run=True)
    assert preview["lost"] == 0
    await update_row(world.owner, row, {prop["id"]: "soon"})

    stale = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{prop['id']}/convert",
        json={"type": "number", "preview_token": preview["preview_token"], "confirm_loss": True},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "database_property.conversion_preview_required"
    assert (await get_row(world.editor, row))["values"][prop["id"]] == "soon"

    fresh = await convert(world, database, prop, "number", dry_run=True)
    assert fresh["lost"] == 1
    await convert(
        world, database, prop, "number", preview_token=fresh["preview_token"], confirm_loss=True
    )
    assert (await get_row(world.editor, row))["values"][prop["id"]] is None


async def test_mapped_conversion_previews_and_restores_exact_row_and_template_values(
    world: World, api, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(
        world.editor,
        database,
        "Assignees",
        "select",
        options=[{"name": name} for name in ("Pair", "Editor", "Unmatched")],
    )
    pid = prop["id"]
    original = [option["id"] for option in prop["config"]["options"]]
    pair, editor, unmatched = [
        await create_row(world.editor, database, f"Task {index}", values={pid: value})
        for index, value in enumerate(original)
    ]
    await create_row(world.editor, database, "Empty")
    archived = await create_row(world.editor, database, "Archived", values={pid: original[0]})
    trash = await world.editor.client.delete(f"/database-rows/{archived['id']}")
    assert trash.status_code == 204
    note = await add_property(world.editor, database, "Note", "text")
    templates = f"/databases/{database['id']}/templates"
    response = await world.editor.client.post(
        templates, json={"name": "Pair template", "values": {pid: original[0]}}
    )
    assert response.status_code == 201, response.text
    view_url = f"/databases/{database['id']}/views"
    condition = {"property": pid, "operator": "equals", "value": original[0]}
    view = await world.editor.client.post(
        view_url, json={"name": "Pairs", "config": {"filter": condition}}
    )
    assert view.status_code == 201, view.text
    view_id = view.json()["id"]

    async def saved_filter() -> dict:
        response = await world.editor.client.get(view_url)
        assert response.status_code == 200, response.text
        return next(item["config"]["filter"] for item in response.json() if item["id"] == view_id)

    reports = await create_database(world.editor, world.general, "Reports")
    links = await add_property(
        world.editor, reports, "Tasks", "relation", database_id=database["id"]
    )
    roll = await add_property(
        world.editor,
        reports,
        "Pairs",
        "rollup",
        relation_property_id=links["id"],
        target_property_id="title",
        function="count",
        filter=condition,
    )

    async def rollup_filter() -> dict:
        shown = (await world.editor.client.get(f"/databases/{reports['id']}")).json()
        return next(p["config"]["filter"] for p in shown["properties"] if p["id"] == roll["id"])

    people = [str(world.editor.id), str(world.admin.id)]
    mapping = {"pair": people}
    preview = await convert(world, database, prop, "person", mapping=mapping, dry_run=True)
    assert [preview[key] for key in ("converted", "changed", "emptied", "lost")] == [3, 2, 1, 1]
    assert not preview["applied"]
    assert preview["undo_id"] is None
    assert (await get_row(world.editor, pair))["values"][pid] == original[0]
    assert (await world.editor.client.get(templates)).json()[0]["values"][pid] == original[0]

    applied = await convert(world, database, prop, "person", mapping=mapping)
    assert applied["property"]["type"] == "person"
    assert (await get_row(world.editor, pair))["values"][pid] == people
    assert (await get_row(world.editor, editor))["values"][pid] == [str(world.editor.id)]
    assert (await get_row(world.editor, unmatched))["values"][pid] == []
    assert (await world.editor.client.get(templates)).json()[0]["values"][pid] == people
    assert await saved_filter() == {**condition, "needs_repair": True}
    assert await rollup_filter() == {**condition, "needs_repair": True}
    await update_row(world.editor, pair, {note["id"]: "Keep this edit"})
    pair_id = uuid.UUID(pair["id"])
    await db.execute(update(Page).where(Page.id == pair_id).values(memory_sync_requested_at=None))
    await db.commit()

    undo = f"/databases/{database['id']}/properties/{pid}/undo-conversion"
    restored = await world.editor.client.post(undo, json={"undo_id": applied["undo_id"]})
    assert restored.status_code == 200, restored.text
    assert restored.json() == prop
    assert [
        (await get_row(world.editor, row))["values"][pid] for row in (pair, editor, unmatched)
    ] == original
    assert (await get_row(world.editor, pair))["values"][note["id"]] == "Keep this edit"
    assert (await world.editor.client.get(templates)).json()[0]["values"][pid] == original[0]
    assert await saved_filter() == condition
    assert await rollup_filter() == condition
    assert await db.scalar(select(Page.memory_sync_requested_at).where(Page.id == pair_id))
    archived_restore = await world.editor.client.post(f"/database-rows/{archived['id']}/restore")
    assert archived_restore.status_code == 200, archived_restore.text
    assert archived_restore.json()["values"][pid] == original[0]
    repeated = await world.editor.client.post(undo, json={"undo_id": applied["undo_id"]})
    assert repeated.status_code == 409

    events = await api.audit(world.owner, world.acme)
    assert "database_property.undo_conversion" in {event["action"] for event in events}
    assert all("Pair" not in str(event["metadata"]) for event in events)


async def test_mapped_conversion_can_merge_multi_selects_and_clear_options(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(
        world.editor,
        database,
        "Tags",
        "select",
        options=[{"name": name} for name in ("Urgent", "Priority", "Support", "Obsolete")],
    )
    pid = prop["id"]
    urgent = option_id(prop, "Urgent")
    support = option_id(prop, "Support")
    row = await create_row(world.editor, database, "One", values={pid: urgent})
    cleared = await create_row(world.editor, database, "Two", values={pid: "Obsolete"})
    mapping = {urgent: ["Priority", support, "Support"], "Obsolete": []}
    applied = await convert(world, database, prop, "multi_select", mapping=mapping)
    assert (applied["changed"], applied["emptied"]) == (1, 1)
    ids = [option_id(prop, "Priority"), support]
    assert (await get_row(world.editor, row))["values"][pid] == ids
    assert (await get_row(world.editor, cleared))["values"][pid] == []

    people = [str(world.editor.id), str(world.admin.id)]
    applied = await convert(
        world,
        database,
        applied["property"],
        "person",
        mapping={"Priority": people, support: people[1:]},
    )
    assert (applied["converted"], applied["lost"]) == (1, 0)
    assert (await get_row(world.editor, row))["values"][pid] == people


async def test_mapping_rechecks_workspace_access_on_apply(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Team", "select", options=[{"name": "Core"}])
    pid = prop["id"]
    row = await create_row(world.editor, database, "One", values={pid: "Core"})
    url = f"/databases/{database['id']}/properties/{pid}/convert"
    for dry_run in (True, False):
        refused = await world.editor.client.post(
            url,
            json={
                "type": "person",
                "mapping": {"Core": [str(world.outsider.id)]},
                "dry_run": dry_run,
            },
        )
        assert refused.status_code == 422
        assert refused.json()["code"] == "database_property.mapping_person_unavailable"
        assert str(world.outsider.id) not in refused.text

    mapping = {"Core": [str(world.admin.id)]}
    await convert(world, database, prop, "person", mapping=mapping, dry_run=True)
    suspended = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"status": "suspended"}
    )
    assert suspended.status_code == 200, suspended.text
    refused = await world.editor.client.post(url, json={"type": "person", "mapping": mapping})
    assert refused.status_code == 422
    assert refused.json()["code"] == "database_property.mapping_person_unavailable"
    assert (await get_row(world.editor, row))["values"][pid] == option_id(prop, "Core")


async def test_undo_requires_full_access_and_preserves_later_cell_edits(world: World) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Team", "select", options=[{"name": "Core"}])
    pid = prop["id"]
    row = await create_row(world.editor, database, "One", values={pid: "Core"})
    updated = await create_row(world.editor, database, "Two", values={pid: "Core"})
    mapping = {"Core": [str(world.admin.id)]}
    changed = await convert(world, database, prop, "person", mapping=mapping)
    url = f"/databases/{database['id']}/properties/{pid}/undo-conversion"
    body = {"undo_id": changed["undo_id"]}
    raised = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200
    refused = await world.editor.client.post(url, json=body)
    assert refused.status_code == 403
    assert refused.json()["code"] == "database.conversion_needs_full_access"

    await update_row(world.owner, updated, {pid: [str(world.editor.id)]})
    refused = await world.owner.client.post(url, json=body)
    assert refused.status_code == 409
    assert refused.json()["code"] == "database_property.conversion_undo_conflict"
    assert (await get_row(world.owner, row))["values"][pid] == [str(world.admin.id)]
    assert (await get_row(world.owner, updated))["values"][pid] == [str(world.editor.id)]


async def test_a_conversion_that_would_hurt_rows_the_caller_cannot_read_is_refused(
    world: World,
) -> None:
    database = await create_database(world.owner, world.general, level_rank=10)
    prop = await add_property(world.owner, database, "Code", "text")
    await create_row(world.owner, database, "open", values={prop["id"]: "42"})
    await create_row(world.owner, database, "secret", values={prop["id"]: "Project Falcon"})
    secret_rows = await world.owner.client.post(
        f"/databases/{database['id']}/query", json={"search": "secret"}
    )
    secret = secret_rows.json()["rows"][0]
    raised = await world.owner.client.put(f"/pages/{secret['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200

    # The editor (clearance 10) does not read every row: previews and changes are refused.
    url = f"/databases/{database['id']}/properties/{prop['id']}/convert"
    for body in ({"type": "number", "dry_run": True}, {"type": "number"}, {"type": "select"}):
        refused = await world.editor.client.post(url, json=body)
        assert refused.status_code == 403
        assert refused.json()["code"] == "database.conversion_needs_full_access"
    assert "Project Falcon" not in str(
        (await world.editor.client.get(f"/databases/{database['id']}")).json()
    )
    # The owner reads every row and can do it by naming the options.
    done = await world.owner.client.post(
        f"/databases/{database['id']}/properties/{prop['id']}/convert",
        json={
            "type": "select",
            "config": {"options": [{"name": "42"}, {"name": "Project Falcon"}]},
        },
    )
    assert done.status_code == 200
    assert done.json()["blocked"] is False


async def test_conversions_tell_nothing_about_the_values_of_hidden_rows(world: World) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=10)
    prop = await add_property(world.owner, database, "Plan", "text")
    await create_row(world.owner, database, "Open", values={prop["id"]: "Lemonade"})
    secret = await create_row(
        world.owner, database, "Hidden", values={prop["id"]: "Acquire Globex"}
    )
    raised = await world.owner.client.put(f"/pages/{secret['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200
    url = f"/databases/{database['id']}/properties/{prop['id']}/convert"

    answers = []
    for guess in ("Acquire Globex", "Acquire Initech"):
        options = [{"name": "Lemonade"}, {"name": guess}]
        for dry_run in (True, False):
            response = await world.editor.client.post(
                url, json={"type": "select", "config": {"options": options}, "dry_run": dry_run}
            )
            answers.append((response.status_code, response.json()))
    # The same answer whether the guess is right or wrong, previewed or applied.
    assert all(answer == answers[0] for answer in answers)
    assert answers[0][0] == 403
    assert answers[0][1]["code"] == "database.conversion_needs_full_access"
    assert (await get_row(world.owner, secret))["values"][prop["id"]] == "Acquire Globex"


async def test_a_hidden_row_in_the_trash_also_needs_full_access(world: World) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=10)
    prop = await add_property(world.owner, database, "Plan", "text")
    secret = await create_row(world.owner, database, "Hidden", values={prop["id"]: "x"})
    await world.owner.client.put(f"/pages/{secret['id']}/level", json={"level_rank": 30})
    trashed = await world.owner.client.delete(f"/database-rows/{secret['id']}")
    assert trashed.status_code in (200, 204), trashed.text

    refused = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{prop['id']}/convert",
        json={"type": "number", "dry_run": True},
    )
    assert refused.status_code == 403
    admin = await world.admin.client.post(
        f"/databases/{database['id']}/properties/{prop['id']}/convert",
        json={"type": "number", "dry_run": True},
    )
    assert admin.status_code == 403  # clearance 20 does not read a row at 30 either
    owner = await world.owner.client.post(
        f"/databases/{database['id']}/properties/{prop['id']}/convert",
        json={"type": "number", "dry_run": True},
    )
    assert owner.status_code == 200


@pytest.mark.parametrize("target", ["select", "multi_select", "status"])
async def test_options_made_by_a_conversion_only_come_from_rows_at_the_database_level(
    world: World, target: str
) -> None:
    database = await create_database(world.owner, world.general, "Deals", level_rank=0)
    prop = await add_property(world.owner, database, "Plan", "text")
    await create_row(world.owner, database, "Open", values={prop["id"]: "Lemonade"})
    secret = await create_row(
        world.owner, database, "Hidden", values={prop["id"]: "Acquire Globex"}
    )
    raised = await world.owner.client.put(f"/pages/{secret['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200
    url = f"/databases/{database['id']}/properties/{prop['id']}/convert"

    # Even the owner, who reads every row, does not turn the raised value into an option.
    preview = await world.owner.client.post(url, json={"type": target, "dry_run": True})
    assert preview.json()["blocked"] is True
    assert "Acquire Globex" not in str(preview.json()["property"])
    refused = await world.owner.client.post(url, json={"type": target})
    assert refused.status_code == 409
    schema = (await world.viewer.client.get(f"/databases/{database['id']}")).json()
    assert "Acquire Globex" not in str(schema)
    assert (await get_row(world.owner, secret))["values"][prop["id"]] == "Acquire Globex"


# --- Type changes and concurrent writes -------------------------------------


@pytest.mark.parametrize("dry_run", [True, False])
async def test_option_generation_rechecks_database_level_after_waiting_for_the_project_lock(
    world: World, db: AsyncSession, dry_run: bool
) -> None:
    database = await create_database(world.owner, world.general, level_rank=30)
    prop = await add_property(world.owner, database, "Plan", "text")
    secret = await create_row(world.owner, database, values={prop["id"]: "Acquire Globex"})
    found = await pages.get_page(db, world.owner.principal, uuid.UUID(database["id"]))
    await pages.change_level(
        db, world.owner.principal, found, 0, confirm_lowering=True, dry_run=False
    )

    pending = asyncio.create_task(
        world.owner.client.post(
            f"/databases/{database['id']}/properties/{prop['id']}/convert",
            json={"type": "select", "dry_run": dry_run},
        )
    )
    await wait_for_waiters(1)
    await db.commit()

    result = await pending
    assert result.status_code == (200 if dry_run else 409), result.text
    if dry_run:
        assert result.json()["blocked"]
    assert "Acquire Globex" not in result.text
    assert (await get_row(world.owner, secret))["values"][prop["id"]] == "Acquire Globex"
    visible = await world.viewer.client.get(f"/databases/{database['id']}")
    assert visible.status_code == 200
    assert "Acquire Globex" not in visible.text


async def test_undo_reauthorizes_database_after_waiting_for_the_project_lock(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Team", "select", options=[{"name": "Core"}])
    changed = await convert(
        world, database, prop, "person", mapping={"Core": [str(world.admin.id)]}
    )
    found = await pages.get_page(db, world.owner.principal, uuid.UUID(database["id"]))
    await pages.change_level(
        db, world.owner.principal, found, 30, confirm_lowering=False, dry_run=False
    )
    url = f"/databases/{database['id']}/properties/{prop['id']}/undo-conversion"
    pending = asyncio.create_task(
        world.editor.client.post(url, json={"undo_id": changed["undo_id"]})
    )
    await wait_for_waiters(1)
    await db.commit()

    refused = await pending
    assert refused.status_code == 404, refused.text
    restored = await world.owner.client.post(url, json={"undo_id": changed["undo_id"]})
    assert restored.status_code == 200, restored.text
    assert restored.json() == prop


async def convert_without_committing(
    db: AsyncSession, owner: Actor, database: dict, prop: dict, type_: str
) -> None:
    """Change a type in a transaction the test keeps open: it holds the lock of the schema."""
    found = await access.get_database(db, owner.principal, uuid.UUID(database["id"]))
    await service.convert_property(db, owner.principal, found, prop["id"], type=PropertyType(type_))


async def test_a_row_created_during_a_type_change_is_checked_against_the_new_type(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Estimate", "text")
    await convert_without_committing(db, world.owner, database, prop, "number")

    creating = asyncio.create_task(
        world.editor.client.post(
            f"/databases/{database['id']}/rows",
            json={"title": "Late", "values": {prop["id"]: "not a number"}},
        )
    )
    await wait_until_blocked(creating)
    await db.commit()

    assert (await creating).status_code == 422
    result = await world.editor.client.post(f"/databases/{database['id']}/query", json={})
    assert result.json()["rows"] == []


@pytest.mark.parametrize("converting", ["tasks", "projects"])
async def test_a_row_update_and_a_type_change_of_the_other_side_never_deadlock(
    world: World, db: AsyncSession, converting: str
) -> None:
    databases = {
        "projects": await create_database(world.owner, world.general, "Projects"),
        "tasks": await create_database(world.owner, world.general, "Tasks"),
    }
    relation = await add_property(
        world.owner,
        databases["tasks"],
        "Project",
        "relation",
        database_id=databases["projects"]["id"],
        two_way=True,
        related_property_name="Tasks",
    )
    detail = (await world.owner.client.get(f"/databases/{databases['projects']['id']}")).json()
    partner = next(p for p in detail["properties"] if p["name"] == "Tasks")
    alpha = await create_row(world.owner, databases["projects"], "Alpha")
    task = await create_row(world.owner, databases["tasks"], "Task")
    # Whichever side is converted, the update writes into the other database.
    if converting == "projects":
        writer, written, property_id = task, alpha, partner["id"]
        values = {relation["id"]: [alpha["id"]]}
    else:
        writer, written, property_id = alpha, task, relation["id"]
        values = {partner["id"]: [task["id"]]}
    # The converted cell of the written row has a value: the type change locks that row.
    other = "tasks" if converting == "projects" else "projects"
    await create_row(world.owner, databases[other], "Other", values=values)

    # The row being written is held: the update waits there, with its schema locks taken.
    await db.execute(
        text("SELECT 1 FROM database_rows WHERE id = :id FOR UPDATE"), {"id": writer["id"]}
    )
    linking = asyncio.create_task(
        world.owner.client.patch(
            f"/database-rows/{writer['id']}", json={"base_version": 0, "values": values}
        )
    )
    await wait_for_waiters(1)

    async def convert() -> None:
        async with SessionLocal() as session:
            database_id = uuid.UUID(databases[converting]["id"])
            found = await access.get_database(session, world.owner.principal, database_id)
            preview = await service.convert_property(
                session,
                world.owner.principal,
                found,
                property_id,
                type=PropertyType.TEXT,
                dry_run=True,
            )
            await service.convert_property(
                session,
                world.owner.principal,
                found,
                property_id,
                type=PropertyType.TEXT,
                preview_token=preview.preview_token,
                confirm_loss=True,
            )
            await session.commit()

    converting_task = asyncio.create_task(convert())
    await wait_for_waiters(2)
    await db.rollback()

    response = await linking
    await converting_task
    assert response.status_code == 200, response.text
    other = await get_row(world.owner, written)
    assert other["version"] >= 1


async def test_a_bulk_update_during_a_type_change_is_checked_against_the_new_type(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general)
    prop = await add_property(world.editor, database, "Estimate", "text")
    row = await create_row(world.editor, database, "Early")
    await convert_without_committing(db, world.owner, database, prop, "number")

    writing = asyncio.create_task(
        world.editor.client.post(
            f"/databases/{database['id']}/rows/bulk-update",
            json={"row_ids": [row["id"]], "values": {prop["id"]: "not a number"}},
        )
    )
    await wait_until_blocked(writing)
    await db.commit()

    assert (await writing).status_code == 422
    assert (await get_row(world.editor, row))["values"][prop["id"]] is None


async def test_values_that_do_not_fit_their_type_read_as_empty(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general)
    props = {
        name: await add_property(world.editor, database, name, type_, **config)
        for name, type_, config in (
            ("Estimate", "number", {}),
            ("Done", "checkbox", {}),
            ("Due", "date", {}),
            ("Tags", "multi_select", {"options": [{"name": "Core"}]}),
            ("Stage", "select", {"options": [{"name": "Open"}]}),
            ("Owner", "person", {}),
            ("Link", "relation", {"database_id": database["id"]}),
            ("Notes", "text", {}),
        )
    }
    double = await add_property(
        world.editor, database, "Double", "formula", expression='prop("Estimate") * 2'
    )
    row = await create_row(world.editor, database, "Odd")
    await create_row(world.editor, database, "Fine", values={props["Estimate"]["id"]: 2})
    wrong = {
        "Estimate": "not a number",
        "Done": "yes",
        "Due": "tomorrow",
        "Tags": "Core",
        "Stage": ["Open"],
        "Owner": 5,
        "Link": "nowhere",
        "Notes": {"start": "2026-11-17"},
    }
    await db.execute(
        update(DatabaseRow)
        .where(DatabaseRow.id == uuid.UUID(row["id"]))
        .values(values={props[name]["id"]: value for name, value in wrong.items()})
    )
    await db.commit()

    def leaf(name: str, operator: str, value: object = None) -> dict:
        return {"property": props[name]["id"], "operator": operator, "value": value}

    queries = [
        {"filter": leaf("Estimate", "greater_than", 1)},
        {"filter": leaf("Done", "equals", True)},
        {"filter": leaf("Due", "before", "2030-01-01")},
        {"filter": leaf("Tags", "is_empty")},
        {"filter": leaf("Owner", "is_not_empty")},
        {"filter": leaf("Link", "is_empty")},
        {"filter": leaf("Notes", "contains", "2026")},
        {"filter": {"property": double["id"], "operator": "greater_than", "value": 1}},
        {"sorts": [{"property": props[name]["id"]} for name in ("Estimate", "Done", "Due")]},
        {"sorts": [{"property": double["id"]}]},
        {"group_by": props["Tags"]["id"]},
        {"group_by": props["Owner"]["id"]},
        {"group_by": props["Stage"]["id"]},
    ]
    for body in queries:
        response = await world.editor.client.post(f"/databases/{database['id']}/query", json=body)
        assert response.status_code == 200, (body, response.text)

    cells = (await get_row(world.editor, row))["values"]
    for name in ("Estimate", "Due", "Stage", "Notes"):
        assert cells[props[name]["id"]] is None, name
    for name in ("Tags", "Owner", "Link"):
        assert cells[props[name]["id"]] == [], name
    assert cells[props["Done"]["id"]] is False
    assert cells[double["id"]] == {"type": "empty", "value": None}
    export = await world.editor.client.get(f"/databases/{database['id']}/export")
    assert export.status_code == 200
    assert "not a number" not in export.text
    assert await rows.row_text(db, uuid.UUID(row["id"])) == "Odd"
    # A later write replaces what did not fit.
    await update_row(world.editor, row, {props["Link"]["id"]: [row["id"]]})
    linked = (await get_row(world.editor, row))["values"][props["Link"]["id"]]
    assert [item["id"] for item in linked] == [row["id"]]


@pytest.mark.parametrize("kind", ["properties", "views"])
async def test_restore_reauthorizes_after_waiting_for_the_schema(
    world: World, db: AsyncSession, kind: str
) -> None:
    editor = world.editor.client
    base = f"/databases/{(await create_database(world.editor, world.general))['id']}"
    if kind == "views":
        created = await editor.post(f"{base}/views", json={"name": "Second", "layout": "table"})
        assert created.status_code == 201, created.text
        target = created.json()["id"]
        deleted = await editor.delete(f"/database-views/{target}")
        assert deleted.status_code == 204, deleted.text
    else:
        created = await editor.post(f"{base}/properties", json={"name": "Notes", "type": "text"})
        assert created.status_code == 201, created.text
        target = created.json()["id"]
        deleted = await editor.delete(f"{base}/properties/{target}")
        assert deleted.status_code == 200, deleted.text

    await access.load_database(db, uuid.UUID(base.rsplit("/", 1)[-1]), for_update=True)
    url = f"{base}/{kind}/{target}/restore"
    pending = asyncio.create_task(editor.post(url))
    await wait_for_waiters(1)
    changed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    assert changed.status_code == 200, changed.text
    await db.commit()

    refused = await pending
    assert refused.status_code == 403, refused.text
    restored = await world.owner.client.post(url)
    assert restored.status_code == 200, restored.text


async def test_property_redo_refuses_a_collaborator_value(world: World) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    prop = (await add_property(actor, database, "Notes", "text"))["id"]
    row = await create_row(world.owner, database, level_rank=30)
    assert (await actor.client.get(f"/database-rows/{row['id']}")).status_code == 404
    url = f"/databases/{database['id']}/properties/{prop}"

    deleted = await actor.client.delete(url, params={"remember": True})
    assert deleted.status_code == 200, deleted.text
    restored = await actor.client.post(
        f"{url}/restore", params={"undo_token": deleted.headers["X-Undo-Token"]}
    )
    assert restored.status_code == 200, restored.text
    await update_row(world.owner, row, {prop: "Collaborator value"})

    redo = await actor.client.delete(url, params={"undo_token": restored.headers["X-Undo-Token"]})
    assert redo.status_code == 409, redo.text
    assert redo.json()["detail"] == change_history.MESSAGE
    assert (await get_row(world.owner, row))["values"][prop] == "Collaborator value"


@pytest.mark.parametrize("collaborator_edit", [False, True])
async def test_consecutive_property_deletions_rebase_only_contiguous_changes(
    world: World, collaborator_edit: bool
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    notes = await add_property(actor, database, "Notes", "text")
    due = await add_property(actor, database, "Due", "date")
    base = f"/databases/{database['id']}"
    first_url, second_url = [f"{base}/properties/{prop['id']}" for prop in (notes, due)]

    async def delete(url, receipt=None, replay=None):
        response = await actor.client.delete(
            url,
            params={"remember": True} if receipt is None else {"undo_token": receipt},
            headers={change_history.REPLAY_HEADER: replay} if replay else {},
        )
        assert response.status_code == 200, response.text
        return response.headers

    async def restore(url, receipt, replay=None):
        return await actor.client.post(
            f"{url}/restore",
            params={"undo_token": receipt},
            headers={change_history.REPLAY_HEADER: replay} if replay else {},
        )

    first = await delete(first_url)
    if collaborator_edit:
        changed = await world.owner.client.patch(base, json={"description": "Other edit"})
        assert changed.status_code == 200, changed.text
    second = await delete(second_url)
    undone_second = await restore(second_url, second["X-Undo-Token"])
    assert undone_second.status_code == 200, undone_second.text
    undone_first = await restore(
        first_url, first["X-Undo-Token"], undone_second.headers[change_history.REPLAY_HEADER]
    )
    if collaborator_edit:
        assert undone_first.status_code == 409, undone_first.text
        assert undone_first.json()["detail"] == change_history.MESSAGE
    else:
        assert undone_first.status_code == 200, undone_first.text
        redone_first = await delete(first_url, undone_first.headers["X-Undo-Token"])
        await delete(
            second_url,
            undone_second.headers["X-Undo-Token"],
            redone_first[change_history.REPLAY_HEADER],
        )
        saved = await actor.client.get(base)
        assert {prop["id"] for prop in saved.json()["properties"]}.isdisjoint(
            {notes["id"], due["id"]}
        )
