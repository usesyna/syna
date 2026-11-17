"""Databases and rows through the MCP server: read through the database services, never broken."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import access as database_access
from syna.databases import calculations, compute, rows
from syna.mcp import content
from syna.mcp.server import rate_limit

from .ask_support import FakeChat, install_models
from .conftest import Api, World
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok
from .search_support import run_jobs
from .test_database_memory import sync_marked


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def token(api: Api, actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


@pytest.fixture
async def suppliers(db: AsyncSession, world: World) -> dict:
    """A database at level 0 whose row relates to a row raised out of the viewer's reach."""
    vault = await create_database(world.owner, world.secret, "Vault", level_rank=0)
    gold = await create_row(world.owner, vault, "Gold bars")
    database = await create_database(
        world.owner, world.general, "Suppliers", description="Who sells us parsley", level_rank=0
    )
    notes = await add_property(world.owner, database, "Notes", "text")
    crates = await add_property(world.owner, database, "Crates", "number")
    asset = await add_property(world.owner, database, "Asset", "relation", database_id=vault["id"])
    found = await database_access.get_database(db, world.owner.principal, uuid.UUID(database["id"]))
    row_id = await rows.create_row(
        db,
        world.owner.principal,
        found,
        title="Acme Farms",
        values={
            notes["id"]: "organic watercress\nand basil",
            crates["id"]: 12,
            asset["id"]: [gold["id"]],
        },
        body="Delivers on Tuesdays.",
    )
    await db.commit()
    return {"database": database, "row_id": str(row_id), "gold": gold}


async def test_a_row_reads_as_its_values_above_its_body(
    api: Api, world: World, suppliers: dict
) -> None:
    async with connect(await token(api, world.owner)) as client:
        owner_view = await ok(client, "get_page", id=suppliers["row_id"])
    async with connect(await token(api, world.editor, read_only=True)) as client:
        editor_view = await ok(client, "get_page", id=suppliers["row_id"])

    assert owner_view.data["page"]["kind"] == "row"
    assert owner_view.data["page"]["can_edit"] is False
    assert owner_view.data["database_id"] == suppliers["database"]["id"]
    assert owner_view.data["markdown"] == (
        "- **Notes:** organic watercress and basil\n"
        "- **Crates:** 12\n"
        "- **Asset:** Gold bars\n\n"
        "Delivers on Tuesdays."
    )
    assert "- **Crates:** 12" in owner_view.text
    # The related row lives in a private project the editor cannot open: nothing of it shows.
    assert {p["name"] for p in editor_view.data["properties"]} == {"Notes", "Crates"}
    assert "Gold bars" not in editor_view.dump()


async def test_a_cell_too_large_to_compute_reads_as_that_error_not_as_text(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Four rows of 100 characters related to each other, rolled up three times.
    monkeypatch.setattr(compute, "MAX_OUTPUT", 5_000)
    mesh = await create_database(world.editor, world.general, "Mesh")
    links = await add_property(world.editor, mesh, "Links", "relation", database_id=mesh["id"])
    notes = await add_property(world.editor, mesh, "Notes", "text")
    ids = [
        (await create_row(world.editor, mesh, f"N{n}", values={notes["id"]: str(n) * 100}))["id"]
        for n in range(4)
    ]
    linked = await world.editor.client.post(
        f"/databases/{mesh['id']}/rows/bulk-update",
        json={"row_ids": ids, "values": {links["id"]: ids}},
    )
    assert linked.status_code == 200, linked.text
    target = notes["id"]
    for depth in range(1, 4):
        level = await add_property(
            world.editor,
            mesh,
            f"Level {depth}",
            "rollup",
            relation_property_id=links["id"],
            target_property_id=target,
            function="show_original",
        )
        target = level["id"]

    async with connect(await token(api, world.editor)) as client:
        row = await ok(client, "get_page", id=ids[0])

    properties = {prop["name"]: prop for prop in row.data["properties"]}
    assert properties["Level 3"] == {
        "name": "Level 3",
        "error": "Too large to compute",
        "code": "too_large",
    }
    assert "- **Level 3:** Too large to compute" in row.data["markdown"]
    assert "value" in properties["Level 1"]
    # The row's own note, once in the first level and four times in the second: the
    # sixteen of the third level never reach the agent.
    assert row.data["markdown"].count("0" * 100) == 6


async def test_a_database_reads_as_its_description_and_properties(
    api: Api, world: World, suppliers: dict
) -> None:
    database_id = suppliers["database"]["id"]
    async with connect(await token(api, world.editor)) as client:
        found = await ok(client, "get_page", id=database_id)
        listed = await ok(client, "list_pages", project_id=world.general)
        in_database = await ok(client, "list_pages", parent_id=database_id)

    assert found.data["description"] == "Who sells us parsley"
    names = [prop["name"] for prop in found.data["properties"]]
    assert {"Notes", "Crates", "Asset"} <= set(names)
    assert "Acme Farms" not in found.dump()
    assert "Who sells us parsley" in found.text
    assert f"list_pages with parent_id={database_id}" in found.text
    # Rows are not pages of the project: only the database lists them.
    assert [page["kind"] for page in listed.data["pages"]] == ["database"]
    assert "(has rows)" in listed.text
    assert [(page["title"], page["kind"]) for page in in_database.data["pages"]] == [
        ("Acme Farms", "row")
    ]
    assert in_database.text.startswith(f"{content.UNTRUSTED_PREFACE}\n\nRows of the database:")


async def test_agent_writes_keep_the_database_rules(
    api: Api, world: World, suppliers: dict
) -> None:
    database_id = suppliers["database"]["id"]
    async with connect(await token(api, world.editor)) as client:
        inside = await call(
            client, "create_page", project_id=world.general, title="Stray", parent_id=database_id
        )
        row = await call(client, "update_page", id=suppliers["row_id"], markdown="x", mode="append")
        database = await call(client, "update_page", id=database_id, markdown="x", base_version=0)
        listed = await ok(client, "list_pages", parent_id=database_id)

    assert inside.error["code"] == "request.conflict"
    assert inside.error["message"] == "Only rows go inside a database"
    assert row.error["code"] == "page.not_text"
    assert "row of a database" in row.error["message"]
    assert database.error["code"] == "page.not_text"
    assert [page["title"] for page in listed.data["pages"]] == ["Acme Farms"]


async def test_answers_cite_rows_with_their_title_and_link(
    api: Api, db: AsyncSession, world: World, suppliers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake: FakeChat = install_models(monkeypatch)
    await sync_marked(db)
    await run_jobs()

    rest = await world.owner.client.post(
        "/ask", json={"question": "watercress", "workspace_id": world.acme}
    )
    async with connect(await token(api, world.owner)) as client:
        agent = await ok(client, "ask", question="watercress", workspace_id=world.acme)

    assert rest.json()["outcome"] == "answered"
    [source] = rest.json()["sources"]
    assert (source["title"], source["kind"], source["page_id"]) == (
        "Acme Farms",
        "page",
        suppliers["row_id"],
    )
    [cited] = agent.data["sources"]
    assert (cited["title"], cited["page_id"]) == ("Acme Farms", suppliers["row_id"])
    assert cited["link"] == content.page_link(uuid.UUID(suppliers["row_id"]))
    assert fake.calls()


# --- The database tools -----------------------------------------------------

LONG_NOTE = "watercress " * 150


@pytest.fixture
async def tasks(world: World) -> dict:
    """Tasks (Public, General): two rows the editor reads, one above the editor's clearance,
    and a database in the private project the editor is no member of."""
    database = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    status = await add_property(
        world.editor, database, "Status", "select", options=[{"name": "Todo"}, {"name": "Done"}]
    )
    points = await add_property(world.editor, database, "Points", "number")
    owner = await add_property(world.editor, database, "Owner", "person")
    notes = await add_property(world.editor, database, "Notes", "text")
    spec = await create_row(
        world.editor,
        database,
        "Write spec",
        values={"Status": "Todo", "Points": 3, "Owner": [str(world.editor.id)], "Notes": LONG_NOTE},
    )
    ship = await create_row(world.editor, database, "Ship", values={"Status": "Done", "Points": 5})
    secret = await create_row(
        world.owner,
        database,
        "Acquisition plan",
        values={"Status": "Done", "Points": 100},
        level_rank=20,
    )
    hidden = await create_database(world.owner, world.secret, "Board minutes", level_rank=0)
    return {
        "database": database,
        "status": status,
        "points": points,
        "owner": owner,
        "notes": notes,
        "spec": spec,
        "ship": ship,
        "secret": secret,
        "hidden": hidden,
    }


def same_refusal(refused, missing) -> None:
    assert refused.error == missing.error, (refused.text, missing.text)
    assert refused.text == missing.text


async def test_list_databases_lists_what_the_token_opens(
    api: Api, world: World, tasks: dict
) -> None:
    internal = await create_database(world.editor, world.general, "Roadmap", level_rank=10)
    async with connect(await token(api, world.editor)) as client:
        everywhere = await ok(client, "list_databases")
        in_general = await ok(client, "list_databases", project_id=world.general)
        missing = await call(client, "list_databases", project_id=str(uuid.uuid4()))
        hidden = await call(client, "list_databases", project_id=world.secret)
    async with connect(await token(api, world.editor, max_level_rank=0)) as client:
        capped = await ok(client, "list_databases", workspace_id=world.acme)
    async with connect(await token(api, world.owner, project_ids=[world.general])) as client:
        restricted = await ok(client, "list_databases")

    titles = {entry["title"] for entry in everywhere.data["databases"]}
    assert titles == {"Tasks", "Roadmap"}
    assert {entry["title"] for entry in in_general.data["databases"]} == titles
    tasks_entry = next(e for e in everywhere.data["databases"] if e["title"] == "Tasks")
    assert tasks_entry["level"] == {"rank": 0, "name": "Public"}
    assert tasks_entry["untrusted"] is True
    assert everywhere.data["untrusted_content"] is True
    assert everywhere.text.startswith(content.UNTRUSTED_PREFACE)
    assert "Board minutes" not in everywhere.dump()
    same_refusal(hidden, missing)
    assert [entry["id"] for entry in capped.data["databases"]] == [tasks["database"]["id"]]
    assert internal["id"] not in capped.dump()
    # The owner reaches the private project, but not with a token limited to General.
    assert {entry["title"] for entry in restricted.data["databases"]} == {"Tasks", "Roadmap"}


async def test_get_database_reads_its_properties_and_views(
    api: Api, world: World, tasks: dict
) -> None:
    async with connect(await token(api, world.viewer, read_only=True)) as client:
        found = await ok(client, "get_database", database_id=tasks["database"]["id"])
        missing = await call(client, "get_database", database_id=str(uuid.uuid4()))
        hidden = await call(client, "get_database", database_id=tasks["hidden"]["id"])
        row = await call(client, "get_database", database_id=tasks["spec"]["id"])

    properties = {prop["name"]: prop for prop in found.data["properties"]}
    assert set(properties) == {"Name", "Status", "Points", "Owner", "Notes"}
    assert properties["Status"]["id"] == tasks["status"]["id"]
    assert [o["name"] for o in properties["Status"]["config"]["options"]] == ["Todo", "Done"]
    assert [view["layout"] for view in found.data["views"]] == ["table"]
    assert found.data["database"]["can_edit"] is False
    assert found.data["database"]["untrusted"] is True
    assert f"- Status (select: Todo, Done) id={tasks['status']['id']}" in found.text
    assert "Write spec" not in found.dump()
    assert missing.error["code"] == "database.not_found"
    same_refusal(hidden, missing)
    same_refusal(row, missing)


async def test_query_database_takes_names_and_returns_values_by_id(
    api: Api, world: World, tasks: dict
) -> None:
    database_id = tasks["database"]["id"]
    async with connect(await token(api, world.editor, read_only=True)) as client:
        done = await ok(
            client,
            "query_database",
            database_id=database_id,
            filter={"property": "status", "operator": "equals", "value": "done"},
        )
        by_points = await ok(
            client,
            "query_database",
            database_id=database_id,
            sorts=[{"property": "Points", "direction": "descending"}],
            limit=1,
        )
        following = await ok(
            client,
            "query_database",
            database_id=database_id,
            sorts=[{"property": "Points", "direction": "descending"}],
            limit=1,
            cursor=by_points.data["next_cursor"],
        )
        grouped = await ok(client, "query_database", database_id=database_id, group_by="Status")
        todo_key = next(g["key"] for g in grouped.data["groups"] if g["name"] == "Todo")
        one_group = await ok(
            client,
            "query_database",
            database_id=database_id,
            group_by="Status",
            group={"key": todo_key},
        )
        searched = await ok(client, "query_database", database_id=database_id, search="spec")
        unknown = await call(
            client,
            "query_database",
            database_id=database_id,
            filter={"property": "Colour", "operator": "equals", "value": "red"},
        )
        too_many = await call(client, "query_database", database_id=database_id, limit=101)
    async with connect(await token(api, world.owner)) as client:
        everything = await ok(client, "query_database", database_id=database_id)

    assert [row["title"] for row in done.data["rows"]] == ["Ship"]
    assert done.data["total"] == 1
    assert [row["title"] for row in by_points.data["rows"]] == ["Ship"]
    assert by_points.data["total"] == 2
    assert [row["title"] for row in following.data["rows"]] == ["Write spec"]
    assert following.data["next_cursor"] is None
    assert {(g["name"], g["count"]) for g in grouped.data["groups"]} == {
        (None, 0),
        ("Todo", 1),
        ("Done", 1),
    }
    assert [row["title"] for row in one_group.data["rows"]] == ["Write spec"]
    assert [row["title"] for row in searched.data["rows"]] == ["Write spec"]
    assert unknown.error["code"] == "database.invalid"
    assert too_many.error["code"] == "request.invalid"
    assert everything.data["total"] == 3

    spec = following.data["rows"][0]
    values = spec["values"]
    assert values[tasks["status"]["id"]] == {"name": "Status", "type": "select", "value": "Todo"}
    assert values[tasks["points"]["id"]]["value"] == 3
    assert values[tasks["owner"]["id"]]["value"] == [{"id": str(world.editor.id), "name": "Editor"}]
    # A long value is shortened in a list of rows: get_row reads it whole.
    assert spec["shortened"] is True
    assert len(values[tasks["notes"]["id"]]["value"]) == 1001
    assert spec["untrusted"] is True
    assert "Acquisition plan" not in by_points.dump() + grouped.dump() + done.dump()
    assert "Status: Todo; Points: 3" in following.text


async def test_get_row_reads_every_value_and_the_version(
    api: Api, world: World, tasks: dict
) -> None:
    async with connect(await token(api, world.editor, max_level_rank=0)) as client:
        found = await ok(client, "get_row", row_id=tasks["spec"]["id"])
        missing = await call(client, "get_row", row_id=str(uuid.uuid4()))
        hidden = await call(client, "get_row", row_id=tasks["secret"]["id"])
        database = await call(client, "get_row", row_id=tasks["database"]["id"])

    row = found.data["row"]
    assert row["title"] == "Write spec"
    assert row["version"] == 0
    assert row["database_id"] == tasks["database"]["id"]
    assert row["values"][tasks["notes"]["id"]]["value"] == LONG_NOTE
    assert "shortened" not in row
    assert f"Status (select) id={tasks['status']['id']}: Todo" in found.text
    assert missing.error["code"] == "database_row.not_found"
    same_refusal(hidden, missing)
    same_refusal(database, missing)


async def test_calculate_database_counts_only_readable_rows(
    api: Api, world: World, tasks: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_id = tasks["database"]["id"]
    async with connect(await token(api, world.editor, read_only=True)) as client:
        summed = await ok(
            client,
            "calculate_database",
            database_id=database_id,
            calculations={"points": "sum", "Status": "count_values"},
            group_by="Status",
        )
        monkeypatch.setattr(calculations, "CALCULATION_ROW_LIMIT", 1)
        too_large = await ok(
            client, "calculate_database", database_id=database_id, calculations={"Points": "sum"}
        )

    assert summed.data["total"] == 2
    results = {entry["name"]: entry for entry in summed.data["results"]}
    assert results["Points"]["value"] == 8
    assert results["Status"]["value"] == 2
    done = next(group for group in summed.data["groups"] if group["name"] == "Done")
    assert done["count"] == 1
    assert next(r for r in done["results"] if r["name"] == "Points")["value"] == 5
    assert "Points sum: 8" in summed.text
    [large] = too_large.data["results"]
    assert (large["value"], large["code"]) == (None, "too_large")
