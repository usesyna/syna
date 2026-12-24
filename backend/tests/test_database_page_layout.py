"""Feed views and the layout of the pages of the rows."""

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from syna.templates.saved import _row_layout
from syna.workspaces.models import RowPageLayout

from .conftest import BACKEND_DIR, Api, World
from .mcp_support import connect, ok
from .test_database_groups_by_value import add, database_with


async def test_a_database_lays_out_the_pages_of_its_rows(world: World) -> None:
    client = world.owner.client
    url, props = await database_with(world, ("City", "text"))
    assert (await client.get(url)).json()["page_layout"] == "stacked"
    changed = await client.patch(url, json={"page_layout": "tabs"})
    assert changed.is_success, changed.text
    assert (await client.get(url)).json()["page_layout"] == "tabs"
    assert (await client.patch(url, json={"page_layout": "sideways"})).status_code == 422

    city = props["City"]
    shown = await client.patch(f"{url}/properties/{city}", json={"on_page": "highlight"})
    assert shown.is_success, shown.text
    found = (await client.get(url)).json()["properties"]
    assert next(p for p in found if p["id"] == city)["on_page"] == "highlight"


async def test_a_feed_is_a_view_like_the_others(world: World) -> None:
    url, _ = await database_with(world, ("City", "text"))
    made = await world.owner.client.post(f"{url}/views", json={"name": "News", "layout": "feed"})
    assert made.is_success, made.text
    assert made.json()["layout"] == "feed"


async def test_the_nearest_choice_lays_out_the_page_of_a_row(world: World) -> None:
    client = world.owner.client
    url, _ = await database_with(world, ("City", "text"))
    row = {"id": await add(world, url, "Turin", {})}
    page = f"/pages/{row['id']}"

    async def shown() -> tuple[str, str]:
        found = (await client.get(page)).json()
        return found["page_layout"], found["display_defaults"]["page_layout"]["source"]

    async def choose(path: str, body: dict) -> None:
        response = await client.patch(path, json=body)
        assert response.is_success, response.text

    assert await shown() == ("stacked", "instance")
    await choose("/instance/settings", {"page_layout": "tabs"})
    assert (await client.get("/instance")).json()["page_layout"] == "tabs"
    assert await shown() == ("tabs", "instance")
    await choose(f"/workspaces/{world.acme}", {"page_display": {"page_layout": "panel"}})
    assert await shown() == ("panel", "workspace")
    await choose(f"/projects/{world.general}", {"page_display": {"page_layout": "stacked"}})
    assert await shown() == ("stacked", "project")
    database = (await client.get(url)).json()
    assert (database["page_layout"], database["page_layout_set"]) == ("stacked", False)
    assert database["page_layout_default"] == {"value": "stacked", "source": "project"}
    await choose(url, {"page_layout": "tabs"})
    assert await shown() == ("tabs", "database")
    await choose(page, {"page_layout": "panel"})
    assert await shown() == ("panel", "database")
    listed = await client.get(f"/workspaces/{world.acme}/page-display-overrides")
    assert row["id"] in [item["id"] for item in listed.json()["pages"]]
    # Without choices of their own they follow again.
    await choose(page, {"page_layout": None})
    await choose(url, {"page_layout": None})
    await choose(f"/projects/{world.general}", {"page_display": {"page_layout": None}})
    await choose(f"/workspaces/{world.acme}", {"page_display": {"page_layout": None}})
    assert await shown() == ("tabs", "instance")


async def test_only_rows_place_their_properties(world: World) -> None:
    client = world.owner.client
    made = await client.post(f"/projects/{world.general}/pages", json={"title": "Notes"})
    path = f"/pages/{made.json()['id']}"
    assert made.json()["page_layout"] is None
    refused = await client.patch(path, json={"page_layout": "panel"})
    assert (refused.status_code, refused.json()["code"]) == (422, "page.layout_of_rows")
    viewer = await world.viewer.client.patch(path, json={"page_layout": None})
    assert viewer.status_code in (403, 404)


async def test_agents_choose_the_layout_of_a_row_and_of_its_database(
    api: Api, world: World
) -> None:
    url, _ = await database_with(world, ("City", "text"))
    client = world.owner.client
    row = {"id": await add(world, url, "Turin", {})}
    _, token = await api.token(world.owner)
    database_id = url.rsplit("/", 1)[1]
    async with connect(token["token"]) as agent:
        await ok(agent, "update_database", database_id=database_id, page_layout="tabs")
        await ok(agent, "update_row", row_id=row["id"], page_layout="panel")
        assert (await client.get(f"/pages/{row['id']}")).json()["page_layout"] == "panel"
        await ok(agent, "update_row", row_id=row["id"], page_layout="default")
        assert (await client.get(f"/pages/{row['id']}")).json()["page_layout"] == "tabs"
        found = await ok(agent, "get_database", database_id=database_id)
        assert found.data["database"]["page_layout_from"] == "database"


def test_a_template_saved_before_the_choice_existed_follows_the_project() -> None:
    assert _row_layout({"page_layout": "stacked"}) is None
    assert _row_layout({"page_layout": "tabs"}) is RowPageLayout.TABS
    assert _row_layout({"row_layout": "stacked"}) is RowPageLayout.STACKED
    assert _row_layout({"row_layout": None}) is None


async def test_the_migration_keeps_the_layouts_chosen_on_purpose(
    world: World, db: AsyncSession
) -> None:
    client = world.owner.client
    never, _ = await database_with(world)
    back, _ = await database_with(world)
    tabs, _ = await database_with(world)
    for url, layouts in ((back, ("tabs", "stacked")), (tabs, ("tabs",))):
        for layout in layouts:
            assert (await client.patch(url, json={"page_layout": layout})).is_success
    config = Config(BACKEND_DIR / "alembic.ini")
    revision = ScriptDirectory.from_config(config).get_revision("fa1c7d5b28e6").module

    def run(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            revision.upgrade()

    await (await db.connection()).run_sync(run)
    await db.commit()
    kept = {url: (await client.get(url)).json() for url in (never, back, tabs)}
    assert [(kept[url]["page_layout"], kept[url]["page_layout_set"]) for url in kept] == [
        ("stacked", False),
        ("stacked", True),
        ("tabs", True),
    ]
