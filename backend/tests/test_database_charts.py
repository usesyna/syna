"""Chart aggregates, drill-down rows and publication all use the reader's scope."""

import asyncio
import json
import re
import uuid
from datetime import datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy import text as sa_text

from syna.config import get_settings
from syna.databases import charts, query
from syna.db import engine
from syna.pages import document
from syna.sharing import content

from .conftest import Actor, Api, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    option_id,
    run_query,
    update_row,
)
from .mcp_support import connect, ok
from .test_database_view_block import view_block
from .test_sharing import allow, attachment_url, image, level, page, preview, publish, store, upload


async def chart_view(actor: Actor, database: dict, *, name: str = "Chart", **config) -> dict:
    response = await actor.client.post(
        f"/databases/{database['id']}/views",
        json={"name": name, "layout": "chart", "config": config},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_chart_buckets_use_finite_aggregates() -> None:
    assert charts._aggregate("median", [1e308, 1e308]) == 1e308
    assert charts._aggregate("sum", [1e308, 1e308]) is None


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


@pytest.mark.parametrize(
    ("dimension", "chart_type", "bucket_key"),
    [
        ("axis", "bar", "axis"),
        ("split", "stacked", "series"),
    ],
)
async def test_multi_select_chart_counts_and_drills_into_each_option(
    world: World, dimension: str, chart_type: str, bucket_key: str
) -> None:
    owner = world.owner
    tasks = await create_database(owner, world.general)
    tags = await add_property(
        owner,
        tasks,
        "Tags",
        "multi_select",
        options=[{"name": "Design", "color": "blue"}, {"name": "Review", "color": "green"}],
    )
    design, review = option_id(tags, "Design"), option_id(tags, "Review")
    shared = await create_row(owner, tasks, values={tags["id"]: [design, review, design]})
    single = await create_row(owner, tasks, values={tags["id"]: [review]})
    empty = await create_row(owner, tasks, values={tags["id"]: []})
    view = await chart_view(owner, tasks, chart={"type": chart_type, dimension: tags["id"]})

    result = await run_query(owner, tasks, view_id=view["id"])
    assert [
        (b[bucket_key], b[f"{bucket_key}_label"], b["color"], b["value"])
        for b in result["chart"]["buckets"]
    ] == [(design, "Design", "blue", 1), (review, "Review", "green", 2), (None, None, None, 1)]
    # The shared row sits in two series of the same stack, so its segments overlap.
    assert result["chart"]["split_overlaps"] is (dimension == "split")
    assert result["chart"]["axis_overlaps"] is (dimension == "axis")

    for key, members in ((design, [shared]), (review, [shared, single]), (None, [empty])):
        drill = await run_query(owner, tasks, view_id=view["id"], chart_bucket={bucket_key: key})
        assert {row["id"] for row in drill["rows"]} == {row["id"] for row in members}


async def test_chart_refuses_a_split_by_the_axis_property(world: World) -> None:
    tasks = await create_database(world.owner, world.general)
    tags = await add_property(world.owner, tasks, "Tags", "multi_select", options=[])
    response = await world.owner.client.post(
        f"/databases/{tasks['id']}/views",
        json={
            "name": "Chart",
            "layout": "chart",
            "config": {"chart": {"type": "stacked", "axis": tags["id"], "split": tags["id"]}},
        },
    )
    assert response.status_code == 422, response.text
    assert "different property" in response.text


async def test_a_chart_saved_split_by_its_axis_reads_as_unsplit(world: World) -> None:
    tasks = await create_database(world.owner, world.general)
    tags = await add_property(
        world.owner, tasks, "Tags", "multi_select", options=[{"name": "Web", "color": "blue"}]
    )
    web = option_id(tags, "Web")
    await create_row(world.owner, tasks, values={tags["id"]: [web]})
    view = await chart_view(world.owner, tasks, chart={"type": "stacked", "axis": tags["id"]})
    # As a view saved before the refusal: written straight into its configuration.
    async with engine.begin() as connection:
        await connection.execute(
            sa_text(
                "UPDATE database_views SET config = jsonb_set(config, '{chart,split}', "
                "to_jsonb(CAST(:split AS text))) WHERE id = :id"
            ),
            {"split": tags["id"], "id": view["id"]},
        )
    chart = (await run_query(world.owner, tasks, view_id=view["id"]))["chart"]
    assert chart["split_name"] is None, chart
    assert chart["config"]["split"] is None
    assert chart["error"] is None, chart
    assert [(b["axis"], b["series"], b["value"]) for b in chart["buckets"]] == [(web, None, 1)]


async def test_chart_drill_down_uses_row_order_even_over_the_formula_sort_limit(
    world: World, monkeypatch
) -> None:
    monkeypatch.setattr(query, "COMPUTED_ROW_LIMIT", 3)
    actor = world.editor
    database = await create_database(actor, world.general)
    points = await add_property(actor, database, "Points", "number")
    formula = await add_property(
        actor, database, "Double", "formula", expression='prop("Points") * 2'
    )
    view_id = database["views"][0]["id"]
    view_url = f"/database-views/{view_id}"
    sorts = [{"property": formula["id"], "direction": "descending"}]
    edited = await actor.client.patch(view_url, json={"config": {"sorts": sorts}})
    assert edited.status_code == 200, edited.text

    for index in range(4):
        await create_row(actor, database, f"Row {index}", values={points["id"]: index})
    reordered = await actor.client.patch(
        view_url, json={"layout": "chart", "config": {"chart": {"type": "bar"}}}
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["config"]["sorts"] == sorts
    result = await run_query(actor, database, view_id=view_id, chart_only=True)
    [bar] = result["chart"]["buckets"]
    assert bar["value"] == 4
    bucket = {"axis": bar["axis"], "series": bar["series"]}
    first = await run_query(actor, database, view_id=view_id, chart_bucket=bucket, limit=2)
    second = await run_query(
        actor,
        database,
        view_id=view_id,
        chart_bucket=bucket,
        sorts=sorts,
        limit=2,
        cursor=first["next_cursor"],
    )
    assert first["total"] == second["total"] == 4
    assert [row["title"] for row in first["rows"] + second["rows"]] == [
        "Row 0",
        "Row 1",
        "Row 2",
        "Row 3",
    ]
    assert second["next_cursor"] is None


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
    await create_row(world.owner, tasks, "Third")
    view = await chart_view(world.owner, tasks, chart={"type": "area"})
    monkeypatch.setattr(charts, "ROW_LIMIT", 1)
    statements = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        result = await run_query(world.viewer, tasks, view_id=view["id"], chart_only=True)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
    assert result["chart"]["error"] == "too_large"
    assert result["chart"]["buckets"] == []
    assert result["total"] == 2
    assert not any(re.search(r"\bcount\s*\(", statement, re.I) for statement in statements)


@pytest.mark.parametrize("kind", ["line", "area"])
async def test_running_totals_follow_date_order_and_drill_into_all_contributing_periods(
    world: World, kind: str
) -> None:
    tasks = await create_database(world.owner, world.general, level_rank=0)
    when = await add_property(world.owner, tasks, "When", "date")
    amount = await add_property(world.owner, tasks, "Amount", "number")
    expected = set()
    for day, points, rank in (
        ("2026-11-10", -3, 0),
        ("2026-10-10", 5, 0),
        ("2026-10-10", 90, 20),
        (None, 25, 0),
    ):
        values = {amount["id"]: points}
        if day:
            values[when["id"]] = day
        row = await create_row(world.owner, tasks, level_rank=rank, values=values)
        if day and rank == 0:
            expected.add(row["id"])
    settings = {
        "type": kind,
        "axis": when["id"],
        "value": amount["id"],
        "aggregation": "sum",
        "running_total": True,
    }
    view = await chart_view(world.owner, tasks, chart=settings)
    assert view["config"]["chart"]["running_total"] is True
    result = await run_query(world.viewer, tasks, view_id=view["id"], chart_only=True)
    assert [(bucket["axis"], bucket["value"]) for bucket in result["chart"]["buckets"]] == [
        ("2026-10-01", 5),
        ("2026-11-01", 2),
    ]
    drill = await run_query(
        world.viewer, tasks, view_id=view["id"], chart_bucket={"axis": "2026-11-01"}
    )
    assert {row["id"] for row in drill["rows"]} == expected

    refused = await world.owner.client.patch(
        f"/database-views/{view['id']}", json={"config": {"chart": {**settings, "axis": None}}}
    )
    assert refused.status_code == 422, refused.text


async def test_number_comparison_and_aggregations_use_only_readable_filtered_rows(
    world: World, monkeypatch
) -> None:
    class January(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 16, tzinfo=tz)

    monkeypatch.setattr(query, "datetime", January)
    tasks = await create_database(world.owner, world.general, level_rank=0)
    when = await add_property(world.owner, tasks, "When", "date")
    amount = await add_property(world.owner, tasks, "Amount", "number", format="euro")
    for title, day, points, rank in (
        ("Included", "2026-01-01", 2, 0),
        ("Included", "2025-12-31", 2, 0),
        ("Included", "2026-01-16", 9, 0),
        ("Included", "2025-11-30", 11, 0),
        ("Included", "2025-12-12", 200, 20),
        ("Excluded", "2026-01-08", 100, 0),
    ):
        await create_row(
            world.owner,
            tasks,
            title,
            level_rank=rank,
            values={when["id"]: day, amount["id"]: points},
        )
    await create_row(world.owner, tasks, "Included", values={amount["id"]: 2})
    settings = {
        "type": "number",
        "value": amount["id"],
        "aggregation": "sum",
        "comparison_date": when["id"],
    }
    view = await chart_view(
        world.owner,
        tasks,
        chart=settings,
        filter={"property": "title", "operator": "starts_with", "value": "Included"},
    )
    assert view["config"]["chart"]["comparison_date"] == when["id"]
    result = await run_query(world.viewer, tasks, view_id=view["id"], chart_only=True)
    assert result["chart"]["buckets"][0]["value"] == 26
    assert result["chart"]["comparison_delta"] == 9

    # These aggregations have the same view filter and measure, and each has its own result.
    for aggregation, amount_expected, delta_expected, number_format in [
        ("median", 2, 3.5, "euro"),
        ("count_unique", 3, 1, None),
    ]:
        updated = await world.owner.client.patch(
            f"/database-views/{view['id']}",
            json={"config": {"chart": {**settings, "aggregation": aggregation}}},
        )
        assert updated.status_code == 200, updated.text
        result = await run_query(world.viewer, tasks, view_id=view["id"], chart_only=True)
        assert result["chart"]["buckets"][0]["value"] == amount_expected
        assert result["chart"]["comparison_delta"] == delta_expected
        assert result["chart"]["number_format"] == number_format

    refused = await world.owner.client.patch(
        f"/database-views/{view['id']}",
        json={"config": {"chart": {**settings, "comparison_date": amount["id"]}}},
    )
    assert refused.status_code == 422, refused.text


async def test_number_chart_counts_distinct_readable_text_formula_results(world: World) -> None:
    tasks = await create_database(world.owner, world.general, level_rank=0)
    stage = await add_property(world.owner, tasks, "Stage", "text")
    label = await add_property(
        world.owner, tasks, "Stage label", "formula", expression='prop("Stage")'
    )
    for title, value, rank in (
        ("First", "Open", 0),
        ("Second", "Closed", 0),
        ("Third", "Open", 0),
        ("Fourth", None, 0),
        ("Hidden", "Pending", 20),
    ):
        values = {stage["id"]: value} if value is not None else {}
        await create_row(world.owner, tasks, title, level_rank=rank, values=values)

    settings = {"type": "number", "value": label["id"], "aggregation": "count_unique"}
    view = await chart_view(world.owner, tasks, chart=settings)
    for actor, expected in ((world.viewer, 2), (world.owner, 3)):
        response = await run_query(actor, tasks, view_id=view["id"], chart_only=True)
        assert response["chart"]["buckets"][0]["value"] == expected

    updated = await world.owner.client.patch(
        f"/database-views/{view['id']}",
        json={"config": {"chart": {**settings, "aggregation": "sum"}}},
    )
    assert updated.status_code == 200, updated.text
    response = await run_query(world.viewer, tasks, view_id=view["id"], chart_only=True)
    assert response["chart"]["buckets"][0]["value"] is None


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


def embedded_buckets(response) -> list[dict]:
    assert response.status_code == 200, response.text
    [chart] = [
        node
        for node in document.nodes(response.json()["content"])
        if node["type"] == content.PUBLIC_CHART
    ]
    return chart["attrs"]["chart"]["buckets"]


async def test_public_chart_bucket_uses_the_signed_in_drill_down_order(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    host = await page(owner, world.general, "Dashboard", level_rank=0)
    tasks = await create_database(owner, world.general, level_rank=0, parent_id=host["id"])
    rows = sorted(
        [await create_row(owner, tasks, title, level_rank=0) for title in ("First", "Second")],
        key=lambda row: row["id"],
        reverse=True,
    )
    first, second = rows
    move = await owner.client.post(
        f"/database-rows/{first['id']}/move", json={"before_id": second["id"]}
    )
    assert move.status_code == 200, move.text
    view = await chart_view(owner, tasks)
    await store(host["id"], view_block(tasks["id"], view["id"]))
    published = await publish(owner, host["id"], include_subpages=True)
    [bucket] = embedded_buckets(await anonymous.get(f"/public/shares/{published['link']['token']}"))
    drill = await run_query(
        owner,
        tasks,
        view_id=view["id"],
        chart_bucket={"axis": bucket["axis"], "series": bucket["series"]},
    )
    assert bucket["row_ids"] == [row["id"] for row in drill["rows"]] == [first["id"], second["id"]]


async def test_public_chart_uses_the_snapshot_that_validated_the_link(
    world: World, anonymous: AsyncClient, monkeypatch
) -> None:
    await allow(world)
    host = await page(world.owner, world.general, "Dashboard", level_rank=0)
    tasks = await create_database(world.owner, world.general, level_rank=0, parent_id=host["id"])
    amount = await add_property(world.owner, tasks, "Amount", "number")
    row = await create_row(world.owner, tasks, values={amount["id"]: 7})
    view = await chart_view(world.owner, tasks, chart={"aggregation": "sum", "value": amount["id"]})
    await store(host["id"], view_block(tasks["id"], view["id"]))
    link = await publish(world.owner, host["id"], include_subpages=True)
    url = f"/public/shares/{link['link']['token']}"

    checked = asyncio.Event()
    resume = asyncio.Event()
    publication = content.publication

    async def pause_after_publication(*args, **kwargs):
        served = await publication(*args, **kwargs)
        if asyncio.current_task() is request:
            assert served is not None
            assert served.page_ids == {uuid.UUID(item["id"]) for item in (host, tasks, row)}
            checked.set()
            await resume.wait()
        return served

    monkeypatch.setattr(content, "publication", pause_after_publication)
    request = asyncio.create_task(anonymous.get(url))
    try:
        await asyncio.wait_for(checked.wait(), 5)
        # Raising the root also raises its rows. Their new values are outside this link.
        await level(world.owner, host["id"], 20)
        await update_row(world.owner, row, {amount["id"]: 700})
    finally:
        resume.set()
        served = await request
    [bucket] = embedded_buckets(served)
    assert bucket["value"] == 7
    assert bucket["row_ids"] == [row["id"]]
    assert (await anonymous.get(url)).status_code == 404


async def test_public_chart_file_filter_uses_the_publication_attachment_scope(
    world: World, anonymous: AsyncClient, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    await allow(world)
    host = await page(world.owner, world.general, "Dashboard", level_rank=0)
    tasks = await create_database(world.owner, world.general, level_rank=0, parent_id=host["id"])
    files = await add_property(world.owner, tasks, "Files", "files")
    confirmed = await upload(world.owner, world.general, name="confirmed.png")
    new_file = await upload(world.owner, world.general, name="pending.png")
    row = await create_row(world.owner, tasks, values={files["id"]: [confirmed]})
    pending = await create_row(world.owner, tasks, values={files["id"]: [new_file]})
    await store(row["id"], image(attachment_url(confirmed)))
    view = await chart_view(
        world.owner, tasks, chart={}, filter={"property": files["id"], "operator": "is_not_empty"}
    )
    move = await world.owner.client.post(
        f"/database-views/{view['id']}/move", json={"before_id": tasks["views"][0]["id"]}
    )
    assert move.status_code == 200, move.text
    await store(host["id"], view_block(tasks["id"], view["id"]))
    shown = await preview(world.owner, host["id"], include_subpages=True)
    assert shown["attachment_ids"] == [confirmed]
    link = await publish(world.owner, host["id"], include_subpages=True)
    url = f"/public/shares/{link['link']['token']}"
    await store(pending["id"], image(attachment_url(new_file)))

    [bucket] = embedded_buckets(await anonymous.get(url))
    assert (bucket["value"], bucket["row_ids"]) == (1, [row["id"]])
    direct = await anonymous.get(f"{url}/pages/{tasks['id']}")
    assert direct.status_code == 200, direct.text
    assert direct.json()["chart"]["chart"]["buckets"] == [bucket]

    await store(row["id"])
    [bucket] = embedded_buckets(await anonymous.get(url))
    assert (bucket["value"], bucket["row_ids"]) == (0, [])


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
