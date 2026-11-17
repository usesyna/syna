"""Databases and rows through the MCP server: read through the database services, never broken."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import access as database_access
from syna.databases import compute, rows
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
