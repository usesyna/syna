"""Chart aggregates, drill-down rows and publication all use the reader's scope."""

import json

import pytest
from httpx import AsyncClient

from syna.databases import charts
from syna.pages import document

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, option_id, run_query
from .mcp_support import connect, ok
from .test_database_view_block import view_block
from .test_sharing import allow, page, preview, publish, store


async def chart_view(actor: Actor, database: dict, *, name: str = "Chart", **config) -> dict:
    response = await actor.client.post(
        f"/databases/{database['id']}/views",
        json={"name": name, "layout": "chart", "config": config},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_chart_aggregates_every_readable_filtered_row_and_drills_through(
    world: World,
) -> None:
    tasks = await create_database(world.owner, world.general, level_rank=0)
    status = await add_property(
        world.owner,
        tasks,
        "Stage",
        "status",
        options=[
            {"name": "Active", "color": "blue", "group": "in_progress"},
            {"name": "Hidden category", "color": "red", "group": "to_do"},
        ],
    )
    when = await add_property(world.owner, tasks, "When", "date")
    amount = await add_property(world.owner, tasks, "Points", "number")
    double = await add_property(
        world.owner, tasks, "Double", "formula", expression='prop("Points") * 2'
    )
    for title, stage, day, points, rank in (
        ("Include first", "Active", "2026-11-04", 5, 0),
        ("Include second", "Active", "2026-11-05", -2, 0),
        ("Include third", "Active", "2026-11-11", 7, 0),
        ("Include hidden", "Hidden category", "2026-11-05", 900, 20),
        ("Exclude filtered", "Active", "2026-11-05", 80, 0),
    ):
        await create_row(
            world.owner,
            tasks,
            title,
            level_rank=rank,
            values={status["id"]: stage, when["id"]: day, amount["id"]: points},
        )
    view = await chart_view(
        world.editor,
        tasks,
        chart={
            "type": "stacked",
            "axis": when["id"],
            "date_bucket": "week",
            "split": status["id"],
            "aggregation": "sum",
            "value": double["id"],
        },
        filter={"property": "title", "operator": "starts_with", "value": "Include"},
    )
    assert view["layout"] == "chart"
    result = await run_query(world.viewer, tasks, view_id=view["id"], limit=1)
    assert len(result["rows"]) == 1
    assert result["total"] == 3
    assert [
        (b["axis"], b["series_label"], b["color"], b["value"]) for b in result["chart"]["buckets"]
    ] == [
        ("2026-11-02", "Active", "blue", 6),
        ("2026-11-09", "Active", "blue", 14),
    ]
    assert "Include hidden" not in json.dumps(result)
    assert "Hidden category" not in json.dumps(result)

    bucket = {"axis": "2026-11-02", "series": option_id(status, "Active")}
    first = await run_query(world.viewer, tasks, view_id=view["id"], chart_bucket=bucket, limit=1)
    second = await run_query(
        world.viewer,
        tasks,
        view_id=view["id"],
        chart_bucket=bucket,
        limit=1,
        cursor=first["next_cursor"],
    )
    assert first["total"] == second["total"] == 2
    assert [row["title"] for row in first["rows"] + second["rows"]] == [
        "Include first",
        "Include second",
    ]
    assert second["next_cursor"] is None
    inaccessible = await run_query(
        world.viewer,
        tasks,
        view_id=view["id"],
        chart_bucket={
            **bucket,
            "series": option_id(status, "Hidden category"),
        },
    )
    assert inaccessible["rows"] == []
    assert inaccessible["total"] == 0

    edited = await world.editor.client.patch(
        f"/database-views/{view['id']}",
        json={"config": {"chart": {"type": "number", "aggregation": "max", "value": amount["id"]}}},
    )
    assert edited.status_code == 200, edited.text
    by_search = await run_query(
        world.viewer, tasks, view_id=view["id"], chart_only=True, search="second"
    )
    assert by_search["rows"] == []
    assert by_search["total"] == 1
    assert by_search["chart"]["buckets"][0]["value"] == -2
    refused = await world.viewer.client.patch(
        f"/database-views/{view['id']}", json={"config": {"chart": {"type": "donut"}}}
    )
    assert refused.status_code == 403


async def test_relation_and_rollup_exclude_hidden_targets(world: World) -> None:
    costs = await create_database(world.owner, world.general, "Costs", level_rank=0)
    price = await add_property(world.owner, costs, "Price", "number")
    visible = await create_row(world.owner, costs, "Open cost", values={price["id"]: 10})
    hidden = await create_row(
        world.owner,
        costs,
        "Secret cost",
        level_rank=20,
        values={price["id"]: 1000},
    )
    bills = await create_database(world.owner, world.general, "Bills", level_rank=0)
    links = await add_property(world.owner, bills, "Costs", "relation", database_id=costs["id"])
    rollup = await add_property(
        world.owner,
        bills,
        "Cost",
        "rollup",
        relation_property_id=links["id"],
        target_property_id=price["id"],
        function="sum",
    )
    people = await add_property(world.owner, bills, "Assigned", "person")
    await create_row(
        world.owner,
        bills,
        "Invoice A",
        values={
            links["id"]: [visible["id"], hidden["id"]],
            people["id"]: [str(world.viewer.id), str(world.editor.id)],
        },
    )
    await create_row(world.owner, bills, "Invoice B", values={links["id"]: [visible["id"]]})
    view = await chart_view(
        world.owner,
        bills,
        chart={
            "type": "donut",
            "axis": links["id"],
            "value": rollup["id"],
            "aggregation": "average",
        },
    )
    result = await run_query(world.viewer, bills, view_id=view["id"], chart_only=True)
    [bucket] = result["chart"]["buckets"]
    assert (bucket["axis"], bucket["axis_label"], bucket["value"]) == (
        visible["id"],
        "Open cost",
        10,
    )
    assert hidden["id"] not in json.dumps(result)

    view = await chart_view(
        world.owner,
        bills,
        chart={
            "type": "line",
            "axis": people["id"],
            "value": rollup["id"],
            "aggregation": "min",
        },
    )
    result = await run_query(world.viewer, bills, view_id=view["id"], chart_only=True)
    assert {item["axis"]: item["value"] for item in result["chart"]["buckets"]} == {
        str(world.viewer.id): 10,
        str(world.editor.id): 10,
        None: 10,
    }


async def test_an_oversized_chart_returns_no_partial_values(world: World, monkeypatch) -> None:
    tasks = await create_database(world.owner, world.general, level_rank=0)
    await create_row(world.owner, tasks, "First")
    await create_row(world.owner, tasks, "Second")
    view = await chart_view(world.owner, tasks, chart={"type": "area"})
    monkeypatch.setattr(charts, "ROW_LIMIT", 1)
    result = await run_query(world.viewer, tasks, view_id=view["id"], chart_only=True)
    assert result["chart"]["error"] == "too_large"
    assert result["chart"]["buckets"] == []


@pytest.mark.parametrize(("interval", "key"), [("day", "2026-11-05"), ("month", "2026-11-01")])
async def test_date_buckets_and_invalid_measure(world: World, interval: str, key: str) -> None:
    tasks = await create_database(world.owner, world.general, level_rank=0)
    when = await add_property(world.owner, tasks, "When", "date")
    await create_row(world.owner, tasks, values={when["id"]: "2026-11-05"})
    view = await chart_view(world.owner, tasks, chart={"axis": when["id"], "date_bucket": interval})
    result = await run_query(world.viewer, tasks, view_id=view["id"], chart_only=True)
    assert [(item["axis"], item["value"]) for item in result["chart"]["buckets"]] == [(key, 1)]
    bad = await world.owner.client.patch(
        f"/database-views/{view['id']}",
        json={
            "config": {"chart": {"type": "bar", "aggregation": "max", "value": when["id"]}},
        },
    )
    assert bad.status_code == 422, bad.text


async def test_public_chart_only_uses_confirmed_rows_and_omits_unpublished_charts(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    host = await page(world.owner, world.general, "Dashboard", level_rank=0)
    tasks = await create_database(
        world.owner, world.general, "Tasks", level_rank=0, parent_id=host["id"]
    )
    elsewhere = await create_database(world.owner, world.general, "Unpublished")
    unrelated_view = await chart_view(world.owner, elsewhere, name="Unpublished chart")
    points = await add_property(world.owner, tasks, "Points", "number")
    included = await create_row(world.owner, tasks, "Included", values={points["id"]: 7})
    hidden = await create_row(
        world.owner, tasks, "Hidden", level_rank=20, values={points["id"]: 30}
    )
    view = await chart_view(
        world.owner,
        tasks,
        name="Chart of Tasks",
        chart={"aggregation": "sum", "value": points["id"]},
    )
    move = await world.owner.client.post(
        f"/database-views/{view['id']}/move", json={"before_id": tasks["views"][0]["id"]}
    )
    assert move.status_code == 200, move.text
    await store(
        host["id"],
        view_block(tasks["id"], view["id"]),
        view_block(elsewhere["id"], unrelated_view["id"]),
    )
    shown = await preview(world.owner, host["id"], include_subpages=True)
    assert shown["embedded_databases"] == 1
    link = await publish(world.owner, host["id"], include_subpages=True)
    pending = await create_row(world.owner, tasks, "Pending", values={points["id"]: 100})
    url = f"/public/shares/{link['link']['token']}"
    served = await anonymous.get(url)
    assert served.status_code == 200, served.text
    [published] = [
        node
        for node in document.nodes(served.json()["content"])
        if node["type"] == "publicDatabaseChart"
    ]
    [bucket] = published["attrs"]["chart"]["buckets"]
    assert bucket["value"] == 7
    assert bucket["row_ids"] == [included["id"]]
    assert all(
        marker not in served.text for marker in (hidden["id"], pending["id"], "Unpublished chart")
    )
    direct = await anonymous.get(f"{url}/pages/{tasks['id']}")
    assert direct.status_code == 200, direct.text
    assert direct.json()["chart"]["chart"]["buckets"] == [bucket]


async def test_mcp_creates_chart_by_property_name_and_returns_its_aggregates(
    world: World, api: Api
) -> None:
    costs = await create_database(world.owner, world.general, "Costs", level_rank=0)
    amount = await add_property(world.owner, costs, "Amount", "number")
    await create_row(world.owner, costs, "Visible", values={amount["id"]: 9})
    await create_row(world.owner, costs, "Invisible", level_rank=20, values={amount["id"]: 900})
    _, editor = await api.token(world.editor)
    async with connect(editor["token"]) as client:
        view = await ok(
            client,
            "create_view",
            database_id=costs["id"],
            name="Total",
            layout="chart",
            config={"chart": {"type": "number", "aggregation": "sum", "value": "Amount"}},
        )
    _, reader = await api.token(world.viewer, read_only=True)
    async with connect(reader["token"]) as client:
        result = await ok(
            client, "query_database", database_id=costs["id"], view_id=view.data["view"]["id"]
        )
    assert result.data["chart"]["buckets"][0]["value"] == 9
    assert "Invisible" not in result.dump()
