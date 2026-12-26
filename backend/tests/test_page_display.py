"""Page display inheritance and the visibility of its override lists."""

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from httpx import AsyncClient
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncSession

from .conftest import BACKEND_DIR, World
from .database_support import create_database, create_row
from .test_pages import create
from .test_private_pages import change as change_privacy

DEFAULTS = {"full_width": True, "show_subpages": True, "show_backlinks": True}
INHERIT = dict.fromkeys(DEFAULTS)
OPPOSITE = {field: not value for field, value in DEFAULTS.items()}
# Of the pages of rows: see test_database_page_layout.
NO_LAYOUT = {"page_layout": None}


async def change(client: AsyncClient, path: str, body: dict) -> dict:
    response = await client.patch(path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def effective(page: dict) -> dict:
    return {field: page[field] for field in DEFAULTS}


def assert_defaults(page: dict, values: dict, sources: dict) -> None:
    assert (
        page["display_defaults"]
        == {field: {"value": value, "source": sources[field]} for field, value in values.items()}
        | NO_LAYOUT
    )


async def test_display_resolves_each_field_and_can_return_to_default(world: World) -> None:
    workspace = f"/workspaces/{world.acme}"
    project = f"/projects/{world.general}"
    admin, editor = world.admin.client, world.editor.client
    page = await create(world.editor, world.general)
    path = f"/pages/{page['id']}"

    assert effective(page) == DEFAULTS
    assert page["display_overrides"] == {**INHERIT, **NO_LAYOUT}
    assert_defaults(page, DEFAULTS, dict.fromkeys(DEFAULTS, "workspace"))
    assert (await change(admin, workspace, {"page_display": OPPOSITE}))["page_display"] == {
        **OPPOSITE,
        **NO_LAYOUT,
    }

    inherited = (await editor.get(path)).json()
    assert effective(inherited) == OPPOSITE
    assert inherited["display_overrides"] == {**INHERIT, **NO_LAYOUT}
    assert_defaults(inherited, OPPOSITE, dict.fromkeys(DEFAULTS, "workspace"))

    project_display = {"full_width": True, "show_subpages": True, "show_backlinks": None}
    assert (await change(admin, project, {"page_display": project_display}))["page_display"] == {
        **project_display,
        **NO_LAYOUT,
    }
    mixed = {"full_width": True, "show_subpages": True, "show_backlinks": False}
    sources = {"full_width": "project", "show_subpages": "project", "show_backlinks": "workspace"}
    assert_defaults((await editor.get(path)).json(), mixed, sources)

    # An explicit choice equal to today's default still holds when that default changes.
    override = await change(editor, path, mixed)
    assert override["display_overrides"] == {**mixed, **NO_LAYOUT}
    await change(admin, project, {"page_display": {"full_width": None, "show_subpages": None}})
    assert effective((await editor.get(path)).json()) == mixed

    reset = await change(editor, path, INHERIT)
    assert effective(reset) == OPPOSITE
    assert reset["display_overrides"] == {**INHERIT, **NO_LAYOUT}
    assert_defaults(reset, OPPOSITE, dict.fromkeys(DEFAULTS, "workspace"))


async def test_workspace_and_project_defaults_are_readable_to_editors(world: World) -> None:
    workspace = f"/workspaces/{world.acme}"
    project = f"/projects/{world.general}"
    editor = world.editor.client
    patch = {"page_display": {"full_width": False}}
    assert (await editor.get(workspace)).json()["page_display"] == {**DEFAULTS, **NO_LAYOUT}
    assert (await editor.get(project)).json()["page_display"] == {**INHERIT, **NO_LAYOUT}
    assert (await editor.patch(workspace, json=patch)).status_code == 403
    assert (await editor.patch(project, json=patch)).status_code == 403
    assert (
        await world.admin.client.patch(workspace, json={"page_display": INHERIT})
    ).status_code == 422


async def test_override_list_counts_only_readable_live_pages(world: World) -> None:
    owner, editor = world.owner.client, world.editor.client
    visible = await create(world.owner, world.general, "A visible page")
    restricted = await create(world.owner, world.general, "Restricted", level_rank=20)
    trashed = await create(world.owner, world.general, "Trashed")
    private = await create(world.owner, world.secret, "In a private project")
    other = await create(world.owner, world.other_general, "In a different workspace")
    await create(world.owner, world.general, "Inherits")
    for page in (visible, restricted, trashed, private, other):
        await change(owner, f"/pages/{page['id']}", {"show_subpages": False})
    assert (await owner.delete(f"/pages/{trashed['id']}")).status_code == 204

    path = f"/workspaces/{world.acme}/page-display-overrides"
    result = (await editor.get(path)).json()
    assert result["total"] == 1
    assert [(item["id"], item["title"]) for item in result["pages"]] == [
        (visible["id"], visible["title"])
    ]
    assert (await editor.get(path, params={"offset": 1})).json() == {"total": 1, "pages": []}
    assert (await editor.get(path, params={"project_id": world.secret})).json() == {
        "total": 0,
        "pages": [],
    }
    owner_result = (await owner.get(path, params={"project_id": world.general})).json()
    assert owner_result["total"] == 2
    assert {item["id"] for item in owner_result["pages"]} == {visible["id"], restricted["id"]}
    assert (await world.outsider.client.get(path)).status_code == 404


async def test_database_and_rows_use_the_same_display_defaults(world: World) -> None:
    editor = world.editor.client
    project = f"/projects/{world.general}"
    await change(world.admin.client, project, {"page_display": OPPOSITE})
    database = await create_database(world.editor, world.general)
    assert database["full_width"] is False
    row = await create_row(world.editor, database, "Inherits")
    row_path = f"/pages/{row['id']}"
    assert effective((await editor.get(row_path)).json()) == OPPOSITE

    await change(editor, row_path, {"show_backlinks": True})
    duplicate = await editor.post(f"/database-rows/{row['id']}/duplicate")
    assert duplicate.status_code == 201, duplicate.text
    copy = (await editor.get(f"/pages/{duplicate.json()['id']}")).json()
    assert copy["display_overrides"] == {**INHERIT, **NO_LAYOUT, "show_backlinks": True}
    await change(world.admin.client, project, {"page_display": {"full_width": None}})
    assert (await editor.get(f"/databases/{database['id']}")).json()["full_width"] is True
    assert (await editor.get(row_path)).json()["full_width"] is True


async def test_migration_preserves_page_display_on_upgrade_and_downgrade(
    world: World, db: AsyncSession
) -> None:
    historical_defaults = {"full_width": False, "show_subpages": True, "show_backlinks": True}
    overrides = {field: not value for field, value in historical_defaults.items()}
    await change(
        world.admin.client,
        f"/workspaces/{world.acme}",
        {"page_display": historical_defaults},
    )
    normal = await create(world.owner, world.general, "Normal")
    different = await create(world.owner, world.general, "Different")
    await change(world.owner.client, f"/pages/{different['id']}", overrides)
    config = Config(BACKEND_DIR / "alembic.ini")
    revision = ScriptDirectory.from_config(config).get_revision("d97619aac783").module

    def run(connection: Connection) -> None:
        def values(page: dict) -> tuple:
            return tuple(
                connection.execute(
                    text(
                        "SELECT full_width, show_subpages, show_backlinks FROM pages WHERE id = :id"
                    ),
                    {"id": page["id"]},
                ).one()
            )

        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            assert values(normal) == tuple(historical_defaults.values())
            assert values(different) == tuple(overrides.values())

            revision.upgrade()
            assert values(normal) == (None, None, None)
            assert values(different) == tuple(overrides.values())

            connection.execute(
                text("UPDATE workspaces SET default_full_width = true WHERE id = :id"),
                {"id": world.acme},
            )
            connection.execute(
                text("UPDATE projects SET default_show_subpages = false WHERE id = :id"),
                {"id": world.general},
            )
            revision.downgrade()
            assert values(normal) == (True, False, True)
            assert values(different) == tuple(overrides.values())

    connection = await db.connection()
    await connection.run_sync(run)
    await db.rollback()


async def test_the_list_of_pages_with_a_look_of_their_own_follows_their_readers(
    world: World,
) -> None:
    page = await create(world.owner, world.general, "Quiet draft", level_rank=0)
    await change(world.owner.client, f"/pages/{page['id']}", {"full_width": True})
    path = f"/workspaces/{world.acme}/page-display-overrides"
    assert (await world.editor.client.get(path)).json()["total"] == 1
    await change_privacy(world.owner, page, "author")
    hidden = await world.admin.client.get(path)
    assert (hidden.status_code, hidden.json()) == (200, {"total": 0, "pages": []})
    assert (await world.owner.client.get(path)).json()["pages"][0]["title"] == "Quiet draft"
