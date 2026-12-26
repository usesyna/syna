"""Database queries: filters and sorts per type, views, groups and pagination."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import query as query_module
from syna.databases import service
from syna.databases.access import load_database
from syna.databases.models import DETACHED_VIEW_OPTIONS, DatabaseView
from syna.databases.properties import Schema

from .conftest import Api, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    get_row,
    option_id,
    run_query,
    titles,
)
from .mcp_support import connect, ok


@pytest.fixture
async def catalog(world: World) -> dict:
    """A database with one property of each filterable type and four rows."""
    database = await create_database(world.editor, world.general, "Catalog")
    props = {
        "Notes": await add_property(world.editor, database, "Notes", "text"),
        "Price": await add_property(world.editor, database, "Price", "number"),
        "Kind": await add_property(
            world.editor, database, "Kind", "select", options=[{"name": "Book"}, {"name": "Film"}]
        ),
        "Tags": await add_property(
            world.editor,
            database,
            "Tags",
            "multi_select",
            options=[{"name": "new"}, {"name": "classic"}],
        ),
        "Stage": await add_property(world.editor, database, "Stage", "status"),
        "When": await add_property(world.editor, database, "When", "date"),
        "Done": await add_property(world.editor, database, "Done", "checkbox"),
        "Site": await add_property(world.editor, database, "Site", "url"),
        "Mail": await add_property(world.editor, database, "Mail", "email"),
        "Phone": await add_property(world.editor, database, "Phone", "phone"),
        "Owner": await add_property(world.editor, database, "Owner", "person"),
        "Ref": await add_property(world.editor, database, "Ref", "unique_id"),
        "Double": await add_property(
            world.editor, database, "Double", "formula", expression='prop("Price") * 2'
        ),
    }
    stage = props["Stage"]
    rows = [
        (
            "Dune",
            {
                "Notes": "Sand and spice",
                "Price": 10,
                "Kind": "Book",
                "Tags": ["classic"],
                "Stage": option_id(stage, "Done"),
                "When": "2026-11-17",
                "Done": True,
                "Site": "https://dune.example",
                "Mail": "paul@example.com",
                "Phone": "+1 555 0100",
                "Owner": [str(world.admin.id)],
            },
        ),
        (
            "Alien",
            {
                "Notes": "In space",
                "Price": 5.5,
                "Kind": "Film",
                "Tags": ["classic", "new"],
                "Stage": option_id(stage, "In progress"),
                "When": {"start": "2026-11-10T09:00:00Z", "end": "2026-11-20T09:00:00Z"},
                "Owner": [str(world.admin.id), str(world.editor.id)],
            },
        ),
        ("Contact", {"Price": 20, "Kind": "Film", "When": "2026-12-01"}),
        ("Emma", {"Notes": "100% romance_novel", "Tags": ["new"]}),
    ]
    for title, values in rows:
        await create_row(
            world.editor, database, title, values={props[k]["id"]: v for k, v in values.items()}
        )
    return {"database": database, "props": props}


def leaf(catalog: dict, name: str, operator: str, value: object = None) -> dict:
    prop_id = "title" if name == "Name" else catalog["props"][name]["id"]
    return {"property": prop_id, "operator": operator, "value": value}


FILTERS = [
    ("Name", "equals", "dune", ["Dune"]),
    ("Name", "contains", "e", ["Dune", "Alien", "Emma"]),
    ("Name", "starts_with", "A", ["Alien"]),
    ("Name", "ends_with", "MA", ["Emma"]),
    ("Name", "does_not_contain", "n", ["Emma"]),
    ("Notes", "contains", "%", ["Emma"]),
    ("Notes", "contains", "_", ["Emma"]),
    ("Notes", "does_not_equal", "In space", ["Dune", "Contact", "Emma"]),
    ("Notes", "is_empty", None, ["Contact"]),
    ("Notes", "is_not_empty", None, ["Dune", "Alien", "Emma"]),
    ("Price", "greater_than", 5.5, ["Dune", "Contact"]),
    ("Price", "less_than_or_equal_to", 10, ["Dune", "Alien"]),
    ("Price", "equals", 20, ["Contact"]),
    ("Price", "does_not_equal", 20, ["Dune", "Alien", "Emma"]),
    ("Price", "is_empty", None, ["Emma"]),
    ("Kind", "equals", "Film", ["Alien", "Contact"]),
    ("Kind", "does_not_equal", "Film", ["Dune", "Emma"]),
    ("Kind", "is_any_of", ["Book", "Film"], ["Dune", "Alien", "Contact"]),
    ("Kind", "is_none_of", ["Book"], ["Alien", "Contact", "Emma"]),
    ("Kind", "is_empty", None, ["Emma"]),
    ("Tags", "contains", "new", ["Alien", "Emma"]),
    ("Tags", "does_not_contain", "new", ["Dune", "Contact"]),
    ("Tags", "is_empty", None, ["Contact"]),
    ("Stage", "equals", "Done", ["Dune"]),
    ("Stage", "is_any_of", ["Not started"], ["Contact", "Emma"]),
    ("When", "equals", "2026-11-17", ["Dune"]),
    ("When", "before", "2026-11-17", ["Alien"]),
    ("When", "after", "2026-11-17", ["Contact"]),
    ("When", "on_or_after", "2026-11-17", ["Dune", "Contact"]),
    ("When", "between", ["2026-11-01", "2026-11-30"], ["Dune", "Alien"]),
    ("When", "overlaps", ["2026-11-18", "2026-11-19"], ["Alien"]),
    ("When", "is_empty", None, ["Emma"]),
    ("Done", "equals", True, ["Dune"]),
    ("Done", "equals", False, ["Alien", "Contact", "Emma"]),
    ("Done", "does_not_equal", True, ["Alien", "Contact", "Emma"]),
    ("Site", "contains", "dune", ["Dune"]),
    ("Mail", "ends_with", "@example.com", ["Dune"]),
    ("Phone", "is_not_empty", None, ["Dune"]),
    ("Owner", "is_empty", None, ["Contact", "Emma"]),
    ("Ref", "greater_than", 2, ["Contact", "Emma"]),
    ("Double", "greater_than", 15, ["Dune", "Contact"]),
    ("Double", "equals", 11, ["Alien"]),
    ("Double", "is_empty", None, ["Emma"]),
]


@pytest.mark.parametrize(("name", "operator", "value", "expected"), FILTERS)
async def test_filters(
    world: World, catalog: dict, name: str, operator: str, value: object, expected: list[str]
) -> None:
    result = await run_query(
        world.editor, catalog["database"], filter=leaf(catalog, name, operator, value)
    )

    assert [row["title"] for row in result["rows"]] == expected
    assert result["total"] == len(expected)


async def test_people_filters_know_who_asks(world: World, catalog: dict) -> None:
    database = catalog["database"]
    mine = leaf(catalog, "Owner", "contains", "me")
    assert await titles(world.editor, database, filter=mine) == ["Alien"]
    assert await titles(world.admin, database, filter=mine) == ["Dune", "Alien"]
    created = {"property": "created", "operator": "equals", "value": "me"}
    by_me = await add_property(world.editor, database, "By", "created_by")
    created["property"] = by_me["id"]
    assert len(await titles(world.editor, database, filter=created)) == 4
    assert await titles(world.admin, database, filter=created) == []


async def test_relative_dates(world: World) -> None:
    database = await create_database(world.editor, world.general)
    when = await add_property(world.editor, database, "When", "date")
    today = datetime.now(UTC).date()
    for title, day in (
        ("past", today - timedelta(days=3)),
        ("now", today),
        ("soon", today + timedelta(days=1)),
    ):
        await create_row(world.editor, database, title, values={when["id"]: day.isoformat()})

    def where(operator: str, value: object) -> dict:
        return {"property": when["id"], "operator": operator, "value": value}

    assert await titles(world.editor, database, filter=where("equals", "today")) == ["now"]
    assert await titles(world.editor, database, filter=where("equals", "tomorrow")) == ["soon"]
    assert await titles(world.editor, database, filter=where("on_or_after", "one_week_ago")) == [
        "past",
        "now",
        "soon",
    ]
    created = await add_property(world.editor, database, "Created", "created_time")
    assert (
        len(
            await titles(
                world.editor,
                database,
                filter={"property": created["id"], "operator": "equals", "value": "today"},
            )
        )
        == 3
    )


async def test_nested_filter_groups(world: World, catalog: dict) -> None:
    tree = {
        "or": [
            {
                "and": [
                    leaf(catalog, "Kind", "equals", "Film"),
                    leaf(catalog, "Price", "less_than", 10),
                ]
            },
            {
                "and": [
                    leaf(catalog, "Done", "equals", True),
                    {"or": [leaf(catalog, "Name", "contains", "u")]},
                ]
            },
        ]
    }
    assert await titles(world.editor, catalog["database"], filter=tree) == ["Dune", "Alien"]
    # A formula condition mixed into SQL conditions.
    mixed = {"or": [leaf(catalog, "Double", "equals", 40), leaf(catalog, "Name", "equals", "Emma")]}
    assert await titles(world.editor, catalog["database"], filter=mixed) == ["Contact", "Emma"]


async def test_conditions_of_the_page_come_on_top_of_a_filter_at_its_limits(
    world: World, catalog: dict
) -> None:
    client, url = world.editor.client, f"/databases/{catalog['database']['id']}"
    name = leaf(catalog, "Name", "is_not_empty", None)
    deep = {"and": [{"or": [{"and": [leaf(catalog, "Name", "contains", "u")]}]}]}
    full = {"or": [name] * 50}
    done = leaf(catalog, "Done", "equals", True)
    every = await titles(world.editor, catalog["database"], filter=done)
    assert every
    for tree in (deep, full):
        both = await titles(world.editor, catalog["database"], filter={"and": [done]})
        both = [title for title in both if tree is full or "u" in title]
        found = await titles(world.editor, catalog["database"], filter=tree, narrow=[done])
        assert found == both
        body = {"filter": tree, "narrow": [done], "calculations": {"title": "count"}}
        counted = await client.post(f"{url}/calculations", json=body)
        assert counted.status_code == 200, counted.text
        assert counted.json()["total"] == len(both)
    # On top of the filter saved in the view as well, and checked like any other.
    assert await titles(world.editor, catalog["database"], narrow=[done]) == every
    for bad in ([{"property": "nope", "operator": "equals", "value": 1}], [deep], [name] * 11):
        refused = await client.post(f"{url}/query", json={"narrow": bad})
        assert refused.status_code == 422, refused.text


@pytest.mark.parametrize(
    "bad",
    [
        {"property": "nope", "operator": "equals", "value": 1},
        {"property": "title", "operator": "greater_than", "value": 1},
        {"property": "title", "operator": "equals", "value": 3},
        {"and": [], "or": []},
        {"and": [{"and": [{"and": [{"and": []}]}]}]},
        "title = 1",
    ],
)
async def test_invalid_filters_are_refused(world: World, catalog: dict, bad: object) -> None:
    response = await world.editor.client.post(
        f"/databases/{catalog['database']['id']}/query", json={"filter": bad}
    )
    assert response.status_code == 422


SORTS = [
    ("Name", "ascending", ["Alien", "Contact", "Dune", "Emma"]),
    ("Name", "descending", ["Emma", "Dune", "Contact", "Alien"]),
    ("Price", "ascending", ["Alien", "Dune", "Contact", "Emma"]),
    ("Price", "descending", ["Contact", "Dune", "Alien", "Emma"]),
    ("Kind", "ascending", ["Dune", "Alien", "Contact", "Emma"]),
    ("Tags", "descending", ["Dune", "Alien", "Emma", "Contact"]),
    ("Stage", "ascending", ["Contact", "Emma", "Alien", "Dune"]),
    ("When", "ascending", ["Alien", "Dune", "Contact", "Emma"]),
    ("When", "descending", ["Contact", "Dune", "Alien", "Emma"]),
    ("Done", "descending", ["Dune", "Alien", "Contact", "Emma"]),
    ("Notes", "ascending", ["Emma", "Alien", "Dune", "Contact"]),
    ("Owner", "ascending", ["Dune", "Alien", "Contact", "Emma"]),
    ("Ref", "descending", ["Emma", "Contact", "Alien", "Dune"]),
    ("Double", "descending", ["Contact", "Dune", "Alien", "Emma"]),
    ("Double", "ascending", ["Alien", "Dune", "Contact", "Emma"]),
]


@pytest.mark.parametrize(("name", "direction", "expected"), SORTS)
async def test_sorts_put_empty_values_last(
    world: World, catalog: dict, name: str, direction: str, expected: list[str]
) -> None:
    prop_id = "title" if name == "Name" else catalog["props"][name]["id"]
    sorts = [{"property": prop_id, "direction": direction}]

    assert await titles(world.editor, catalog["database"], sorts=sorts) == expected


async def test_sorting_by_relations_is_refused(world: World) -> None:
    database = await create_database(world.editor, world.general)
    relation = await add_property(
        world.editor, database, "Self", "relation", database_id=database["id"]
    )
    response = await world.editor.client.post(
        f"/databases/{database['id']}/query",
        json={"sorts": [{"property": relation["id"], "direction": "ascending"}]},
    )
    assert response.status_code == 422


# --- Pagination -------------------------------------------------------------


async def test_pages_neither_repeat_nor_skip_rows(world: World) -> None:
    database = await create_database(world.editor, world.general)
    score = await add_property(world.editor, database, "Score", "number")
    for index in range(23):
        # Many ties and some empty values.
        values = {score["id"]: index % 4} if index % 5 else {}
        await create_row(world.editor, database, f"R{index:02d}", values=values)
    sorts = [{"property": score["id"], "direction": "descending"}]

    seen, cursor, inserted = [], None, False
    while True:
        result = await run_query(world.editor, database, sorts=sorts, limit=5, cursor=cursor)
        # Counted for the first page: the next ones repeat it.
        assert result["total"] == 23
        seen.extend(row["title"] for row in result["rows"])
        cursor = result["next_cursor"]
        if not inserted:
            # A row added before the current position does not shift the next pages.
            await create_row(world.editor, database, "Late", values={score["id"]: 3})
            inserted = True
        if cursor is None:
            break

    assert len(seen) == len(set(seen)) == 23
    everything = await titles(world.editor, database, sorts=sorts, limit=200)
    assert [title for title in everything if title != "Late"] == seen
    bad = await world.editor.client.post(
        f"/databases/{database['id']}/query", json={"cursor": "garbage"}
    )
    assert bad.status_code == 422


async def test_computed_sorts_paginate_too(world: World, catalog: dict) -> None:
    sorts = [{"property": catalog["props"]["Double"]["id"], "direction": "descending"}]
    first = await run_query(world.editor, catalog["database"], sorts=sorts, limit=3)
    second = await run_query(
        world.editor, catalog["database"], sorts=sorts, limit=3, cursor=first["next_cursor"]
    )
    assert [r["title"] for r in first["rows"] + second["rows"]] == [
        "Contact",
        "Dune",
        "Alien",
        "Emma",
    ]
    assert second["next_cursor"] is None


async def test_computed_filters_have_a_row_limit(
    world: World, catalog: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(query_module, "COMPUTED_ROW_LIMIT", 3)
    response = await world.editor.client.post(
        f"/databases/{catalog['database']['id']}/query",
        json={"filter": leaf(catalog, "Double", "is_empty")},
    )
    assert response.status_code == 422
    assert "3 rows" in response.json()["detail"]
    # Stored properties have no such limit.
    assert len(await titles(world.editor, catalog["database"])) == 4


# --- Views and groups -------------------------------------------------------


@pytest.mark.parametrize("layout", ["table", "board", "list", "calendar", "gallery", "timeline"])
async def test_views_of_each_layout(world: World, catalog: dict, layout: str) -> None:
    database, props = catalog["database"], catalog["props"]
    config = {
        "visible_properties": ["title", props["Price"]["id"]],
        "property_widths": {props["Price"]["id"]: 120},
        "filter": leaf(catalog, "Price", "is_not_empty"),
        "sorts": [{"property": props["Price"]["id"], "direction": "ascending"}],
        "group_by": props["Kind"]["id"],
        "date_property": props["When"]["id"],
        "cover": "body",
        "card_size": "large",
    }
    response = await world.editor.client.post(
        f"/databases/{database['id']}/views",
        json={"name": layout.title(), "layout": layout, "config": config},
    )
    assert response.status_code == 201, response.text
    view = response.json()
    assert view["layout"] == layout
    assert view["config"]["filter"]["operator"] == "is_not_empty"
    assert view["config"]["hide_empty_groups"] is False
    assert view["config"]["show_empty_no_value"] is False
    assert view["config"]["row_limit"] == 25

    result = await run_query(world.editor, database, view_id=view["id"])
    assert [row["title"] for row in result["rows"]] == ["Alien", "Dune", "Contact"]
    kind = props["Kind"]
    assert result["groups"] == [
        {"key": None, "count": 0, "hidden": False, "relation": None},
        {"key": option_id(kind, "Book"), "count": 1, "hidden": False, "relation": None},
        {"key": option_id(kind, "Film"), "count": 2, "hidden": False, "relation": None},
    ]


async def test_a_gallery_shows_the_cover_of_each_row_page(world: World, catalog: dict) -> None:
    database = catalog["database"]
    response = await world.editor.client.post(
        f"/databases/{database['id']}/views",
        json={"name": "Covers", "layout": "gallery", "config": {"cover": "page_cover"}},
    )
    assert response.status_code == 201, response.text
    view = response.json()
    assert view["config"]["cover"] == "page_cover"
    assert view["has_missing_properties"] is False
    changed = await world.editor.client.patch(
        f"/database-views/{view['id']}", json={"config": {"cover": "page_covers"}}
    )
    assert changed.status_code == 422


async def test_board_columns_follow_the_view(world: World, catalog: dict) -> None:
    database, kind = catalog["database"], catalog["props"]["Kind"]
    film, book = option_id(kind, "Film"), option_id(kind, "Book")
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={
                "name": "Board",
                "layout": "board",
                "config": {
                    "group_by": kind["id"],
                    "group_order": [film, None],
                    "hidden_groups": [book],
                    "hide_empty_groups": False,
                },
            },
        )
    ).json()

    result = await run_query(world.editor, database, view_id=view["id"], group={"key": film})
    assert [g["key"] for g in result["groups"]] == [film, None, book]
    assert [g["hidden"] for g in result["groups"]] == [False, False, True]
    assert [row["title"] for row in result["rows"]] == ["Alien", "Contact"]
    assert result["total"] == 2
    empty = await run_query(world.editor, database, view_id=view["id"], group={"key": None})
    assert [row["title"] for row in empty["rows"]] == ["Emma"]

    await world.editor.client.patch(
        f"/database-views/{view['id']}", json={"config": {"hide_empty_groups": True}}
    )
    narrowed = await run_query(
        world.editor, database, view_id=view["id"], filter=leaf(catalog, "Kind", "equals", "Film")
    )
    assert [g["key"] for g in narrowed["groups"]] == [film]
    await world.editor.client.patch(
        f"/database-views/{view['id']}", json={"config": {"show_empty_no_value": True}}
    )
    narrowed = await run_query(
        world.editor, database, view_id=view["id"], filter=leaf(catalog, "Kind", "equals", "Film")
    )
    assert [(g["key"], g["count"]) for g in narrowed["groups"]] == [(film, 2), (None, 0)]


async def test_groups_by_people_and_multi_select_count_each_value(
    world: World, catalog: dict
) -> None:
    database, props = catalog["database"], catalog["props"]
    people = await run_query(world.editor, database, group_by=props["Owner"]["id"])
    assert people["groups"] == [
        {"key": None, "count": 2, "hidden": False, "relation": None},
        {"key": str(world.admin.id), "count": 2, "hidden": False, "relation": None},
        {"key": str(world.editor.id), "count": 1, "hidden": False, "relation": None},
    ]
    tags = props["Tags"]
    grouped = await run_query(
        world.editor, database, group_by=tags["id"], group={"key": option_id(tags, "new")}
    )
    assert [g["count"] for g in grouped["groups"]] == [1, 2, 2]
    assert [row["title"] for row in grouped["rows"]] == ["Alien", "Emma"]
    bad = await world.editor.client.post(
        f"/databases/{database['id']}/query", json={"group_by": "title"}
    )
    assert bad.status_code == 422


@pytest.fixture
async def relation_groups(world: World) -> dict:
    actor = world.owner
    projects = await create_database(actor, world.general, "Projects")
    alpha = await create_row(actor, projects, "alpha", icon="🌱")
    tied = await create_row(actor, projects, "ALPHA")
    zulu = await create_row(actor, projects, "Zulu")
    secret = await create_row(actor, projects, "Restricted project", level_rank=20)
    tasks = await create_database(actor, world.general, "Tasks")
    prop = (await add_property(actor, tasks, "Project", "relation", database_id=projects["id"]))[
        "id"
    ]
    shared = await create_row(
        actor, tasks, "Shared", values={prop: [alpha["id"], zulu["id"], secret["id"]]}
    )
    other = await create_row(actor, tasks, "Other", values={prop: [tied["id"], alpha["id"]]})
    hidden = await create_row(actor, tasks, "Private link", values={prop: [secret["id"]]})
    empty = await create_row(actor, tasks, "Empty")
    return {
        "database": tasks,
        "prop": prop,
        "alpha": alpha,
        "tied": tied,
        "zulu": zulu,
        "secret": secret,
        "shared": shared,
        "other": other,
        "hidden": hidden,
        "empty": empty,
    }


async def test_group_by_relation_respects_visibility_filters_and_view_options(
    world: World, relation_groups: dict
) -> None:
    actor = world.editor
    data = relation_groups
    database, prop = data["database"], data["prop"]
    alpha, tied, zulu, secret = (data[key]["id"] for key in ("alpha", "tied", "zulu", "secret"))

    result = await run_query(actor, database, group_by=prop, limit=1)
    assert result["total"] == 4
    assert result["groups"] == [
        {"key": None, "count": 2, "hidden": False, "relation": None},
        *sorted(
            [
                {
                    "key": alpha,
                    "count": 2,
                    "hidden": False,
                    "relation": {"id": alpha, "title": "alpha", "icon": "🌱"},
                },
                {
                    "key": tied,
                    "count": 1,
                    "hidden": False,
                    "relation": {"id": tied, "title": "ALPHA", "icon": None},
                },
            ],
            key=lambda group: group["key"],
        ),
        {
            "key": zulu,
            "count": 1,
            "hidden": False,
            "relation": {"id": zulu, "title": "Zulu", "icon": None},
        },
    ]
    assert secret not in str(result)
    assert "Restricted project" not in str(result)
    assert await titles(actor, database, group_by=prop, group={"key": None}) == [
        "Private link",
        "Empty",
    ]
    assert await titles(actor, database, group_by=prop, group={"key": zulu}) == ["Shared"]
    alpha_group = await run_query(actor, database, group_by=prop, group={"key": alpha})
    assert [row["title"] for row in alpha_group["rows"]] == ["Shared", "Other"]
    assert alpha_group["groups"] == result["groups"]
    for unavailable in (secret, data["empty"]["id"], "invalid"):
        filtered = await run_query(actor, database, group_by=prop, group={"key": unavailable})
        assert filtered["total"] == 0
        assert filtered["rows"] == []

    owner = await run_query(world.owner, database, group_by=prop)
    assert next(group for group in owner["groups"] if group["key"] == secret)["count"] == 2
    assert owner["groups"][0]["count"] == 1

    response = await world.owner.client.post(
        f"/databases/{database['id']}/views",
        json={
            "name": "By project",
            "layout": "table",
            "config": {
                "group_by": prop,
                "group_order": [zulu, secret],
                "hidden_groups": [alpha, secret],
                "hide_empty_groups": True,
            },
        },
    )
    assert response.status_code == 201, response.text
    view_id = response.json()["id"]
    assert response.json()["config"]["group_order"] == [zulu, secret]
    listed = await actor.client.get(f"/databases/{database['id']}/views")
    assert listed.status_code == 200, listed.text
    saved = next(view["config"] for view in listed.json() if view["id"] == view_id)
    assert saved["group_order"] == [zulu]
    assert saved["hidden_groups"] == [alpha]
    narrowed = await run_query(actor, database, view_id=view_id, search="Shared")
    assert [(group["key"], group["hidden"]) for group in narrowed["groups"]] == [
        (zulu, False),
        (alpha, True),
    ]
    calculated = await actor.client.post(
        f"/databases/{database['id']}/calculations",
        json={"view_id": view_id, "calculations": {"title": "count"}},
    )
    assert calculated.status_code == 200, calculated.text
    assert {
        group["key"]: group["results"][0]["value"] for group in calculated.json()["groups"]
    } == {
        None: 2,
        alpha: 2,
        tied: 1,
        zulu: 1,
    }

    conversion_url = f"/databases/{database['id']}/properties/{prop}/convert"
    preview = await world.owner.client.post(
        conversion_url, json={"type": "number", "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    converted = await world.owner.client.post(
        conversion_url,
        json={
            "type": "number",
            "preview_token": preview.json()["preview_token"],
            "confirm_loss": True,
        },
    )
    assert converted.status_code == 200, converted.text
    listed = await actor.client.get(f"/databases/{database['id']}/views")
    assert listed.status_code == 200, listed.text
    saved = next(view["config"] for view in listed.json() if view["id"] == view_id)
    assert saved["group_order"] == saved["hidden_groups"] == []


async def test_relation_group_edits_preserve_keys_above_the_editors_clearance(
    api: Api, world: World, relation_groups: dict
) -> None:
    database = relation_groups["database"]
    alpha, secret, zulu = (relation_groups[key]["id"] for key in ("alpha", "secret", "zulu"))
    admin, editor = world.admin.client, world.editor.client
    url = f"/databases/{database['id']}/views"
    created = await admin.post(
        url,
        json={
            "name": "Board",
            "layout": "board",
            "config": {
                "group_by": relation_groups["prop"],
                "group_order": [alpha, secret, zulu],
                "hidden_groups": [alpha, secret],
            },
        },
    )
    assert created.status_code == 201, created.text
    view_id = created.json()["id"]

    listed = await editor.get(url)
    assert listed.status_code == 200, listed.text
    saved = next(view["config"] for view in listed.json() if view["id"] == view_id)
    assert saved["group_order"] == [alpha, zulu]
    assert saved["hidden_groups"] == [alpha]
    path = f"/database-views/{view_id}"
    changed = await editor.patch(
        path, json={"config": {"group_order": [zulu, alpha], "hidden_groups": []}}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["config"]["group_order"] == [zulu, alpha]
    assert changed.json()["config"]["hidden_groups"] == []

    listed = await admin.get(url)
    assert listed.status_code == 200, listed.text
    saved = next(view["config"] for view in listed.json() if view["id"] == view_id)
    assert saved["group_order"] == [zulu, secret, alpha]
    assert saved["hidden_groups"] == [secret]

    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        updated = await ok(
            client,
            "update_view",
            database_id=database["id"],
            view_id=view_id,
            config={"group_order": [alpha, zulu], "hidden_groups": [None]},
        )
    saved = updated.data["view"]["config"]
    assert saved["group_order"] == [alpha, zulu]
    assert saved["hidden_groups"] == [None]

    listed = await admin.get(url)
    assert listed.status_code == 200, listed.text
    saved = next(view["config"] for view in listed.json() if view["id"] == view_id)
    assert saved["group_order"] == [alpha, secret, zulu]
    assert set(saved["hidden_groups"]) == {None, secret}

    cleared = await admin.patch(path, json={"config": {"group_order": [], "hidden_groups": []}})
    assert cleared.status_code == 200, cleared.text
    assert (
        cleared.json()["config"]["group_order"] == cleared.json()["config"]["hidden_groups"] == []
    )


@pytest.mark.parametrize("change", ["switch grouping", "convert property"])
async def test_group_keys_clear_when_a_view_starts_grouping_by_relation(
    db: AsyncSession, world: World, change: str
) -> None:
    client = world.owner.client
    database = await create_database(world.owner, world.general, "Tasks")
    target = await create_database(world.owner, world.general, "Projects")
    kind = await add_property(
        world.owner, database, "Kind", "select", options=[{"name": "Internal"}]
    )
    internal = option_id(kind, "Internal")
    url = f"/databases/{database['id']}"
    created = await client.post(
        f"{url}/views",
        json={
            "name": "Board",
            "layout": "board",
            "config": {
                "group_by": kind["id"],
                "group_order": [internal, None],
                "hidden_groups": [internal, None],
            },
        },
    )
    assert created.status_code == 201, created.text
    view_id = created.json()["id"]
    if change == "switch grouping":
        relation = await add_property(
            world.owner, database, "Project", "relation", database_id=target["id"]
        )
        group_by = relation["id"]
        changed = await client.patch(
            f"/database-views/{view_id}", json={"config": {"group_by": group_by}}
        )
    else:
        group_by = kind["id"]
        changed = await client.post(
            f"{url}/properties/{group_by}/convert",
            json={"type": "relation", "config": {"database_id": target["id"]}},
        )
    assert changed.status_code == 200, changed.text
    stored = await db.get(DatabaseView, UUID(view_id))
    assert stored is not None
    assert stored.config["group_by"] == group_by
    assert stored.config["group_order"] == stored.config["hidden_groups"] == []


async def test_saving_a_new_relation_target_discards_keys_from_the_previous_target(
    db: AsyncSession, world: World, relation_groups: dict
) -> None:
    database_id = UUID(relation_groups["database"]["id"])
    prop = relation_groups["prop"]
    alpha = relation_groups["alpha"]["id"]
    created = await world.owner.client.post(
        f"/databases/{database_id}/views",
        json={
            "name": "Board",
            "layout": "board",
            "config": {"group_by": prop, "group_order": [None, alpha], "hidden_groups": [alpha]},
        },
    )
    assert created.status_code == 201, created.text
    target = await create_database(world.owner, world.general, "New projects")

    # Direct relation retargeting is unavailable in the property API. Exercise schema saving.
    database = await load_database(db, database_id, for_update=True)
    schema = Schema(database.properties)
    schema.require(prop).config["database_id"] = target["id"]
    await service._save(db, database, schema)

    stored = await db.get(DatabaseView, UUID(created.json()["id"]))
    assert stored is not None
    assert stored.config["group_by"] == prop
    assert stored.config["group_order"] == stored.config["hidden_groups"] == []


async def test_relation_board_move_preserves_other_links_and_validates_destination(
    world: World, relation_groups: dict
) -> None:
    actor = world.editor
    data = relation_groups
    database, prop, shared = data["database"], data["prop"], data["shared"]
    alpha, tied, zulu, secret = (data[key]["id"] for key in ("alpha", "tied", "zulu", "secret"))
    response = await actor.client.post(
        f"/databases/{database['id']}/views",
        json={"name": "Board", "layout": "board", "config": {"group_by": prop}},
    )
    assert response.status_code == 201, response.text
    view_id = response.json()["id"]

    async def move(value: list[str], before: dict) -> dict:
        current = await get_row(actor, shared)
        response = await actor.client.post(
            f"/databases/{database['id']}/rows/spreadsheet",
            json={
                "cells": [
                    {
                        "row_id": shared["id"],
                        "property_id": prop,
                        "expected_version": current["version"],
                        "expected_value": [row["id"] for row in current["values"][prop]],
                        "value": value,
                    }
                ],
                "placement": {"row_id": shared["id"], "before_id": before["id"]},
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    for unavailable in (secret, data["other"]["id"]):
        failed = await move([zulu, unavailable], data["other"])
        assert failed["skipped"] == [0]
        assert failed["updated"] == []

    moved = await move([zulu, tied], data["other"])
    assert moved["skipped"] == []
    assert [row["id"] for row in moved["updated"][0]["row"]["values"][prop]] == [zulu, tied]
    assert await titles(actor, database, view_id=view_id, group={"key": tied}) == [
        "Shared",
        "Other",
    ]
    assert await titles(actor, database, view_id=view_id, group={"key": alpha}) == ["Other"]

    removed = await move([zulu], data["empty"])
    assert removed["skipped"] == []
    assert await titles(actor, database, view_id=view_id, group={"key": zulu}) == ["Shared"]
    assert await titles(actor, database, view_id=view_id, group={"key": tied}) == ["Other"]

    cleared = await move([], data["empty"])
    assert cleared["skipped"] == []
    assert "Shared" in await titles(actor, database, view_id=view_id, group={"key": None})
    assert [row["id"] for row in (await get_row(world.owner, shared))["values"][prop]] == [secret]


async def test_view_management(world: World, catalog: dict) -> None:
    database = catalog["database"]
    url = f"/databases/{database['id']}/views"
    first = (await world.editor.client.get(url)).json()[0]
    second = (await world.editor.client.post(url, json={"name": "Two"})).json()

    moved = await world.editor.client.post(
        f"/database-views/{second['id']}/move", json={"before_id": first["id"]}
    )
    assert [view["name"] for view in moved.json()] == ["Two", "Table"]
    renamed = await world.editor.client.patch(
        f"/database-views/{second['id']}", json={"name": "Second", "layout": "gallery"}
    )
    assert (renamed.json()["name"], renamed.json()["layout"]) == ("Second", "gallery")
    unknown = await world.editor.client.patch(
        f"/database-views/{second['id']}", json={"config": {"colour": "red"}}
    )
    assert unknown.status_code == 422
    wrong_group = await world.editor.client.patch(
        f"/database-views/{second['id']}",
        json={"config": {"group_by": "title"}},
    )
    assert wrong_group.status_code == 422
    assert (await world.editor.client.delete(f"/database-views/{second['id']}")).status_code == 204
    last = await world.editor.client.delete(f"/database-views/{first['id']}")
    assert last.status_code == 409
    other = await create_database(world.editor, world.general, "Other")
    foreign = await world.editor.client.post(
        f"/databases/{other['id']}/query", json={"view_id": first["id"]}
    )
    assert foreign.status_code == 404


async def test_new_view_opens_rows_in_the_center(world: World) -> None:
    database = await create_database(world.editor, world.general)
    response = await world.editor.client.post(
        f"/databases/{database['id']}/views", json={"name": "New view"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["config"]["row_open"] == "center"


async def test_row_open_mode_is_validated_and_saved_per_view(world: World) -> None:
    database = await create_database(world.owner, world.general, "Row opening", level_rank=0)
    client = world.editor.client
    url = f"/databases/{database['id']}/views"
    [original] = (await client.get(url)).json()
    assert original["config"]["row_open"] == "center"

    created = await client.post(
        url, json={"name": "Side panel", "config": {"row_open": "side", "wrap_cells": True}}
    )
    assert created.status_code == 201, created.text
    assert created.json()["config"]["row_open"] == "side"

    view_url = f"/database-views/{created.json()['id']}"
    updated = await client.patch(view_url, json={"config": {"row_open": "full"}})
    assert updated.status_code == 200, updated.text
    assert updated.json()["config"]["wrap_cells"] is True
    for value in ("dialog", None, False, []):
        invalid = await client.patch(view_url, json={"config": {"row_open": value}})
        assert invalid.status_code == 422, invalid.text
    refused = await world.viewer.client.patch(view_url, json={"config": {"row_open": "side"}})
    assert refused.status_code == 403, refused.text

    first, second = (await world.viewer.client.get(url)).json()
    assert first["config"]["row_open"] == "center"
    assert second["config"]["row_open"] == "full"


async def test_row_display_options_are_validated_and_saved_per_view(world: World) -> None:
    client = world.editor.client
    database = await create_database(world.editor, world.general, "Rows")
    default = database["views"][0]
    assert default["config"]["row_limit"] == 25
    assert default["config"]["show_empty_no_value"] is False
    created = await client.post(
        f"/databases/{database['id']}/views",
        json={"name": "List", "layout": "list", "config": {"show_empty_no_value": True}},
    )
    assert created.status_code == 201, created.text
    url = f"/database-views/{created.json()['id']}"
    for limit in (10, 50, 100, 25, None):
        response = await client.patch(url, json={"config": {"row_limit": limit}})
        assert response.status_code == 200, response.text
        assert response.json()["config"]["row_limit"] == limit
        assert response.json()["config"]["show_empty_no_value"] is True
    for value in (False, 0, 24, "all", "25", 25.0):
        response = await client.patch(url, json={"config": {"row_limit": value}})
        assert response.status_code == 422, response.text
    for value in (None, 1, "true"):
        response = await client.patch(url, json={"config": {"show_empty_no_value": value}})
        assert response.status_code == 422, response.text
    saved = (await client.get(f"/databases/{database['id']}/views")).json()
    assert saved[0]["config"]["row_limit"] == 25
    assert saved[0]["config"]["show_empty_no_value"] is False
    assert saved[1]["config"]["row_limit"] is None
    assert saved[1]["config"]["show_empty_no_value"] is True


async def test_view_wrap_limits_are_saved_per_view(world: World) -> None:
    database = await create_database(world.owner, world.general, "Wrapped table", level_rank=0)
    notes = await add_property(world.editor, database, "Notes", "text")
    kind = await add_property(world.editor, database, "Kind", "select")
    url = f"/databases/{database['id']}/views"
    client = world.editor.client
    [original] = (await client.get(url)).json()
    assert original["config"]["property_wrap_limits"] == {}
    limits = {"title": 2, notes["id"]: 1, kind["id"]: "all"}
    created = await client.post(
        url, json={"name": "Wrapped", "config": {"property_wrap_limits": limits}}
    )
    assert created.status_code == 201, created.text
    assert created.json()["config"]["property_wrap_limits"] == limits

    view_url = f"/database-views/{created.json()['id']}"
    response = await client.patch(
        view_url, json={"config": {"property_wrap_limits": {**limits, "title": 3}}}
    )
    assert response.status_code == 200, response.text
    toggled = await client.patch(view_url, json={"config": {"wrap_cells": True}})
    assert toggled.status_code == 200, toggled.text
    read = await world.viewer.client.get(url)
    assert read.status_code == 200, read.text
    original_after, saved = read.json()
    assert original_after == original
    assert saved["config"]["wrap_cells"] is True
    assert saved["config"]["property_wrap_limits"] == {**limits, "title": 3}
    assert (
        await world.viewer.client.patch(
            view_url, json={"config": {"property_wrap_limits": {"title": 1}}}
        )
    ).status_code == 403


async def test_view_wrap_limits_are_validated(world: World, catalog: dict) -> None:
    view = catalog["database"]["views"][0]
    url = f"/database-views/{view['id']}"
    for limits in ([], None, {"missing": 2}, *({"title": v} for v in (0, 4, True, 2.0, "2"))):
        response = await world.editor.client.patch(
            url, json={"config": {"property_wrap_limits": limits}}
        )
        assert response.status_code == 422, response.text
    for value in (0, 4, True, 2.0, "2"):
        response = await world.editor.client.patch(
            url, json={"set_property_wrap_limit": {"property_id": "title", "limit": value}}
        )
        assert response.status_code == 422, response.text


@pytest.mark.parametrize("replace_active_limits", [False, True])
async def test_updating_view_wrap_preserves_deleted_property_limits(
    world: World, replace_active_limits: bool
) -> None:
    client = world.editor.client
    database = await create_database(world.editor, world.general, level_rank=0)
    first, deleted = [
        (await add_property(world.editor, database, name, "text"))["id"]
        for name in ("First", "Deleted")
    ]
    url = f"/databases/{database['id']}"
    view_url = f"/database-views/{database['views'][0]['id']}"
    initial = await client.patch(
        view_url, json={"config": {"property_wrap_limits": {"title": "all", deleted: 3}}}
    )
    assert initial.status_code == 200, initial.text

    property_url = f"{url}/properties/{deleted}"
    assert (await client.delete(property_url)).status_code == 200
    refused = await client.patch(
        view_url, json={"set_property_wrap_limit": {"property_id": deleted, "limit": 1}}
    )
    assert refused.status_code == 422, refused.text

    update = (
        {"config": {"property_wrap_limits": {first: 2}}}
        if replace_active_limits
        else {"set_property_wrap_limit": {"property_id": first, "limit": 2}}
    )
    assert (await world.viewer.client.patch(view_url, json=update)).status_code == 403
    changed = await client.patch(view_url, json=update)
    assert changed.status_code == 200, changed.text
    active = {first: 2} if replace_active_limits else {first: 2, "title": "all"}
    assert changed.json()["config"]["property_wrap_limits"] == active

    assert (await client.post(f"{property_url}/restore")).status_code == 200
    [restored] = (await client.get(f"{url}/views")).json()
    assert restored["config"]["property_wrap_limits"] == {**active, deleted: 3}


async def test_a_deleted_property_no_longer_filters(world: World, catalog: dict) -> None:
    database, price = catalog["database"], catalog["props"]["Price"]
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={"name": "Cheap", "config": {"filter": leaf(catalog, "Price", "less_than", 6)}},
        )
    ).json()
    assert await titles(world.editor, database, view_id=view["id"]) == ["Alien"]

    await world.editor.client.delete(f"/databases/{database['id']}/properties/{price['id']}")
    assert len(await titles(world.editor, database, view_id=view["id"])) == 4
    await world.editor.client.post(f"/databases/{database['id']}/properties/{price['id']}/restore")
    assert await titles(world.editor, database, view_id=view["id"]) == ["Alien"]


async def test_obsolete_saved_or_branch_does_not_match_every_row(
    world: World, catalog: dict
) -> None:
    database, price = catalog["database"], catalog["props"]["Price"]
    condition = leaf(catalog, "Price", "less_than", 6)
    remaining = leaf(catalog, "Kind", "equals", "Book")
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={
                "name": "Cheap or books",
                "config": {"filter": {"or": [{"and": [condition]}, remaining]}},
            },
        )
    ).json()
    assert "Alien" in await titles(world.editor, database, view_id=view["id"])
    await world.editor.client.delete(f"/databases/{database['id']}/properties/{price['id']}")
    assert await titles(world.editor, database, view_id=view["id"]) == await titles(
        world.editor, database, filter=remaining
    )


async def test_delete_and_restore_properties_updates_every_saved_view(
    world: World, catalog: dict
) -> None:
    database, props = catalog["database"], catalog["props"]
    kind, price = props["Kind"]["id"], props["Price"]["id"]
    film, book = option_id(props["Kind"], "Film"), option_id(props["Kind"], "Book")
    name = leaf(catalog, "Name", "equals", "Dune")
    cheap = leaf(catalog, "Price", "less_than", 6)
    client = world.editor.client
    url = f"/databases/{database['id']}"
    saved = await client.post(
        f"{url}/views",
        json={
            "name": "Board",
            "layout": "board",
            "config": {
                "group_by": kind,
                "group_order": [film, None],
                "hidden_groups": [book],
                "filter": {"or": [{"and": [leaf(catalog, "Kind", "equals", film), cheap]}, name]},
                "sorts": [{"property": kind}, {"property": price}],
                "visible_properties": [kind, "title", price],
                "property_widths": {kind: 150, price: 120},
                "property_wrap_limits": {kind: 2, "title": 3},
                "calculations": {kind: "count_values", price: "sum"},
            },
        },
    )
    assert saved.status_code == 201, saved.text
    board = saved.json()
    other = await client.patch(
        f"/database-views/{database['views'][0]['id']}",
        json={"config": {"visible_properties": [kind, price]}},
    )
    assert other.status_code == 200, other.text
    before = await run_query(world.editor, database, view_id=board["id"])
    assert before["groups"] is not None

    deleted = await client.delete(f"{url}/properties/{kind}")
    assert deleted.status_code == 200, deleted.text
    table, ungrouped = (await client.get(url)).json()["views"]
    assert table["config"]["visible_properties"] == [price]
    assert ungrouped["has_missing_properties"] is False
    assert ungrouped["config"] == {
        **board["config"],
        "group_by": None,
        "group_order": [],
        "hidden_groups": [],
        "filter": {"or": [{"and": [cheap]}, name]},
        "sorts": [{"property": price, "direction": "ascending"}],
        "visible_properties": ["title", price],
        "property_widths": {price: 120},
        "property_wrap_limits": {"title": 3},
        "calculations": {price: "sum"},
    }
    result = await run_query(world.editor, database, view_id=board["id"])
    assert result["groups"] is None
    assert [row["title"] for row in result["rows"]] == ["Alien", "Dune"]

    assert (await client.delete(f"{url}/properties/{price}")).status_code == 200
    assert await titles(world.editor, database, view_id=board["id"]) == ["Dune"]
    changed = await client.patch(
        f"/database-views/{board['id']}", json={"config": {"wrap_cells": True}}
    )
    assert changed.status_code == 200, changed.text
    assert (await client.post(f"{url}/properties/{kind}/restore")).status_code == 200
    table, regrouped = (await client.get(url)).json()["views"]
    assert table["config"]["visible_properties"] == [kind]
    assert regrouped["config"]["group_by"] == kind
    assert regrouped["config"]["visible_properties"] == [kind, "title"]
    assert regrouped["config"]["property_wrap_limits"] == {kind: 2, "title": 3}
    assert regrouped["has_missing_properties"] is False

    assert (await client.post(f"{url}/properties/{price}/restore")).status_code == 200
    table, restored = (await client.get(url)).json()["views"]
    assert table["config"] == other.json()["config"]
    assert restored["config"] == {**board["config"], "wrap_cells": True}
    after = await run_query(world.editor, database, view_id=board["id"])
    assert after["groups"] == before["groups"]
    assert [row["title"] for row in after["rows"]] == [row["title"] for row in before["rows"]]


async def patch_view_config(
    client: AsyncClient, database_id: str, view_id: str, config: dict
) -> Response:
    """Patch a view's configuration based on its current filter and schema revisions."""
    detail = (await client.get(f"/databases/{database_id}")).json()
    view = next(view for view in detail["views"] if view["id"] == view_id)
    return await client.patch(
        f"/database-views/{view_id}",
        json={
            "config": config,
            "filter_revision": view["filter_revision"],
            "schema_version": detail["schema_version"],
        },
    )


async def test_saving_active_sorts_and_filters_preserves_detached_branches(world: World) -> None:
    client = world.editor.client
    database = await create_database(world.editor, world.general, level_rank=0)
    a, b, c = [
        (await add_property(world.editor, database, name, "text"))["id"]
        for name in ("First", "Deleted", "Last")
    ]
    property_url = f"/databases/{database['id']}/properties/{b}"

    def rule(prop, value):
        return {"property": prop, "operator": "equals", "value": value}

    def sort(prop, direction="ascending"):
        return {"property": prop, "direction": direction}

    hidden = {"or": [rule(b, "x"), rule(b, "y")]}
    original = {"and": [rule(a, "A"), hidden, {"or": [rule(b, "B"), rule(c, "C")]}]}
    view_id = database["views"][0]["id"]
    saved = await patch_view_config(
        client,
        database["id"],
        view_id,
        {"sorts": [sort(a), sort(b), sort(c)], "filter": original},
    )
    assert saved.status_code == 200, saved.text
    assert (await client.delete(property_url)).status_code == 200
    edited = {
        "sorts": [sort(a, "descending"), sort(c)],
        "filter": {"and": [rule(a, "new"), {"or": [rule(c, "edited")]}]},
    }
    active = await patch_view_config(client, database["id"], view_id, edited)
    assert active.status_code == 200, active.text
    assert {k: active.json()["config"][k] for k in edited} == edited
    assert (await client.post(f"{property_url}/restore")).status_code == 200
    [view] = (await client.get(f"/databases/{database['id']}/views")).json()
    assert view["config"]["sorts"] == [sort(a, "descending"), sort(b), sort(c)]
    assert view["config"]["filter"] == {
        "and": [rule(a, "new"), hidden, {"or": [rule(b, "B"), rule(c, "edited")]}]
    }


@pytest.mark.parametrize("option", ["sorts", "filter"])
async def test_saved_view_counts_detached_rules_at_the_query_limit(
    world: World, db: AsyncSession, option: str
) -> None:
    client = world.editor.client
    database = await create_database(world.editor, world.general)
    deleted = (await add_property(world.editor, database, "Deleted", "number"))["id"]
    replacement = (await add_property(world.editor, database, "Replacement", "number"))["id"]
    view_id = database["views"][0]["id"]
    database_url = f"/databases/{database['id']}"
    property_url = f"{database_url}/properties/{deleted}"

    if option == "sorts":
        others = [
            (await add_property(world.editor, database, f"Sort {index}", "number"))["id"]
            for index in range(query_module.MAX_SORTS - 1)
        ]
        original = [{"property": prop, "direction": "ascending"} for prop in [deleted, *others]]
        edited = [*original[1:], {"property": replacement, "direction": "ascending"}]
    else:
        active = [
            {"property": replacement, "operator": "equals", "value": index}
            for index in range(query_module.MAX_FILTER_LEAVES)
        ]
        original = {"or": [{"property": deleted, "operator": "equals", "value": 0}, *active[:-1]]}
        edited = {"or": active}

    saved = await patch_view_config(client, database["id"], view_id, {option: original})
    assert saved.status_code == 200, saved.text
    assert (await client.delete(property_url)).status_code == 200
    response = await patch_view_config(client, database["id"], view_id, {option: edited})
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "database_view.detached_query_rules"

    # Also cover views already saved by an older server with an over-limit detached option.
    stored = await db.get(DatabaseView, UUID(view_id))
    assert stored is not None
    if option == "sorts":
        overflow = [original[0], *edited]
    else:
        overflow = {"or": [original["or"][0], *edited["or"]]}
    stored.config = {
        **stored.config,
        option: edited,
        DETACHED_VIEW_OPTIONS: {"properties": [deleted], "options": {option: overflow}},
    }
    await db.commit()
    assert (await client.post(f"{property_url}/restore")).status_code == 200
    [view] = (await client.get(f"{database_url}/views")).json()
    assert view["config"][option] == edited
    await run_query(world.editor, database, **{option: view["config"][option]})


@pytest.mark.parametrize("explicit_order", [True, False])
async def test_moving_a_visible_property_preserves_the_order_for_restore(
    world: World, explicit_order: bool
) -> None:
    client = world.editor.client
    database = await create_database(world.editor, world.general, level_rank=0)
    first, deleted, last, extra = [
        (await add_property(world.editor, database, name, "text"))["id"]
        for name in ("First", "Deleted", "Last", "Extra")
    ]
    url = f"/databases/{database['id']}"
    view_url = f"/database-views/{database['views'][0]['id']}"
    if explicit_order:
        saved = await client.patch(
            view_url, json={"config": {"visible_properties": [first, deleted, last]}}
        )
        assert saved.status_code == 200, saved.text

    property_url = f"{url}/properties/{deleted}"
    assert (await client.delete(property_url)).status_code == 200
    move = {"move_visible_property": {"property_id": last, "before_id": first}}
    assert (await world.viewer.client.patch(view_url, json=move)).status_code == 403
    moved = await client.patch(view_url, json=move)
    assert moved.status_code == 200, moved.text
    trailing = [] if explicit_order else [extra]
    assert moved.json()["config"]["visible_properties"] == [last, first, *trailing]
    assert moved.json()["has_missing_properties"] is False

    assert (await client.post(f"{property_url}/restore")).status_code == 200
    [restored] = (await client.get(f"{url}/views")).json()
    assert restored["config"]["visible_properties"] == [last, first, deleted, *trailing]


async def test_legacy_view_repair_keeps_other_options_and_detached_references(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, level_rank=0)
    note = (await add_property(world.owner, database, "Note", "text"))["id"]
    view = await db.get(DatabaseView, UUID(database["views"][0]["id"]))
    assert view is not None
    deleted_filter = {"property": note, "operator": "equals", "value": "keep"}
    missing = "old_property"
    view.config = {
        **view.config,
        "group_by": missing,
        "group_order": ["old_option"],
        "hidden_groups": ["old_option"],
        "date_property": missing,
        "cover": missing,
        "visible_properties": [missing, note, "title"],
        "filter": {"or": [{"property": missing, "operator": "is_empty"}, deleted_filter]},
        "wrap_cells": True,
    }
    await db.commit()

    url = f"/databases/{database['id']}"
    views = await world.viewer.client.get(f"{url}/views")
    assert views.json()[0]["has_missing_properties"] is True
    view_url = f"/database-views/{view.id}"
    repair = {"repair_missing_properties": True}
    assert (await world.viewer.client.patch(view_url, json=repair)).status_code == 403

    client = world.owner.client
    assert (await client.delete(f"{url}/properties/{note}")).status_code == 200
    detail = (await client.get(url)).json()
    assert detail["views"][0]["has_missing_properties"] is True
    repaired = await client.patch(view_url, json=repair)
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["has_missing_properties"] is False
    config = repaired.json()["config"]
    assert config["filter"] is None
    assert config["visible_properties"] == ["title"]
    assert config["group_by"] is config["date_property"] is config["cover"] is None
    assert config["group_order"] == config["hidden_groups"] == []
    assert config["wrap_cells"] is True

    assert (await client.post(f"{url}/properties/{note}/restore")).status_code == 200
    [restored] = (await client.get(url)).json()["views"]
    assert restored["has_missing_properties"] is False
    assert restored["config"] == {
        **config,
        "visible_properties": [note, "title"],
        "filter": {"or": [deleted_filter]},
    }


async def test_unmapped_type_change_suspends_only_views_using_the_property(
    world: World, catalog: dict
) -> None:
    database = catalog["database"]
    code = await add_property(world.editor, database, "Code", "text")
    condition = {"property": code["id"], "operator": "equals", "value": "abc"}
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={"name": "Coded", "config": {"filter": condition}},
        )
    ).json()
    converted = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{code['id']}/convert", json={"type": "number"}
    )
    assert converted.status_code == 200, converted.text

    assert await titles(world.editor, database, view_id=view["id"]) == []
    assert len(await titles(world.editor, database, view_id=database["views"][0]["id"])) == 4


@pytest.mark.parametrize(
    ("target", "operator", "values", "original_rows"),
    [
        ("person", "equals", ["Open"], {"Open work"}),
        ("person", "is_any_of", ["Open", "Closed"], {"Open work", "Closed work"}),
        ("person", "is_none_of", ["Open", "Closed"], {"Blocked work"}),
        ("multi_select", "equals", ["Open"], {"Open work"}),
    ],
)
async def test_mapped_conversion_suspends_the_entire_filter(
    world: World, target: str, operator: str, values: list[str], original_rows: set[str]
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general, level_rank=0)
    stage = await add_property(
        actor,
        database,
        "Stage",
        "select",
        options=[
            {"name": name}
            for name in (
                "Open",
                "Closed",
                "Blocked",
            )
        ],
    )
    for name in ("Open", "Closed", "Blocked"):
        await create_row(actor, database, f"{name} work", values={stage["id"]: name})

    options = [option_id(stage, value) for value in values]
    stage_leaf = {
        "property": stage["id"],
        "operator": operator,
        "value": options[0] if operator == "equals" else options,
    }
    other = {"property": "title", "operator": "equals", "value": "Closed work"}
    original = {"or": [{"and": [stage_leaf]}, other]}
    base = f"/databases/{database['id']}"
    view = await actor.client.post(
        f"{base}/views", json={"name": "Work", "config": {"filter": original}}
    )
    assert view.status_code == 201, view.text
    view_id = view.json()["id"]
    assert set(await titles(world.viewer, database, view_id=view_id)) == original_rows | {
        "Closed work"
    }

    mapping = (
        {
            "Open": [str(world.editor.id)],
            "Closed": [str(world.admin.id)],
            "Blocked": [str(world.viewer.id)],
        }
        if target == "person"
        else {"Open": ["Closed"]}
    )
    converted = await actor.client.post(
        f"{base}/properties/{stage['id']}/convert", json={"type": target, "mapping": mapping}
    )
    assert converted.status_code == 200, converted.text
    views = (await actor.client.get(f"{base}/views")).json()
    saved = next(item["config"]["filter"] for item in views if item["id"] == view_id)
    assert saved == {"or": [{"and": [{**stage_leaf, "needs_repair": True}]}, other]}

    assert await titles(actor, database, view_id=view_id) == []
    assert await titles(world.viewer, database, view_id=view_id, filter_mode="replace") == []
    assert await titles(actor, database, view_id=view_id, filter=other, filter_mode="replace") == []


@pytest.mark.parametrize("edit", ["none", "filter", "rename"])
async def test_conversion_undo_restores_only_an_unedited_view_filter(
    world: World, edit: str
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    stage = await add_property(
        actor, database, "Stage", "select", options=[{"name": "Open"}, {"name": "Closed"}]
    )
    priority = await add_property(
        actor,
        database,
        "Priority",
        "select",
        options=[
            {"name": "High"},
            {"name": "Urgent"},
        ],
    )
    await create_row(actor, database, "Open work", values={stage["id"]: "Open"})
    await create_row(actor, database, "High work", values={priority["id"]: "High"})
    await create_row(
        actor, database, "Urgent work", values={stage["id"]: "Closed", priority["id"]: "Urgent"}
    )
    stage_leaf = {"property": stage["id"], "operator": "equals", "value": option_id(stage, "Open")}
    high = {"property": priority["id"], "operator": "equals", "value": option_id(priority, "High")}
    urgent = {**high, "value": option_id(priority, "Urgent")}
    original = {"or": [stage_leaf, high]}
    base = f"/databases/{database['id']}"
    view = await actor.client.post(
        f"{base}/views", json={"name": "Work", "config": {"filter": original}}
    )
    assert view.status_code == 201, view.text
    view_id = view.json()["id"]
    view_url = f"/database-views/{view_id}"
    prop_url = f"{base}/properties/{stage['id']}"
    conversion = await actor.client.post(
        f"{prop_url}/convert",
        json={
            "type": "person",
            "mapping": {"Open": [str(world.editor.id)], "Closed": [str(world.admin.id)]},
        },
    )
    assert conversion.status_code == 200, conversion.text
    schema_version = (await actor.client.get(base)).json()["schema_version"]
    repair = {**stage_leaf, "needs_repair": True}
    suspended = {"or": [repair, high]}
    revision = view.json()["filter_revision"] + 1
    if edit == "filter":
        suspended = {"or": [repair, urgent]}
        updated = await actor.client.patch(
            view_url,
            json={
                "config": {"filter": suspended},
                "filter_revision": revision,
                "schema_version": schema_version,
            },
        )
        revision += 1
        assert updated.status_code == 200, updated.text
        assert updated.json()["config"]["filter"] == suspended
    elif edit == "rename":
        updated = await actor.client.patch(view_url, json={"name": "Renamed"})
        assert updated.status_code == 200, updated.text
        assert updated.json()["config"]["filter"] == suspended
    assert await titles(actor, database, view_id=view_id) == []

    undone = await actor.client.post(
        f"{prop_url}/undo-conversion", json={"undo_id": conversion.json()["undo_id"]}
    )
    assert undone.status_code == 200, undone.text
    views = (await actor.client.get(f"{base}/views")).json()
    schema_version = (await actor.client.get(base)).json()["schema_version"]
    saved = next(item for item in views if item["id"] == view_id)
    assert saved["config"]["filter"] == (original if edit == "none" else suspended)
    assert saved["filter_revision"] == revision + 1
    if edit == "none":
        assert set(await titles(actor, database, view_id=view_id)) == {"Open work", "High work"}
    else:
        assert await titles(actor, database, view_id=view_id) == []
        fixed = {"or": [stage_leaf, urgent]} if edit == "filter" else high
        updated = await actor.client.patch(
            view_url,
            json={
                "config": {"filter": fixed},
                "filter_revision": saved["filter_revision"],
                "schema_version": schema_version,
            },
        )
        assert updated.status_code == 200, updated.text
        assert set(await titles(actor, database, view_id=view_id)) == (
            {"Open work", "Urgent work"} if edit == "filter" else {"High work"}
        )


async def test_filter_saves_require_the_current_revision_after_a_type_conversion(
    world: World, catalog: dict
) -> None:
    database = catalog["database"]
    base = f"/databases/{database['id']}"
    editor = world.editor.client
    owner = world.owner.client
    site = leaf(catalog, "Site", "equals", "https://dune.example")
    title = leaf(catalog, "Name", "contains", "Dun")
    created = await editor.post(
        f"{base}/views", json={"name": "Dune", "config": {"filter": {"and": [site, title]}}}
    )
    assert created.status_code == 201, created.text
    view = created.json()
    view_url = f"/database-views/{view['id']}"
    conversion = await owner.post(
        f"{base}/properties/{site['property']}/convert", json={"type": "text"}
    )
    assert conversion.status_code == 200, conversion.text
    schema_version = (await editor.get(base)).json()["schema_version"]

    # The old URL equality also validates for Text, so schema validation alone accepts it.
    stale_filter = {"and": [site, {**title, "value": "Dune"}]}
    for revision in ({}, {"filter_revision": view["filter_revision"]}):
        response = await editor.patch(
            view_url,
            json={"config": {"filter": stale_filter}, "schema_version": schema_version, **revision},
        )
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "database_view.filter_revision_conflict"

    renamed = await owner.patch(view_url, json={"name": "Links"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["config"]["filter"] == {"and": [{**site, "needs_repair": True}, title]}
    revision = renamed.json()["filter_revision"]
    assert revision == view["filter_revision"] + 1
    resized = await editor.patch(view_url, json={"config": {"property_widths": {"title": 240}}})
    assert resized.status_code == 200, resized.text
    assert resized.json()["filter_revision"] == revision
    assert (
        await titles(
            world.editor, database, view_id=view["id"], filter_mode="replace", filter=title
        )
        == []
    )

    fixed = {"and": [{**site, "operator": "contains", "value": "dune.example"}, title]}
    repaired = await editor.patch(
        view_url,
        json={
            "config": {"filter": fixed},
            "filter_revision": revision,
            "schema_version": schema_version,
        },
    )
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["filter_revision"] == revision + 1
    assert await titles(world.editor, database, view_id=view["id"]) == ["Dune"]

    stale_clear = await owner.patch(
        view_url,
        json={
            "config": {"filter": None},
            "filter_revision": revision,
            "schema_version": schema_version,
        },
    )
    assert stale_clear.status_code == 409, stale_clear.text
    assert await titles(world.editor, database, view_id=view["id"]) == ["Dune"]


async def test_filter_draft_conflicts_after_conversion_on_an_unfiltered_view(world: World) -> None:
    database = await create_database(world.editor, world.general)
    stage = await add_property(
        world.editor, database, "Stage", "select", options=[{"name": "Open"}]
    )
    await create_row(world.editor, database, "Work", values={stage["id"]: "Open"})
    base = f"/databases/{database['id']}"
    editor = world.editor.client
    initial = (await editor.get(base)).json()
    first = initial["views"][0]
    condition = {"property": stage["id"], "operator": "equals", "value": option_id(stage, "Open")}
    conversion = await world.owner.client.post(
        f"{base}/properties/{stage['id']}/convert",
        json={
            "type": "status",
            "mapping": {"Open": ["Done"]},
            "config": {
                "options": [
                    {"id": condition["value"], "name": "Open", "group": "to_do"},
                    {"name": "Done", "group": "complete"},
                ],
            },
        },
    )
    assert conversion.status_code == 200, conversion.text
    converted = (await editor.get(base)).json()
    assert converted["views"][0]["filter_revision"] == first["filter_revision"]
    status = next(prop for prop in converted["properties"] if prop["id"] == stage["id"])
    assert (await run_query(world.editor, database))["rows"][0]["values"][stage["id"]] == (
        option_id(status, "Done")
    )
    payload = {"config": {"filter": condition}, "filter_revision": first["filter_revision"]}
    view_url = f"/database-views/{first['id']}"
    for version in ({}, {"schema_version": initial["schema_version"]}):
        rejected = await editor.patch(view_url, json={**payload, **version})
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["code"] == "database_view.filter_revision_conflict"
    assert (await editor.get(base)).json()["views"][0]["config"]["filter"] is None

    # The old option remains a valid filter value in the new schema. Only the version rejects it.
    fresh = await editor.patch(
        view_url, json={**payload, "schema_version": converted["schema_version"]}
    )
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["config"]["filter"] == condition


async def test_copy_and_restore_preserve_suspended_filters(world: World, catalog: dict) -> None:
    database = catalog["database"]
    base = f"/databases/{database['id']}"
    editor = world.editor.client
    condition = leaf(catalog, "Site", "equals", "https://dune.example")
    created = await editor.post(
        f"{base}/views", json={"name": "Links", "config": {"filter": condition}}
    )
    assert created.status_code == 201, created.text
    view_id = created.json()["id"]
    view_url = f"/database-views/{view_id}"
    converted = await editor.post(
        f"{base}/properties/{condition['property']}/convert", json={"type": "text"}
    )
    assert converted.status_code == 200, converted.text
    marked = {**condition, "needs_repair": True}
    assert (
        await editor.post(f"{base}/views", json={"name": "Forged", "config": {"filter": marked}})
    ).status_code == 422
    assert (
        await world.viewer.client.post(f"{view_url}/duplicate", json={"name": "Unauthorized copy"})
    ).status_code == 404
    copy = await editor.post(f"{view_url}/duplicate", json={"name": "Copy"})
    assert copy.status_code == 201, copy.text
    assert copy.json()["config"]["filter"] == marked
    assert await titles(world.editor, database, view_id=copy.json()["id"]) == []

    assert (await editor.delete(view_url)).status_code == 204
    assert view_id not in {view["id"] for view in (await editor.get(f"{base}/views")).json()}
    assert (await editor.post(f"{base}/query", json={"view_id": view_id})).status_code == 404
    restore_url = f"{base}/views/{view_id}/restore"
    assert (await world.viewer.client.post(restore_url)).status_code == 404
    restored = await editor.post(restore_url)
    assert restored.status_code == 200, restored.text
    assert restored.json()["id"] == view_id
    assert restored.json()["config"]["filter"] == marked
    assert await titles(world.editor, database, view_id=view_id) == []
    assert (await editor.post(restore_url)).status_code == 404


async def test_search_matches_titles(world: World, catalog: dict) -> None:
    assert await titles(world.editor, catalog["database"], search="DU") == ["Dune"]
    assert await titles(world.editor, catalog["database"], search="%") == []
    assert date.today()  # keeps the import used across Python versions


async def test_a_filter_can_replace_the_one_of_the_view(world: World, catalog: dict) -> None:
    database = catalog["database"]
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={
                "name": "Films",
                "config": {
                    "filter": leaf(catalog, "Kind", "equals", "Film"),
                    "group_by": catalog["props"]["Kind"]["id"],
                },
            },
        )
    ).json()
    expensive = leaf(catalog, "Price", "greater_than", 6)

    # By default the filter is added to the one of the view.
    assert await titles(world.editor, database, view_id=view["id"], filter=expensive) == ["Contact"]
    anded = await titles(
        world.editor, database, view_id=view["id"], filter=expensive, filter_mode="and"
    )
    assert anded == ["Contact"]
    # Replacing it tries the filter alone, over the same view (sorts, groups) and rows.
    replaced = await titles(
        world.editor, database, view_id=view["id"], filter=expensive, filter_mode="replace"
    )
    assert replaced == ["Dune", "Contact"]
    # Replacing with no filter looks at every row; the saved view is left as it was.
    everything = await titles(world.editor, database, view_id=view["id"], filter_mode="replace")
    assert len(everything) == 4
    assert (await run_query(world.editor, database, view_id=view["id"]))["groups"] is not None
    ungrouped = await run_query(
        world.editor, database, view_id=view["id"], filter_mode="replace", group_by=None
    )
    assert ungrouped["groups"] is None
    assert len(ungrouped["rows"]) == 4
    assert await titles(world.editor, database, view_id=view["id"]) == ["Alien", "Contact"]
    stored = (await world.editor.client.get(f"/databases/{database['id']}/views")).json()
    saved = next(v for v in stored if v["id"] == view["id"])
    assert saved["config"]["filter"] == view["config"]["filter"]
    # A bad filter is refused in both modes, and so is an unknown mode.
    bad = {"property": "nope", "operator": "equals", "value": 1}
    for mode in ("and", "replace"):
        refused = await world.editor.client.post(
            f"/databases/{database['id']}/query",
            json={"view_id": view["id"], "filter": bad, "filter_mode": mode},
        )
        assert refused.status_code == 422
    unknown = await world.editor.client.post(
        f"/databases/{database['id']}/query", json={"filter_mode": "or"}
    )
    assert unknown.status_code == 422


async def test_replacing_the_filter_never_shows_rows_the_caller_cannot_read(
    world: World, catalog: dict
) -> None:
    database = catalog["database"]
    dune = next(
        row for row in (await run_query(world.owner, database))["rows"] if row["title"] == "Dune"
    )
    raised = await world.owner.client.put(f"/pages/{dune['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={"name": "Films", "config": {"filter": leaf(catalog, "Kind", "equals", "Film")}},
        )
    ).json()

    everything = await titles(world.editor, database, view_id=view["id"], filter_mode="replace")
    assert everything == ["Alien", "Contact", "Emma"]
    result = await run_query(world.editor, database, view_id=view["id"], filter_mode="replace")
    assert result["total"] == 3


@pytest.mark.parametrize("legacy", [False, True])
async def test_adding_and_resizing_preserve_deleted_column_settings(
    world: World, legacy: bool
) -> None:
    actor = world.editor
    database = await create_database(actor, world.general)
    a, b, c = [(await add_property(actor, database, name, "text"))["id"] for name in "ABC"]
    view = f"/database-views/{database['views'][0]['id']}"

    async def patch(**change):
        response = await actor.client.patch(view, json=change)
        assert response.status_code == 200, response.text
        return response.json()["config"]

    await patch(config={"visible_properties": [a, b, c], "property_widths": {b: 245}})
    property_url = f"/databases/{database['id']}/properties/{b}"
    assert (await actor.client.delete(property_url)).status_code == 200
    d = (await add_property(actor, database, "D", "text"))["id"]
    if legacy:
        active = await patch(config={"visible_properties": [a, c, d], "property_widths": {a: 120}})
    else:
        await patch(set_property_visibility={"property_id": d, "visible": True})
        active = await patch(set_property_width={"property_id": a, "width": 120})
    assert active["visible_properties"] == [a, c, d]
    assert active["property_widths"] == {a: 120}
    assert (await actor.client.post(f"{property_url}/restore")).status_code == 200
    [restored] = (await actor.client.get(f"/databases/{database['id']}/views")).json()
    assert restored["config"]["visible_properties"] == [a, b, c, d]
    assert restored["config"]["property_widths"] == {a: 120, b: 245}


async def test_column_visibility_patches_keep_implicit_order_and_restore_hidden_columns(
    world: World,
) -> None:
    database = await create_database(world.editor, world.general)
    a, b, c = [(await add_property(world.editor, database, name, "text"))["id"] for name in "ABC"]
    client = world.editor.client
    view = f"/database-views/{database['views'][0]['id']}"

    async def visible(prop, show):
        result = await client.patch(
            view, json={"set_property_visibility": {"property_id": prop, "visible": show}}
        )
        assert result.status_code == 200, result.text
        return result.json()["config"]["visible_properties"]

    assert await visible(c, True) is None
    url = f"/databases/{database['id']}/properties/{b}"
    assert (await client.delete(url)).status_code == 200
    assert await visible(a, False) == [c]
    assert await visible(a, True) == [c, a]
    assert (await client.post(f"{url}/restore")).status_code == 200
    [restored] = (await client.get(f"/databases/{database['id']}/views")).json()
    assert restored["config"]["visible_properties"] == [b, c, a]
