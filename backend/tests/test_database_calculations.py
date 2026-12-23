"""Calculations under the columns of a view, and per group: what they count, and for whom."""

import asyncio
import json
import uuid
from datetime import UTC, datetime

import pytest

from syna.databases import calculations as calculations_module
from syna.databases import compute, formula
from syna.databases.compute import RowData
from syna.databases.properties import Property, PropertyType

from .conftest import Actor, World
from .database_support import add_property, create_database, create_row, option_id


async def calculate(actor: Actor, database: dict, **body: object) -> dict:
    response = await actor.client.post(f"/databases/{database['id']}/calculations", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def by_property(result: dict) -> dict[str, dict]:
    return {item["property"]: item for item in result["results"]}


def value(result: dict, prop: dict) -> object:
    return by_property(result)[prop["id"]]["value"]


@pytest.fixture
async def shop(world: World) -> dict:
    """Four rows with one property of each kind that calculations treat differently."""
    database = await create_database(world.editor, world.general, "Shop")
    props = {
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
        "When": await add_property(world.editor, database, "When", "date"),
        "Done": await add_property(world.editor, database, "Done", "checkbox"),
        "Notes": await add_property(world.editor, database, "Notes", "text"),
        "Owner": await add_property(world.editor, database, "Owner", "person"),
        "Double": await add_property(
            world.editor, database, "Double", "formula", expression='prop("Price") * 2'
        ),
    }
    rows = [
        (
            "Dune",
            {
                "Price": 10,
                "Kind": "Book",
                "Tags": ["classic"],
                "When": "2026-11-17",
                "Done": True,
                "Notes": "spice",
                "Owner": [str(world.admin.id)],
            },
        ),
        (
            "Alien",
            {
                "Price": 5.5,
                "Kind": "Film",
                "Tags": ["classic", "new"],
                "When": "2026-11-10",
                "Notes": "space",
                "Owner": [str(world.admin.id), str(world.editor.id)],
            },
        ),
        ("Contact", {"Price": 20, "Kind": "Film", "When": "2026-12-01", "Notes": "space"}),
        ("Emma", {"Tags": ["new"]}),
    ]
    for title, values in rows:
        await create_row(
            world.editor, database, title, values={props[k]["id"]: v for k, v in values.items()}
        )
    return {"database": database, "props": props}


def ask(shop: dict, **functions: str) -> dict:
    """The ``calculations`` of a request: ``{property id: function}`` by property name."""
    return {
        "calculations": {
            ("title" if name == "Name" else shop["props"][name]["id"]): function
            for name, function in functions.items()
        }
    }


EXPECTED = [
    ("Price", "sum", 35.5),
    ("Price", "average", 35.5 / 3),
    ("Price", "median", 10),
    ("Price", "min", 5.5),
    ("Price", "max", 20),
    ("Price", "range", 14.5),
    ("Price", "count", 4),
    ("Price", "count_values", 3),
    ("Price", "count_unique", 3),
    ("Price", "count_empty", 1),
    ("Price", "percent_empty", 25),
    ("Price", "percent_not_empty", 75),
    ("Double", "sum", 71),
    ("Double", "max", 40),
    ("When", "earliest", "2026-11-10"),
    ("When", "latest", "2026-12-01"),
    ("When", "range", 21),
    ("When", "count_empty", 1),
    ("Kind", "count_unique", 2),
    ("Kind", "percent_empty", 25),
    ("Tags", "count_unique", 2),
    ("Tags", "count_values", 3),
    ("Done", "count_values", 1),
    ("Done", "count_empty", 3),
    ("Done", "percent_not_empty", 25),
    ("Notes", "count_unique", 2),
    ("Notes", "count_empty", 1),
    ("Owner", "count_unique", 2),
    ("Owner", "count_values", 2),
    ("Name", "count_unique", 4),
    ("Name", "count_empty", 0),
]


@pytest.mark.parametrize(("name", "function", "expected"), EXPECTED)
async def test_calculations_per_property(
    world: World, shop: dict, name: str, function: str, expected: object
) -> None:
    result = await calculate(world.editor, shop["database"], **ask(shop, **{name: function}))

    assert result["total"] == 4
    [item] = result["results"]
    assert item["function"] == function
    assert item["error"] is None
    assert item["code"] is None
    assert item["value"] == pytest.approx(expected)


async def test_count_unique_reads_nested_formula_lists(world: World, shop: dict) -> None:
    same = await add_property(
        world.editor, shop["database"], "Same", "formula", expression="[[[1]], [[1]]]"
    )
    apart = await add_property(
        world.editor, shop["database"], "Apart", "formula", expression="[[[true]], [[1]]]"
    )
    result = await calculate(
        world.editor,
        shop["database"],
        calculations={same["id"]: "count_unique", apart["id"]: "count_unique"},
    )
    found = by_property(result)
    assert (found[same["id"]]["value"], found[same["id"]]["error"]) == (1, None)
    assert (found[apart["id"]]["value"], found[apart["id"]]["error"]) == (2, None)


async def test_count_unique_reads_a_day_and_its_midnight_as_one_value(
    world: World, shop: dict
) -> None:
    # Three days, one of them on two rows; read as a day or as the instant of its midnight.
    when = shop["props"]["When"]["id"]
    await create_row(world.editor, shop["database"], "Again", values={when: "2026-11-17"})
    day, midnight = 'prop("When")', 'dateAdd(prop("When"), 0, "hours")'
    expressions = {
        "Either": f'if(prop("Name") == "Dune", {midnight}, {day})',
        "Both": f"if(empty({day}), [], [{day}, {midnight}])",
        "Nested": f"if(empty({day}), [], [[{day}], [{midnight}]])",
    }
    props = [
        await add_property(world.editor, shop["database"], name, "formula", expression=source)
        for name, source in expressions.items()
    ]
    result = await calculate(
        world.editor,
        shop["database"],
        calculations={prop["id"]: "count_unique" for prop in props},
    )
    found = by_property(result)
    assert [found[prop["id"]]["value"] for prop in props] == [3, 3, 3]


async def test_a_cell_past_the_formula_limits_is_never_left_out_of_a_calculation(
    world: World, shop: dict
) -> None:
    items = "[" + ",".join(["1"] * 25) + "]"
    heavy = f"{items}.map({items}.map({items}.map(1))).length()"
    prop = await add_property(
        world.editor,
        shop["database"],
        "Heavy",
        "formula",
        expression=f'if(prop("Name") == "Dune", {heavy}, prop("Price"))',
    )
    reading = await add_property(
        world.editor, shop["database"], "Reading", "formula", expression='prop("Heavy") + 1'
    )
    result = await calculate(
        world.editor, shop["database"], calculations={prop["id"]: "sum", reading["id"]: "sum"}
    )
    for found in result["results"]:
        assert (found["value"], found["code"]) == (None, "too_large")


async def test_a_branch_a_formula_does_not_take_is_never_computed(world: World, shop: dict) -> None:
    items = "[" + ",".join(["1"] * 25) + "]"
    heavy = f"{items}.map({items}.map({items}.map(1))).length()"
    await add_property(
        world.editor,
        shop["database"],
        "Heavy",
        "formula",
        expression=f'if(prop("Name") == "Dune", {heavy}, 1)',
    )
    skipped = await add_property(
        world.editor,
        shop["database"],
        "Skipped",
        "formula",
        expression='if(true, 7, prop("Heavy"))',
    )
    taken = await add_property(
        world.editor,
        shop["database"],
        "Taken",
        "formula",
        expression='if(prop("Name") == "Dune", prop("Heavy"), 7)',
    )
    result = await calculate(
        world.editor, shop["database"], calculations={skipped["id"]: "sum", taken["id"]: "sum"}
    )
    found = by_property(result)
    assert (found[skipped["id"]]["value"], found[skipped["id"]]["code"]) == (28, None)
    assert (found[taken["id"]]["value"], found[taken["id"]]["code"]) == (None, "too_large")


async def test_a_cell_past_the_list_limit_is_never_left_out_of_a_calculation(
    world: World, shop: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Alien has two tags: past a limit of one item, only its list is too long.
    monkeypatch.setattr(formula, "MAX_LIST", 1)
    count = await add_property(
        world.editor,
        shop["database"],
        "Count",
        "formula",
        expression='prop("Tags").filter(true).length()',
    )
    reading = await add_property(
        world.editor, shop["database"], "Reading", "formula", expression='prop("Count") + 1'
    )
    result = await calculate(
        world.editor, shop["database"], calculations={count["id"]: "sum", reading["id"]: "sum"}
    )
    for found in result["results"]:
        assert (found["value"], found["code"]) == (None, "too_large")


async def test_the_work_of_every_formula_cell_is_charged_to_the_view(
    world: World, shop: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = "[" + ",".join(["1"] * 25) + "]"
    expression = f"{items}.map({items}.map(1)).length()"
    spent = formula.Spent()
    formula.evaluate(formula.parse(expression), {}, spent=spent)
    work = spent.steps + spent.visits
    prop = await add_property(
        world.editor, shop["database"], "Work", "formula", expression=expression
    )
    body = {"calculations": {prop["id"]: "sum"}}
    # Each of the four cells fits the budget, all of them do not.
    monkeypatch.setattr(compute, "EVALUATION_BUDGET", 2 * work)
    [found] = (await calculate(world.editor, shop["database"], **body))["results"]
    assert (found["value"], found["code"]) == (None, "too_large")
    monkeypatch.setattr(compute, "EVALUATION_BUDGET", 5 * work)
    [found] = (await calculate(world.editor, shop["database"], **body))["results"]
    assert (found["value"], found["code"]) == (100, None)


async def test_a_view_stores_its_calculations(world: World, shop: dict) -> None:
    database, props = shop["database"], shop["props"]
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={
                "name": "Totals",
                "config": {
                    "calculations": {props["Price"]["id"]: "sum", props["When"]["id"]: "latest"}
                },
            },
        )
    ).json()
    assert view["config"]["calculations"] == {
        props["Price"]["id"]: "sum",
        props["When"]["id"]: "latest",
    }

    result = await calculate(world.editor, database, view_id=view["id"])
    assert [(item["function"], item["value"]) for item in result["results"]] == [
        ("sum", 35.5),
        ("latest", "2026-12-01"),
    ]
    # The ones sent with the request are used instead, to try before saving.
    other = await calculate(world.editor, database, view_id=view["id"], **ask(shop, Price="max"))
    assert [(item["function"], item["value"]) for item in other["results"]] == [("max", 20)]
    # An update names the whole map; "none" leaves a property out.
    updated = await world.editor.client.patch(
        f"/database-views/{view['id']}",
        json={
            "config": {
                "calculations": {props["Price"]["id"]: "average", props["When"]["id"]: "none"}
            }
        },
    )
    assert updated.json()["config"]["calculations"] == {props["Price"]["id"]: "average"}
    # A view that was never given calculations has none.
    plain = (await world.editor.client.get(f"/databases/{database['id']}/views")).json()[0]
    assert (await calculate(world.editor, database, view_id=plain["id"]))["results"] == []


async def test_calculations_are_checked_against_the_type(world: World, shop: dict) -> None:
    database, props = shop["database"], shop["props"]
    url = f"/databases/{database['id']}/views"
    for config in (
        {props["Kind"]["id"]: "sum"},
        {props["Price"]["id"]: "earliest"},
        {props["When"]["id"]: "average"},
        {props["Notes"]["id"]: "median"},
        {"nope": "count"},
        {props["Price"]["id"]: "variance"},
    ):
        refused = await world.editor.client.post(
            url, json={"name": "Bad", "config": {"calculations": config}}
        )
        assert refused.status_code == 422, config
        asked = await world.editor.client.post(
            f"/databases/{database['id']}/calculations", json={"calculations": config}
        )
        assert asked.status_code == 422, config


async def test_a_property_retyped_since_no_longer_calculates(world: World, shop: dict) -> None:
    database, props = shop["database"], shop["props"]
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={
                "name": "Totals",
                "config": {
                    "calculations": {props["Price"]["id"]: "sum", props["Kind"]["id"]: "count"}
                },
            },
        )
    ).json()
    converted = await world.editor.client.post(
        f"/databases/{database['id']}/properties/{props['Price']['id']}/convert",
        json={"type": "text"},
    )
    assert converted.status_code == 200, converted.text
    await world.editor.client.delete(
        f"/databases/{database['id']}/properties/{props['Kind']['id']}"
    )

    assert (await calculate(world.editor, database, view_id=view["id"]))["results"] == []


async def test_calculations_follow_the_filter(world: World, shop: dict) -> None:
    database, props = shop["database"], shop["props"]
    films = {"property": props["Kind"]["id"], "operator": "equals", "value": "Film"}
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={"name": "Films", "config": {"filter": films}},
        )
    ).json()
    sum_price = ask(shop, Price="sum")

    seen = await calculate(world.editor, database, view_id=view["id"], **sum_price)
    assert (seen["total"], value(seen, props["Price"])) == (2, 25.5)
    cheap = {"property": props["Price"]["id"], "operator": "less_than", "value": 10}
    narrowed = await calculate(
        world.editor, database, view_id=view["id"], filter=cheap, **sum_price
    )
    assert (narrowed["total"], value(narrowed, props["Price"])) == (1, 5.5)
    replaced = await calculate(
        world.editor, database, view_id=view["id"], filter=cheap, filter_mode="replace", **sum_price
    )
    assert (replaced["total"], value(replaced, props["Price"])) == (1, 5.5)
    everything = await calculate(
        world.editor, database, view_id=view["id"], filter_mode="replace", **sum_price
    )
    assert (everything["total"], value(everything, props["Price"])) == (4, 35.5)
    searched = await calculate(world.editor, database, search="DU", **sum_price)
    assert (searched["total"], value(searched, props["Price"])) == (1, 10)


async def test_a_view_of_another_database_is_not_found(world: World, shop: dict) -> None:
    other = await create_database(world.editor, world.general, "Other")
    view = (await world.editor.client.get(f"/databases/{other['id']}/views")).json()[0]

    response = await world.editor.client.post(
        f"/databases/{shop['database']['id']}/calculations", json={"view_id": view["id"]}
    )
    assert response.status_code == 404


async def test_read_access_is_enough_and_strangers_find_nothing(world: World, shop: dict) -> None:
    database = shop["database"]
    body = ask(shop, Price="sum")
    public = await create_database(world.owner, world.general, "Public", level_rank=0)
    await create_row(world.owner, public, "x")

    assert (
        await world.viewer.client.post(f"/databases/{public['id']}/calculations", json={})
    ).status_code == 200
    for actor in (world.outsider,):
        response = await actor.client.post(f"/databases/{database['id']}/calculations", json=body)
        assert response.status_code == 404


async def test_a_read_only_token_calculates_with_get(world: World, api, shop: dict) -> None:
    client, _ = await api.token(world.editor, read_only=True)
    database, price = shop["database"], shop["props"]["Price"]
    query = json.dumps({"calculations": {price["id"]: "sum"}})

    response = await client.get(f"/databases/{database['id']}/calculations", params={"q": query})

    assert response.status_code == 200, response.text
    assert response.json()["results"][0]["value"] == 35.5
    bad = await client.get(f"/databases/{database['id']}/calculations", params={"q": "{"})
    assert bad.status_code == 422


# --- Rows and values the caller cannot read ---------------------------------


async def raise_level(world: World, row: dict, level: int) -> None:
    response = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": level})
    assert response.status_code == 200, response.text


async def build(world: World, title: str, *, with_secret: bool) -> tuple[dict, dict]:
    """A public database with three readable rows, and one more raised above the viewer."""
    database = await create_database(world.owner, world.general, title, level_rank=0)
    props = {
        "Amount": await add_property(world.owner, database, "Amount", "number"),
        "Stage": await add_property(
            world.owner, database, "Stage", "select", options=[{"name": "Open"}, {"name": "Won"}]
        ),
        "Due": await add_property(world.owner, database, "Due", "date"),
        "Done": await add_property(world.owner, database, "Done", "checkbox"),
        "Tags": await add_property(
            world.owner,
            database,
            "Tags",
            "multi_select",
            options=[{"name": "a"}, {"name": "b"}, {"name": "c"}],
        ),
    }
    visible = [
        ("One", {"Amount": 5, "Stage": "Open", "Due": "2026-11-01", "Tags": ["a"]}),
        ("Two", {"Amount": 7, "Stage": "Won", "Due": "2026-11-05", "Done": True, "Tags": ["a"]}),
        ("Three", {"Stage": "Open", "Tags": ["b"]}),
    ]
    for row_title, values in visible:
        await create_row(
            world.owner, database, row_title, values={props[k]["id"]: v for k, v in values.items()}
        )
    if with_secret:
        secret = await create_row(
            world.owner,
            database,
            "Acquire Globex",
            values={
                props["Amount"]["id"]: 900,
                props["Stage"]["id"]: "Won",
                props["Due"]["id"]: "2027-01-01",
                props["Done"]["id"]: True,
                props["Tags"]["id"]: ["a", "c"],
            },
        )
        await raise_level(world, secret, 20)
    return database, props


EVERYTHING = {
    "Amount": ["sum", "average", "median", "min", "max", "range", "count_empty", "count_unique"],
    "Stage": ["count_unique", "count_empty", "percent_empty"],
    "Due": ["earliest", "latest", "range", "percent_not_empty"],
    "Done": ["count_values", "percent_empty"],
    "Tags": ["count_unique", "count_values"],
    "Name": ["count", "count_unique"],
}


def every_calculation(props: dict, name: str) -> dict:
    return props["Name"] if name == "Name" else props[name]


async def test_a_hidden_row_changes_no_calculation(world: World) -> None:
    with_secret, props_a = await build(world, "With", with_secret=True)
    without, props_b = await build(world, "Without", with_secret=False)

    for function_set in range(8):
        picked = {
            ("title" if name == "Name" else props_a[name]["id"]): functions[
                function_set % len(functions)
            ]
            for name, functions in EVERYTHING.items()
        }
        mirrored = {
            ("title" if name == "Name" else props_b[name]["id"]): functions[
                function_set % len(functions)
            ]
            for name, functions in EVERYTHING.items()
        }
        seen = await calculate(world.viewer, with_secret, calculations=picked)
        control = await calculate(world.viewer, without, calculations=mirrored)

        def anonymous(result: dict, props: dict) -> list:
            names = {("title" if n == "Name" else props[n]["id"]): n for n in EVERYTHING}
            return [
                (
                    names[item["property"]],
                    item["function"],
                    item["value"],
                    item["error"],
                    item["code"],
                )
                for item in result["results"]
            ] + [result["total"]]

        assert anonymous(seen, props_a) == anonymous(control, props_b)
    # The owner, who can read the row, does get it counted.
    owner = await calculate(world.owner, with_secret, calculations={props_a["Amount"]["id"]: "sum"})
    assert value(owner, props_a["Amount"]) == 912
    viewer = await calculate(
        world.viewer, with_secret, calculations={props_a["Amount"]["id"]: "sum"}
    )
    assert value(viewer, props_a["Amount"]) == 12
    # A filter aimed at the hidden row finds nothing and calculates over nothing.
    aimed = {"property": props_a["Amount"]["id"], "operator": "greater_than", "value": 100}
    nothing = await calculate(
        world.viewer, with_secret, filter=aimed, calculations={props_a["Amount"]["id"]: "sum"}
    )
    assert (nothing["total"], value(nothing, props_a["Amount"])) == (0, 0)
    empty = await calculate(
        world.viewer, with_secret, filter=aimed, calculations={props_a["Amount"]["id"]: "max"}
    )
    assert value(empty, props_a["Amount"]) is None


@pytest.fixture
async def linked(world: World) -> dict:
    """Tasks related to projects: one readable, one raised above the editor."""
    projects = await create_database(world.owner, world.general, "Projects", level_rank=10)
    budget = await add_property(world.owner, projects, "Budget", "number")
    alpha = await create_row(world.owner, projects, "Alpha", values={budget["id"]: 10})
    falcon = await create_row(world.owner, projects, "Falcon", values={budget["id"]: 1000})
    await raise_level(world, falcon, 30)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=10)
    relation = await add_property(
        world.owner, tasks, "Project", "relation", database_id=projects["id"]
    )
    total = await add_property(
        world.owner,
        tasks,
        "Spent",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=budget["id"],
        function="sum",
    )
    names = await add_property(
        world.owner, tasks, "Names", "formula", expression='format(prop("Project"))'
    )
    await create_row(
        world.owner, tasks, "Plan", values={relation["id"]: [alpha["id"], falcon["id"]]}
    )
    await create_row(world.owner, tasks, "Only secret", values={relation["id"]: [falcon["id"]]})
    empty = await create_row(world.owner, tasks, "Nothing")
    return {
        "tasks": tasks,
        "relation": relation,
        "total": total,
        "names": names,
        "empty": empty,
        "falcon": falcon,
    }


async def test_relations_rollups_and_formulas_calculate_over_readable_rows_only(
    world: World, linked: dict
) -> None:
    relation, total, names = linked["relation"], linked["total"], linked["names"]
    body = {
        "calculations": {
            relation["id"]: "count_values",
            total["id"]: "sum",
            names["id"]: "count_unique",
        }
    }
    editor = await calculate(world.editor, linked["tasks"], **body)
    owner = await calculate(world.owner, linked["tasks"], **body)

    assert [item["value"] for item in editor["results"]] == [1, 10, 1]
    assert [item["value"] for item in owner["results"]] == [2, 2010, 2]
    assert "Falcon" not in str(editor)
    # Counting unique linked rows sees the readable ones only.
    unique = await calculate(
        world.editor, linked["tasks"], calculations={relation["id"]: "count_unique"}
    )
    assert unique["results"][0]["value"] == 1
    # A task linked only to hidden rows reads like one linked to nothing.
    only = {"property": "title", "operator": "equals", "value": "Only secret"}
    nothing = {"property": "title", "operator": "equals", "value": "Nothing"}
    one = await calculate(world.editor, linked["tasks"], filter=only, **body)
    two = await calculate(world.editor, linked["tasks"], filter=nothing, **body)
    assert one == two


# --- Too large to compute ---------------------------------------------------


async def test_a_calculation_over_budget_is_too_large_never_partial(
    world: World, linked: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    relation, total = linked["relation"], linked["total"]
    price = await add_property(world.owner, linked["tasks"], "Cost", "number")
    monkeypatch.setattr(compute, "EVALUATION_BUDGET", 3)

    result = await calculate(
        world.owner,
        linked["tasks"],
        calculations={total["id"]: "sum", price["id"]: "count_empty", relation["id"]: "count"},
    )

    items = by_property(result)
    assert items[total["id"]]["value"] is None
    assert items[total["id"]]["code"] == "too_large"
    assert items[total["id"]]["error"]
    # What takes no budget is still answered, and the rows are still counted.
    assert items[price["id"]]["value"] == 3
    assert items[price["id"]]["code"] is None
    assert items[relation["id"]]["value"] == 3
    assert result["total"] == 3


async def test_a_view_with_too_many_rows_is_too_large(
    world: World, shop: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calculations_module, "CALCULATION_ROW_LIMIT", 3)

    result = await calculate(world.editor, shop["database"], **ask(shop, Price="sum"))

    assert result["total"] == 4
    [item] = result["results"]
    assert (item["value"], item["code"]) == (None, "too_large")
    # Few enough rows are calculated as usual.
    narrowed = await calculate(world.editor, shop["database"], search="a", **ask(shop, Price="sum"))
    assert narrowed["results"][0]["value"] == 25.5


async def test_a_formula_that_gives_text_cannot_be_summed(world: World, shop: dict) -> None:
    label = await add_property(
        world.editor, shop["database"], "Label", "formula", expression='"x" + format(prop("Price"))'
    )

    result = await calculate(world.editor, shop["database"], calculations={label["id"]: "sum"})

    [item] = result["results"]
    assert (item["value"], item["code"]) == (None, "not_applicable")
    unique = await calculate(
        world.editor, shop["database"], calculations={label["id"]: "count_unique"}
    )
    assert unique["results"][0]["value"] == 4


def test_every_type_has_the_generic_functions() -> None:
    for kind in PropertyType:
        functions = calculations_module.functions_for(kind)
        assert set(calculations_module.GENERIC) <= set(functions)


# --- Groups -----------------------------------------------------------------


def group_values(result: dict, prop: dict, names: dict[str | None, str]) -> dict:
    return {
        names.get(group["key"], group["key"]): (
            group["count"],
            [item["value"] for item in group["results"] if item["property"] == prop["id"]],
        )
        for group in result["groups"]
    }


async def test_groups_have_counts_and_their_own_calculations(world: World, shop: dict) -> None:
    database, props = shop["database"], shop["props"]
    price = props["Price"]
    body = ask(shop, Price="sum")
    kinds = {option["id"]: option["name"] for option in props["Kind"]["config"]["options"]}
    tags = {option["id"]: option["name"] for option in props["Tags"]["config"]["options"]}

    by_kind = await calculate(world.editor, database, group_by=props["Kind"]["id"], **body)
    assert value(by_kind, price) == 35.5
    assert group_values(by_kind, price, kinds) == {
        None: (1, [0]),
        "Book": (1, [10]),
        "Film": (2, [25.5]),
    }
    # A row in several groups counts in each of them.
    by_tags = await calculate(world.editor, database, group_by=props["Tags"]["id"], **body)
    assert group_values(by_tags, price, tags) == {
        None: (1, [20]),
        "new": (2, [5.5]),
        "classic": (2, [15.5]),
    }
    by_person = await calculate(world.editor, database, group_by=props["Owner"]["id"], **body)
    people = {None: None, str(world.admin.id): "admin", str(world.editor.id): "editor"}
    assert group_values(by_person, price, people) == {
        None: (2, [20]),
        "admin": (2, [15.5]),
        "editor": (1, [5.5]),
    }
    # The groups are those of a query, and an ungrouped view has none.
    queried = await world.editor.client.post(
        f"/databases/{database['id']}/query", json={"group_by": props["Kind"]["id"]}
    )
    assert [(g["key"], g["count"], g["hidden"]) for g in by_kind["groups"]] == [
        (g["key"], g["count"], g["hidden"]) for g in queried.json()["groups"]
    ]
    assert (await calculate(world.editor, database, **body))["groups"] is None


async def test_a_grouped_view_calculates_its_groups_and_honours_its_options(
    world: World, shop: dict
) -> None:
    database, props = shop["database"], shop["props"]
    film = option_id(props["Kind"], "Film")
    view = (
        await world.editor.client.post(
            f"/databases/{database['id']}/views",
            json={
                "name": "Board",
                "layout": "board",
                "config": {
                    "group_by": props["Kind"]["id"],
                    "group_order": [film],
                    "hidden_groups": [option_id(props["Kind"], "Book")],
                    "hide_empty_groups": True,
                    "calculations": {props["Price"]["id"]: "max", "title": "count"},
                },
            },
        )
    ).json()

    result = await calculate(world.editor, database, view_id=view["id"])

    assert [(g["key"], g["count"], g["hidden"]) for g in result["groups"]] == [
        (film, 2, False),
        (None, 1, False),
        (option_id(props["Kind"], "Book"), 1, True),
    ]
    assert result["groups"][0]["key"] == film
    assert [item["value"] for item in result["groups"][0]["results"]] == [2, 20]
    # Empty groups are left out, and the filter narrows every group.
    films_only = {"property": props["Kind"]["id"], "operator": "equals", "value": "Film"}
    narrowed = await calculate(world.editor, database, view_id=view["id"], filter=films_only)
    assert [g["key"] for g in narrowed["groups"]] == [film]
    # A property that cannot group is refused.
    refused = await world.editor.client.post(
        f"/databases/{database['id']}/calculations", json={"group_by": props["Double"]["id"]}
    )
    assert refused.status_code == 422


async def test_a_hidden_row_changes_no_group(world: World) -> None:
    with_secret, props_a = await build(world, "With", with_secret=True)
    without, props_b = await build(world, "Without", with_secret=False)

    def anonymous(result: dict, props: dict, group: str) -> list:
        names = {option["id"]: option["name"] for option in props[group]["config"]["options"]}
        return [
            (
                names.get(entry["key"]),
                entry["count"],
                entry["hidden"],
                [(item["function"], item["value"], item["code"]) for item in entry["results"]],
            )
            for entry in result["groups"]
        ]

    for group in ("Stage", "Tags"):
        picked = {
            props_a["Amount"]["id"]: "sum",
            props_a["Due"]["id"]: "latest",
            props_a["Done"]["id"]: "count_values",
            "title": "count_unique",
        }
        mirrored = {
            props_b["Amount"]["id"]: "sum",
            props_b["Due"]["id"]: "latest",
            props_b["Done"]["id"]: "count_values",
            "title": "count_unique",
        }
        seen = await calculate(
            world.viewer, with_secret, group_by=props_a[group]["id"], calculations=picked
        )
        control = await calculate(
            world.viewer, without, group_by=props_b[group]["id"], calculations=mirrored
        )
        assert anonymous(seen, props_a, group) == anonymous(control, props_b, group)
        assert seen["total"] == control["total"] == 3
    # The owner, who can read the row, sees it in its groups.
    owner = await calculate(
        world.owner,
        with_secret,
        group_by=props_a["Stage"]["id"],
        calculations={props_a["Amount"]["id"]: "sum"},
    )
    won = option_id(props_a["Stage"], "Won")
    assert {g["key"]: g["results"][0]["value"] for g in owner["groups"]}[won] == 907


async def test_groups_of_a_view_with_too_many_rows_are_too_large(
    world: World, shop: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calculations_module, "CALCULATION_ROW_LIMIT", 3)

    result = await calculate(
        world.editor,
        shop["database"],
        group_by=shop["props"]["Kind"]["id"],
        **ask(shop, Price="sum"),
    )

    assert [(g["count"]) for g in result["groups"]] == [1, 1, 2]
    for entry in (result, *result["groups"]):
        [item] = entry["results"]
        assert (item["value"], item["code"]) == (None, "too_large")


async def test_each_row_is_grouped_once(
    world: World, shop: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Grouping reads the groups of a row once, not once per group."""
    calls = []
    original = calculations_module._group_keys

    def counted(prop, row, dates_by, zone):
        calls.append(row.id)
        return original(prop, row, dates_by, zone)

    monkeypatch.setattr(calculations_module, "_group_keys", counted)
    props = shop["props"]

    result = await calculate(
        world.editor, shop["database"], group_by=props["Tags"]["id"], **ask(shop, Price="sum")
    )

    assert len(result["groups"]) == 3
    assert len(calls) == len(set(calls)) == 4


def _many_rows(rows: int, options: int, selected: int) -> tuple[Property, list[RowData]]:
    prop = Property(
        id="tags",
        name="Tags",
        type=PropertyType.MULTI_SELECT,
        config={"options": [{"id": f"o{n}", "name": f"o{n}"} for n in range(options)]},
    )
    now = datetime.now(UTC)
    loaded = [
        RowData(
            id=uuid.uuid4(),
            database_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            title=f"Row {n}",
            icon=None,
            level_rank=0,
            values={"tags": [f"o{(n + k) % options}" for k in range(selected)]},
            version=1,
            position=None,
            number=n,
            created_at=now,
            created_by_id=None,
            updated_at=now,
            updated_by_id=None,
            trashed_at=None,
        )
        for n in range(rows)
    ]
    return prop, loaded


async def test_grouping_a_large_view_is_charged_and_lets_others_run() -> None:
    """20,000 rows with 100 of 200 options each: once took tens of seconds of blocked loop."""
    prop, loaded = _many_rows(20_000, 200, 100)
    groups = [{"key": None}, *({"key": option["id"]} for option in prop.config["options"])]
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0)

    running = asyncio.create_task(ticker())
    try:
        computer = compute.Computer(None, None)  # type: ignore[arg-type]
        positions = await calculations_module._memberships(
            computer, prop, groups, loaded, "month", UTC
        )
    finally:
        running.cancel()

    assert positions is None  # too large: never a partial answer
    assert ticks > 10  # other tasks ran while it worked

    # A smaller view is grouped exactly.
    prop, loaded = _many_rows(1_000, 200, 100)
    computer = compute.Computer(None, None)  # type: ignore[arg-type]
    positions = await calculations_module._memberships(computer, prop, groups, loaded, "month", UTC)
    assert positions is not None
    assert positions[0] == []
    assert sum(map(len, positions)) == 1_000 * 100
    assert positions[1][:3] == [0, 101, 102]
