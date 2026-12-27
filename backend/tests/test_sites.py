"""Anonymous public sites only serve confirmed content and sanitized references."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import event, update

from syna.config import get_settings
from syna.db import SessionLocal, engine
from syna.pages.models import Page
from syna.sharing.limits import public_limiter
from syna.sites import databases as site_databases
from syna.sites import render

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, option_id, update_row
from .test_page_covers import set_image
from .test_sharing import (
    allow,
    attachment_url,
    callout,
    cite,
    image,
    link_to,
    page,
    paragraph,
    store,
    t,
    upload,
)
from .test_whiteboards import create as create_board
from .test_whiteboards import label, put_scene, rectangle, upload_image

PUBLIC = "/public/sites/handbook"
SETTINGS = {"title": "Team handbook", "slug": "handbook", "level_rank": 0, "theme": "dark"}


@pytest.fixture(autouse=True)
def reset_rate_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")

    public_limiter.clear()
    yield
    public_limiter.clear()


async def publish(
    world: World, *, actor: Actor | None = None, project: str | None = None, **options
):
    client = (actor or world.editor).client
    url = f"/projects/{project or world.general}/site"
    settings = SETTINGS | options
    shown = await client.post(f"{url}/preview", json=settings)
    assert shown.status_code == 200, shown.text
    response = await client.put(
        url, json={"settings": settings, "preview": shown.json()["preview"], "confirm": True}
    )
    assert response.status_code == 200, response.text
    return shown.json()


async def test_public_site_resolves_page_width_and_keeps_database_display_settings(
    world: World, api: Api
):
    await allow(world)
    editor = world.editor
    home = await page(editor, world.general, "Home", level_rank=0)
    database = await create_database(editor, world.general, parent_id=home["id"])
    status = await add_property(editor, database, "Status", "status")
    date = await add_property(
        editor, database, "Due", "date", date_format="short", time_format="12h"
    )
    await create_row(
        editor,
        database,
        "Published row",
        values={status["id"]: option_id(status, "Done"), date["id"]: {"start": "2026-11-23"}},
    )
    db_url = f"/databases/{database['id']}"
    view = (await editor.client.get(f"{db_url}/views")).json()[0]
    update_view = await editor.client.patch(
        f"/database-views/{view['id']}",
        json={"config": {"visible_properties": ["title", status["id"], date["id"]]}},
    )
    assert update_view.status_code == 200, update_view.text
    other = await editor.client.post(
        f"{db_url}/views",
        json={"name": "Pages", "layout": "list", "config": {"row_open": "full"}},
    )
    assert other.status_code == 201, other.text
    await publish(world, root_id=home["id"])
    anon = api.client()

    async def width():
        response = await anon.get(PUBLIC)
        assert response.status_code == 200, response.text
        return response.json()["item"]["full_width"]

    assert await width() is True
    owner = world.owner.client
    for url, payload, expected in (
        (f"/workspaces/{world.acme}", {"page_display": {"full_width": False}}, False),
        (f"/projects/{world.general}", {"page_display": {"full_width": True}}, True),
        (f"/pages/{home['id']}", {"full_width": False}, False),
    ):
        changed = await owner.patch(url, json=payload)
        assert changed.status_code == 200, changed.text
        assert await width() is expected

    response = await anon.get(f"{PUBLIC}/items/{database['id']}")
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["full_width"] is True
    assert [view["row_open"] for view in item["views"]] == ["center", "full"]
    shown = item["views"][0]
    assert [(col["date_format"], col["time_format"]) for col in shown["columns"]] == [
        (None, None),
        (None, None),
        ("short", "12h"),
    ]
    cells = shown["groups"][0]["rows"][0]["cells"]
    assert (cells[status["id"]][0]["color"], cells[status["id"]][0]["status_group"]) == (
        "green",
        "complete",
    )
    assert cells[date["id"]][0]["text"] == "2026-11-23"


async def test_making_a_project_private_revokes_its_site(world: World, api: Api):
    await allow(world)
    owner = world.owner
    project = await api.create_project(owner, world.acme, "Guide")
    home = await page(owner, project["id"], level_rank=0)
    attachment = await upload(owner, project["id"])
    await store(home["id"], image(attachment_url(attachment)))
    await publish(world, actor=owner, project=project["id"], root_id=home["id"])
    anon = api.client()
    assert (await anon.get(PUBLIC)).status_code == 200

    project_url = f"/projects/{project['id']}"
    narrowed = await owner.client.patch(project_url, json={"visibility": "private"})
    assert narrowed.status_code == 200, narrowed.text
    await store(home["id"], paragraph(t("Written after the project became private")))
    for suffix in (
        "",
        f"/items/{home['id']}",
        "/search?q=Written",
        f"/attachments/{attachment}",
    ):
        assert (await anon.get(f"{PUBLIC}{suffix}")).status_code == 404
    assert (await anon.post(f"{PUBLIC}/visits")).status_code == 404
    preview = await owner.client.post(f"{project_url}/site/preview", json=SETTINGS)
    assert preview.status_code == 403

    widened = await owner.client.patch(
        project_url, json={"visibility": "workspace", "confirm_widening": True}
    )
    assert widened.status_code == 200, widened.text
    assert (await anon.get(PUBLIC)).status_code == 404
    await publish(world, actor=owner, project=project["id"], root_id=home["id"])
    assert (await anon.get(PUBLIC)).status_code == 200


async def test_reenabling_workspace_publishing_requires_new_confirmation(world: World, api: Api):
    await allow(world)
    await page(world.editor, world.general, level_rank=0)
    await publish(world)
    url = f"/projects/{world.general}/site"
    preview = await world.editor.client.post(f"{url}/preview", json=SETTINGS)
    assert preview.status_code == 200, preview.text
    anon = api.client()
    assert (await anon.get(PUBLIC)).status_code == 200

    await allow(world, "off")
    assert (await anon.get(PUBLIC)).status_code == 404
    await allow(world)
    assert (await anon.get(PUBLIC)).status_code == 404
    replay = await world.editor.client.put(
        url, json={"settings": SETTINGS, "preview": preview.json()["preview"], "confirm": True}
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "site.preview_stale"
    state = await world.editor.client.get(url)
    assert state.json()["settings"]["slug"] == "handbook"
    assert state.json()["published_at"] is None
    await publish(world)
    assert (await anon.get(PUBLIC)).status_code == 200


async def test_redacted_whiteboard_frame_withdraws_its_image(world: World, api: Api):
    await allow(world)
    editor = world.editor
    board = await create_board(editor, world.general, level_rank=0)
    outside = await page(editor, world.general, level_rank=10)
    uploaded = await upload_image(editor, board)
    file = uploaded["attachment_id"]
    doc = await page(editor, world.general, level_rank=0)
    await store(doc["id"], image(attachment_url(file)))
    files = {"picture": uploaded["file"]}
    frame = {"id": "frame", "type": "frame", "x": 0, "y": 0, "width": 100, "height": 100}
    drawing = {
        "id": "drawing",
        "type": "image",
        "x": 0,
        "y": 0,
        "fileId": "picture",
        "frameId": "frame",
    }
    response = await put_scene(editor, board, [frame, drawing], files)
    assert response.status_code == 200, response.text
    await publish(world)
    anon = api.client()
    item = f"{PUBLIC}/items/{board['id']}"
    download = f"{PUBLIC}/attachments/{file}"
    assert any(
        element["attachment"] == f"/api/v1{download}"
        for element in (await anon.get(item)).json()["board"]
    )
    assert (await anon.get(download)).status_code == 200

    saved = await put_scene(
        editor, board, [frame | {"link": f"/pages/{outside['id']}"}, drawing], files
    )
    assert saved.status_code == 200, saved.text
    assert all(element["attachment"] is None for element in (await anon.get(item)).json()["board"])
    assert download not in (await anon.get(f"{PUBLIC}/items/{doc['id']}")).text
    assert (await anon.get(download)).status_code == 404


async def test_moved_cover_owner_withdraws_the_image_from_published_references(
    world: World, api: Api
):
    await allow(world)
    editor = world.editor
    root = await page(editor, world.general, level_rank=0)
    owner = await page(editor, world.general, parent_id=root["id"])
    outside = await page(editor, world.general, level_rank=0)
    cover = (await set_image(editor, owner["id"]))["cover"]["attachment_id"]
    await store(root["id"], image(attachment_url(cover)))
    await publish(world, root_id=root["id"])
    anon = api.client()
    download = f"{PUBLIC}/attachments/{cover}"
    assert download in (await anon.get(PUBLIC)).text
    assert (await anon.get(download)).status_code == 200

    moved = await editor.client.post(
        f"/pages/{owner['id']}/move", json={"parent_id": outside["id"]}
    )
    assert moved.status_code == 200, moved.text
    assert (await anon.get(f"{PUBLIC}/items/{owner['id']}")).status_code == 404
    assert download not in (await anon.get(PUBLIC)).text
    assert (await anon.get(download)).status_code == 404


async def test_moving_the_start_page_away_says_the_site_goes_offline(world: World, api: Api):
    await allow(world)
    editor = world.editor
    root = await page(editor, world.general, level_rank=0)
    child = await page(editor, world.general, parent_id=root["id"])
    other = await page(editor, world.general, level_rank=0)
    await publish(world, root_id=root["id"])
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]

    async def preview(page_id: str) -> str | None:
        response = await world.owner.client.post(
            f"/pages/{page_id}/move", json={"project_id": lab, "parent_id": None, "dry_run": True}
        )
        assert response.status_code == 200, response.text
        return response.json()["move_change"]["site_offline"]

    assert await preview(other["id"]) is None
    assert await preview(root["id"]) == "handbook"
    assert await preview(child["id"]) is None
    assert (await api.client().get(PUBLIC)).status_code == 200

    # Another place in its project also needs the publication confirmed again: said first.
    above = await page(editor, world.general, level_rank=0)
    url = f"/pages/{root['id']}/move"
    reparent = {"parent_id": above["id"]}
    shown = await editor.client.post(url, json={**reparent, "dry_run": True})
    assert (shown.json()["site_offline"], shown.json()["move_change"]) == ("handbook", None)
    refused = await editor.client.post(url, json={**reparent, "confirm_site_offline": False})
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["site_offline"] == "handbook"
    assert (await api.client().get(PUBLIC)).status_code == 200
    moved = await editor.client.post(url, json={**reparent, "confirm_site_offline": True})
    assert moved.status_code == 200, moved.text
    # The start page also goes with a page above it.
    # A page moved in the site needs a new confirmation: publish again.
    await publish(world, root_id=root["id"])
    assert (await api.client().get(PUBLIC)).status_code == 200
    assert await preview(above["id"]) == "handbook"

    # A preview seen without the warning does not let the site go offline unannounced.
    url = f"/pages/{above['id']}/move"
    body = {"project_id": lab, "parent_id": None}
    refused = await world.owner.client.post(url, json={**body, "confirm_site_offline": False})
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "page.site_offline_confirmation_required"
    assert refused.json()["params"]["move_change"]["site_offline"] == "handbook"
    assert (await api.client().get(PUBLIC)).status_code == 200
    confirmed = await world.owner.client.post(url, json={**body, "confirm_site_offline": True})
    assert confirmed.status_code == 200, confirmed.text
    assert (await api.client().get(PUBLIC)).status_code == 404


async def test_rollup_does_not_reveal_a_hidden_assignment(world: World, api: Api):
    await allow(world)
    editor = world.editor
    orders = await create_database(editor, world.general, "Orders", level_rank=0)
    suppliers = await create_database(editor, world.general, "Suppliers", level_rank=0)
    supplier = await create_row(editor, suppliers, "Published supplier name")
    relation = await add_property(
        editor, orders, "Assigned supplier", "relation", database_id=suppliers["id"]
    )
    rollup = await add_property(
        editor,
        orders,
        "Supplier name",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id="title",
        function="show_original",
    )
    await create_row(editor, orders, "Order", values={relation["id"]: [supplier["id"]]})
    views = (await editor.client.get(f"/databases/{orders['id']}/views")).json()
    view = f"/database-views/{views[0]['id']}"
    await publish(world)
    anon = api.client()
    order_item = f"{PUBLIC}/items/{orders['id']}"
    assert supplier["title"] in (await anon.get(order_item)).text

    configured = await editor.client.patch(
        view, json={"config": {"visible_properties": ["title", rollup["id"]]}}
    )
    assert configured.status_code == 200, configured.text
    shown = await anon.get(order_item)
    cells = shown.json()["views"][0]["groups"][0]["rows"][0]["cells"]
    assert cells[rollup["id"]][0]["placeholder"]
    assert supplier["title"] not in shown.text
    found = await anon.get(f"{PUBLIC}/search", params={"q": supplier["title"]})
    assert found.status_code == 200, found.text
    assert supplier["id"] in {result["id"] for result in found.json()}
    assert orders["id"] not in {result["id"] for result in found.json()}


async def test_page_cells_link_published_pages_only(world: World, api: Api):
    await allow(world)
    editor = world.editor
    database = await create_database(editor, world.general, "Projects", level_rank=0)
    docs = await add_property(editor, database, "Docs", "page")
    shown = await page(editor, world.general, "Published brief", level_rank=0)
    hidden = await page(editor, world.general, "Internal plan", level_rank=10)
    # At the published level, but in the audience of its author alone.
    private = await page(editor, world.general, "Private notes", level_rank=0, private=True)
    linked = [shown["id"], hidden["id"], private["id"]]
    await create_row(editor, database, "Launch", values={docs["id"]: linked})
    views = (await editor.client.get(f"/databases/{database['id']}/views")).json()
    configured = await editor.client.patch(
        f"/database-views/{views[0]['id']}",
        json={"config": {"visible_properties": ["title", docs["id"]]}},
    )
    assert configured.status_code == 200, configured.text
    await publish(world)

    item = await api.client().get(f"{PUBLIC}/items/{database['id']}")
    assert item.status_code == 200, item.text
    cells = item.json()["views"][0]["groups"][0]["rows"][0]["cells"][docs["id"]]
    assert [(cell["text"], cell["target"]) for cell in cells[:1]] == [
        ("Published brief", shown["id"])
    ]
    assert len(cells) == 2
    assert cells[1]["placeholder"]
    for unpublished in (hidden, private):
        assert unpublished["title"] not in item.text
        assert unpublished["id"] not in item.text


async def test_mention_cells_name_published_pages_and_days_only(world: World, api: Api):
    await allow(world)
    editor = world.editor
    database = await create_database(editor, world.general, "Projects", level_rank=0)
    about = await add_property(editor, database, "About", "mention")
    shown = await page(editor, world.general, "Published brief", level_rank=0)
    hidden = await page(editor, world.general, "Internal plan", level_rank=10)
    named = [f"@{world.owner.id}", shown["id"], "2026-03-09", hidden["id"]]
    await create_row(editor, database, "Launch", values={about["id"]: named})
    views = (await editor.client.get(f"/databases/{database['id']}/views")).json()
    configured = await editor.client.patch(
        f"/database-views/{views[0]['id']}",
        json={"config": {"visible_properties": ["title", about["id"]]}},
    )
    assert configured.status_code == 200, configured.text
    await publish(world)

    item = await api.client().get(f"{PUBLIC}/items/{database['id']}")
    assert item.status_code == 200, item.text
    cells = item.json()["views"][0]["groups"][0]["rows"][0]["cells"][about["id"]]
    assert [(cell["text"], cell["target"], cell["placeholder"]) for cell in cells] == [
        ("Published brief", shown["id"], False),
        ("2026-03-09", None, False),
        (cells[2]["text"], None, True),
    ]
    for secret in (hidden["title"], hidden["id"], str(world.owner.id)):
        assert secret not in item.text


async def test_search_stops_reading_snapshots_at_the_result_limit(
    world: World, api: Api, monkeypatch
):
    await allow(world)
    for index in range(32):
        await page(world.editor, world.general, f"Checklist {index}", level_rank=0)
    await publish(world)

    requested = []
    load = render.page_snapshots

    async def snapshots(session, ids):
        requested.append(ids)
        return await load(session, ids)

    monkeypatch.setattr(render, "page_snapshots", snapshots)
    found = await api.client().get(f"{PUBLIC}/search", params={"q": "checklist"})
    assert found.status_code == 200, found.text
    assert len(found.json()) == 30
    assert len(requested) == 30
    assert all(len(batch) == 1 for batch in requested)


async def test_search_loads_a_shared_image_owner_scene_once(world: World, api: Api, monkeypatch):
    await allow(world)
    editor = world.editor
    docs = [await page(editor, world.general, level_rank=0) for _ in range(6)]
    board = await create_board(editor, world.general, level_rank=0)
    uploaded = await upload_image(editor, board)
    url = attachment_url(uploaded["attachment_id"])
    saved = await put_scene(
        editor,
        board,
        [{"id": "drawing", "type": "image", "x": 0, "y": 0, "fileId": "picture"}],
        {"picture": uploaded["file"]},
    )
    assert saved.status_code == 200, saved.text
    for doc in docs:
        await store(doc["id"], image(url))
    await publish(world)
    requested = []
    load = render.board_snapshots

    async def snapshots(session, ids):
        requested.extend(ids)
        return await load(session, ids)

    monkeypatch.setattr(render, "board_snapshots", snapshots)
    found = await api.client().get(f"{PUBLIC}/search", params={"q": "no matching text"})
    assert found.status_code == 200, found.text
    assert found.json() == []
    assert requested == [uuid.UUID(board["id"])]


async def test_rollups_share_target_queries_across_rows(world: World, api: Api):
    await allow(world)
    editor = world.editor
    orders = await create_database(editor, world.general, "Orders", level_rank=0)
    inputs = await create_database(editor, world.general, "Items", level_rank=0)
    details = await add_property(editor, inputs, "Details", "text")
    targets = [
        (await create_row(editor, inputs, f"Item {i}", values={details["id"]: "x" * 9_999 + tail}))[
            "id"
        ]
        for i, tail in enumerate(("x", "x", "y"))
    ]
    relation = await add_property(editor, orders, "Items", "relation", database_id=inputs["id"])
    rollups = {
        function: await add_property(
            editor,
            orders,
            function,
            "rollup",
            relation_property_id=relation["id"],
            target_property_id=details["id"],
            function=function,
        )
        for function in ("count", "count_values", "count_unique")
    }
    for i in range(5):
        await create_row(editor, orders, f"Order {i}", values={relation["id"]: targets})
    await publish(world)
    queries = []

    def count_projections(_connection, _cursor, statement, *_):
        if "JOIN database_rows" in statement:
            queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", count_projections)
    try:
        response = await api.client().get(f"{PUBLIC}/items/{orders['id']}")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count_projections)
    assert response.status_code == 200, response.text
    # The rows of the view, then one load of the shared targets per rollup.
    assert len(queries) == 3
    for row in response.json()["views"][0]["groups"][0]["rows"]:
        assert row["cells"][rollups["count"]["id"]][0]["text"] == "3"
        assert row["cells"][rollups["count_values"]["id"]][0]["text"] == "3"
        assert row["cells"][rollups["count_unique"]["id"]][0]["text"] == "2"


async def test_rollup_cache_evicts_old_targets_and_keeps_only_short_display_values(
    world: World, api: Api, monkeypatch
):
    await allow(world)
    editor = world.editor
    orders = await create_database(editor, world.general, "Orders", level_rank=0)
    inputs = await create_database(editor, world.general, "Items", level_rank=0)
    details = await add_property(editor, inputs, "Details", "text")
    prefix = "x" * (site_databases.ROLLUP_DISPLAY_LENGTH - 1)
    targets = [
        (await create_row(editor, inputs, values={details["id"]: prefix + f" private tail {i}"}))[
            "id"
        ]
        for i in range(site_databases.ROLLUP_DISPLAY_VALUES + 1)
    ]
    relation = await add_property(editor, orders, "Items", "relation", database_id=inputs["id"])
    shown = await add_property(
        editor,
        orders,
        "Shown",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=details["id"],
        function="show_original",
    )
    await create_row(editor, orders, values={relation["id"]: targets})
    await publish(world)

    monkeypatch.setattr(site_databases, "ROLLUP_CACHE_SIZE", 2)
    target_values = site_databases.Cells._target_values

    async def inspect_cache(self, *args):
        values = await target_values(self, *args)
        assert [str(key[-1]) for key in self.rollup_cache] == targets[-2:]
        assert list(self.rollup_cache.values()) == [[prefix + "…"], [prefix + "…"]]
        return values

    monkeypatch.setattr(site_databases.Cells, "_target_values", inspect_cache)
    response = await api.client().get(f"{PUBLIC}/items/{orders['id']}")
    assert response.status_code == 200, response.text
    cell = response.json()["views"][0]["groups"][0]["rows"][0]["cells"][shown["id"]][0]
    assert cell["text"] == ", ".join([prefix + "…"] * site_databases.ROLLUP_DISPLAY_VALUES + ["…"])


async def test_search_finds_rollup_values_beyond_the_display_limits(world: World, api: Api):
    await allow(world)
    editor = world.editor
    orders = await create_database(editor, world.general, "Orders", level_rank=0)
    inputs = await create_database(editor, world.general, "Items", level_rank=0)
    details = await add_property(editor, inputs, "Details", "text")
    prefix = "x" * 160
    values = [
        f"{prefix} FartherDown",
        "Two",
        "Three",
        "Four",
        "Five",
        f"SixthValue {'x' * 3_900} BeyondSearchLimit",
    ]
    targets = [
        (await create_row(editor, inputs, values={details["id"]: value}))["id"] for value in values
    ]
    relation = await add_property(editor, orders, "Items", "relation", database_id=inputs["id"])
    rollup = await add_property(
        editor,
        orders,
        "Details summary",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=details["id"],
        function="show_original",
    )
    await create_row(editor, orders, values={relation["id"]: targets})
    await publish(world)

    anon = api.client()
    # The items show their details themselves; the orders show them through the rollup.
    for term in ("FartherDown", "SixthValue"):
        found = await anon.get(f"{PUBLIC}/search", params={"q": term})
        assert found.status_code == 200, found.text
        assert {result["id"] for result in found.json()} == {orders["id"], inputs["id"]}, term
    capped = await anon.get(f"{PUBLIC}/search", params={"q": "BeyondSearchLimit"})
    assert capped.status_code == 200, capped.text
    assert [result["id"] for result in capped.json()] == [inputs["id"]]

    response = await anon.get(f"{PUBLIC}/items/{orders['id']}")
    assert response.status_code == 200, response.text
    cell = response.json()["views"][0]["groups"][0]["rows"][0]["cells"][rollup["id"]][0]
    assert cell["text"] == f"{prefix[:-1]}…, Two, Three, Four, Five, …"


async def test_site_does_not_expose_edits_to_unpublished_fields(world: World, api: Api):
    await allow(world)
    editor = world.editor
    database = await create_database(editor, world.general, "Inventory", level_rank=0)
    stock = await add_property(editor, database, "Stock", "number")
    hidden = await add_property(editor, database, "Internal notes", "text")
    row = await create_row(editor, database, values={stock["id"]: 1, hidden["id"]: "Before"})
    views = (await editor.client.get(f"/databases/{database['id']}/views")).json()
    saved = await editor.client.patch(
        f"/database-views/{views[0]['id']}",
        json={"config": {"visible_properties": ["title", stock["id"]]}},
    )
    assert saved.status_code == 200, saved.text
    await publish(world, root_id=database["id"])
    anon = api.client()
    before = await anon.get(PUBLIC)
    assert before.status_code == 200, before.text
    assert "version" not in before.json()
    assert (await anon.get(f"{PUBLIC}/version")).status_code == 404

    await update_row(editor, row, {stock["id"]: 1, hidden["id"]: "After"})
    assert (await anon.get(PUBLIC)).content == before.content
    await update_row(editor, row, {stock["id"]: 2, hidden["id"]: "After"})
    assert (await anon.get(PUBLIC)).content != before.content


async def test_a_site_keeps_the_icon_and_colour_of_a_callout_and_drops_unknown_ones(
    world: World, api: Api
):
    await allow(world)
    home = await page(world.editor, world.general, "Home", level_rank=0)

    await store(
        home["id"],
        callout("warning", t("x"), icon="star", color="blue", onclick="steal()"),
        callout("decision", t("x"), icon="lightbulb", color="pink"),
    )
    await publish(world)
    index = await api.client().get(PUBLIC, params={"item": home["id"]})
    assert index.status_code == 200, index.text
    shown = [n["attrs"] for n in _nodes(index.json()["item"]["content"]) if n["type"] == "callout"]
    assert shown == [
        {"tone": "warning", "icon": "star", "color": "blue"},
        {"tone": "decision"},
    ]


async def test_a_site_keeps_the_name_of_a_published_file(world: World, api: Api):
    await allow(world)
    home = await page(world.editor, world.general, "Home", level_rank=0)
    attachment = await upload(world.editor, world.general)
    url = attachment_url(attachment)
    await store(
        home["id"],
        {
            "type": "blockContainer",
            "attrs": {"id": str(uuid.uuid4())},
            "content": [{"type": "file", "attrs": {"url": url, "name": "brief.txt"}}],
        },
    )
    await publish(world)
    index = await api.client().get(PUBLIC, params={"item": home["id"]})
    assert index.status_code == 200, index.text
    files = [n["attrs"] for n in _nodes(index.json()["item"]["content"]) if n["type"] == "file"]
    assert [(f["url"], f["name"]) for f in files] == [
        (f"/api/v1/public/sites/handbook/attachments/{attachment}", "brief.txt")
    ]


async def test_search_stops_rendering_database_rows_after_a_complete_excerpt(
    world: World,
    api: Api,
    monkeypatch,
):
    await allow(world)
    editor = world.editor
    database = await create_database(editor, world.general, "Inventory", level_rank=0)
    first = await create_row(editor, database, f"A needle {'x' * 100}")
    await create_row(editor, database, "B later")
    views = (await editor.client.get(f"/databases/{database['id']}/views")).json()
    sorted_view = await editor.client.patch(
        f"/database-views/{views[0]['id']}",
        json={"config": {"sorts": [{"property": "title", "direction": "ascending"}]}},
    )
    assert sorted_view.status_code == 200, sorted_view.text
    await publish(world)
    visited = []
    cell = site_databases.Cells.cell

    async def render_cell(self, row, *args):
        visited.append(str(row.id))
        return await cell(self, row, *args)

    monkeypatch.setattr(site_databases.Cells, "cell", render_cell)
    found = await api.client().get(f"{PUBLIC}/search", params={"q": "needle"})
    assert found.status_code == 200, found.text
    assert database["id"] in {result["id"] for result in found.json()}
    assert visited == [first["id"]]


async def test_attachment_download_only_reads_matching_snapshots(
    world: World, api: Api, monkeypatch
):
    await allow(world)
    editor = world.editor
    nearby = await page(editor, world.general, "Unrelated", level_rank=0)
    await store(nearby["id"], paragraph(t("Unrelated snapshot")))
    source = await page(editor, world.general, "Origin", level_rank=0)
    file = await upload(editor, world.general)
    await store(source["id"], image(attachment_url(file.upper())))
    await publish(world)

    inspected = []
    refs = render._attachment_refs

    def attachment_refs(snapshot):
        inspected.append(snapshot)
        return refs(snapshot)

    monkeypatch.setattr(render, "_attachment_refs", attachment_refs)
    download = await api.client().get(f"{PUBLIC}/attachments/{file}")
    assert download.status_code == 200, download.text
    assert len(inspected) == 1
    assert file.upper() in str(inspected[0])


async def test_renaming_a_site_keeps_its_old_address_reserved(world: World, api: Api):
    await allow(world)
    await page(world.editor, world.general, level_rank=0)
    await publish(world)
    await publish(world, slug="new-handbook")
    anon = api.client()
    assert (await anon.get(PUBLIC)).status_code == 404
    assert (await anon.get("/public/sites/new-handbook")).status_code == 200

    enabled = await world.owner.client.patch(
        f"/workspaces/{world.other}/settings", json={"public_links": "editors"}
    )
    assert enabled.status_code == 200, enabled.text
    await page(world.outsider, world.other_general, level_rank=0)
    claim = await world.outsider.client.post(
        f"/projects/{world.other_general}/site/preview", json=SETTINGS
    )
    assert claim.status_code == 409, claim.text
    assert claim.json()["code"] == "site.address_taken"
    await publish(world)
    assert (await anon.get(PUBLIC)).status_code == 200


async def test_publish_project_reads_only_sanitized_confirmed_content(world: World, api: Api):
    await allow(world)
    editor = world.editor
    home = await page(editor, world.general, "Start here", level_rank=0)
    child = await page(editor, world.general, "Published child", parent_id=home["id"])
    excluded = await page(editor, world.general, "ExcludedTitle", level_rank=0)
    confidential = await page(world.owner, world.general, "ConfidentialTitle", level_rank=20)
    database = await create_database(editor, world.general, "Public stock", level_rank=0)
    outside_db = await create_database(editor, world.general, "OutsideInventory", level_rank=0)
    outside_value = await add_property(editor, outside_db, "OutsideCost", "number")
    outside = await create_row(
        editor, outside_db, "OutsideRow", values={outside_value["id"]: 98765}
    )
    relation = await add_property(
        editor, database, "Inventory", "relation", database_id=outside_db["id"]
    )
    rollup = await add_property(
        editor,
        database,
        "Total",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=outside_value["id"],
        function="sum",
    )
    hidden = await add_property(editor, database, "HiddenColumn", "text")
    shown = await add_property(editor, database, "Description", "text")
    row = await create_row(
        editor,
        database,
        "Public row",
        values={
            relation["id"]: [outside["id"]],
            hidden["id"]: "HiddenCell",
            shown["id"]: "PublishedCell",
        },
    )
    await create_row(editor, database, "HighRow", level_rank=10)
    views = (await editor.client.get(f"/databases/{database['id']}/views")).json()
    assert (
        await editor.client.patch(
            f"/database-views/{views[0]['id']}",
            json={
                "config": {
                    "visible_properties": ["title", relation["id"], rollup["id"], shown["id"]]
                }
            },
        )
    ).status_code == 200
    board = await create_board(
        editor, world.general, "Whiteboard", level_rank=0, parent_page_id=home["id"]
    )
    outside_board = await create_board(editor, world.general, "OutsideBoard", level_rank=0)
    saved = await put_scene(
        editor,
        board,
        [
            label("text", "PublishedBoardText"),
            label("private", "HiddenBoardText", link=f"/pages/{excluded['id']}"),
            rectangle("linked", link=f"/pages/{child['id']}"),
            {
                "id": "outside",
                "type": "embeddable",
                "x": 20,
                "y": 30,
                "link": f"/whiteboards/{outside_board['id']}",
                "customData": {"syna": {"kind": "whiteboard", "id": outside_board["id"]}},
            },
        ],
    )
    assert saved.status_code == 200, saved.text
    inside_attachment = await upload(editor, world.general)
    hidden_attachment = await upload(editor, world.general, name="HiddenFile.png")
    await store(
        home["id"],
        paragraph(
            t("PublishedPageText"),
            link_to(child["id"]),
            link_to(excluded["id"]),
            cite(str(uuid.uuid4())),
            t(
                "HiddenLinkText",
                {"type": "link", "attrs": {"href": f"/pages/{confidential['id']}"}},
            ),
        ),
        {
            "type": "blockContainer",
            "content": [
                {
                    "type": "databaseView",
                    "attrs": {"databaseId": outside_db["id"], "title": "OutsideInventory"},
                }
            ],
        },
        {
            "type": "blockContainer",
            "content": [{"type": "whiteboard", "attrs": {"whiteboardId": board["id"]}}],
        },
        image(attachment_url(inside_attachment)),
    )
    await store(
        excluded["id"], image(attachment_url(hidden_attachment)), paragraph(t("ExcludedBody"))
    )

    preview = await publish(
        world, excluded_ids=[excluded["id"], outside_db["id"], outside_board["id"]]
    )
    assert preview["attachments"] == 1
    assert confidential["title"] not in str(preview)
    assert "HighRow" not in str(preview)
    anon = api.client()
    index = await anon.get(PUBLIC, params={"item": home["id"]})
    assert index.status_code == 200, index.text
    assert index.headers["cache-control"] == "no-store"
    assert {"mentionPlaceholder", "citationPlaceholder", "siteEmbed"} <= {
        node["type"] for node in _nodes(index.json()["item"]["content"])
    }
    db_response = await anon.get(f"{PUBLIC}/items/{database['id']}")
    assert db_response.status_code == 200, db_response.text
    cells = db_response.json()["views"][0]["groups"][0]["rows"][0]["cells"]
    assert cells["title"][0]["target"] == row["id"]
    assert cells[relation["id"]][0]["placeholder"]
    assert cells[rollup["id"]][0]["placeholder"]
    assert hidden["id"] not in cells
    board_response = await anon.get(f"{PUBLIC}/items/{board['id']}")
    assert board_response.status_code == 200, board_response.text
    assert sum(item["placeholder"] for item in board_response.json()["board"]) == 2
    assert any(item["target"] == child["id"] for item in board_response.json()["board"])
    for forbidden in (
        "HiddenLinkText",
        "OutsideInventory",
        "OutsideRow",
        "OutsideCost",
        "98765",
        "HighRow",
        "ExcludedBody",
        "ConfidentialTitle",
        "HiddenCell",
        "HiddenColumn",
        "HiddenBoardText",
    ):
        assert forbidden not in index.text + db_response.text + board_response.text
        searched = await anon.get(f"{PUBLIC}/search", params={"q": forbidden})
        assert searched.status_code == 200, searched.text
        assert searched.json() == []
    for term, item in (
        ("PublishedPageText", home),
        ("PublishedBoardText", board),
        ("PublishedCell", database),
    ):
        found = await anon.get(f"{PUBLIC}/search", params={"q": term})
        assert found.json()[0]["id"] == item["id"]
    assert (await anon.get(f"{PUBLIC}/attachments/{inside_attachment}")).status_code == 200
    assert (await anon.get(f"{PUBLIC}/attachments/{hidden_attachment}")).status_code == 404

    state = await editor.client.delete(f"/projects/{world.general}/site")
    assert state.status_code == 200, state.text
    assert state.json()["settings"]["slug"] == "handbook"
    replay = await editor.client.put(
        f"/projects/{world.general}/site",
        json={"settings": state.json()["settings"], "preview": preview["preview"], "confirm": True},
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "site.preview_stale"

    for suffix in (
        "",
        f"/items/{home['id']}",
        "/search?q=Public",
        f"/attachments/{inside_attachment}",
    ):
        assert (await anon.get(f"{PUBLIC}{suffix}")).status_code == 404
    audit = [
        entry
        for entry in await api.audit(world.owner, world.acme)
        if entry["action"].startswith("site.")
    ]
    assert {entry["action"] for entry in audit} == {"site.publish", "site.unpublish"}
    assert all(not entry["metadata"] for entry in audit)


def _nodes(node: dict):
    yield node
    for child in node.get("content", []):
        yield from _nodes(child)


async def test_new_moved_private_and_raised_pages_need_new_confirmation(world: World, api: Api):
    await allow(world)
    editor = world.editor
    home = await page(editor, world.general, "Root", level_rank=0)
    first = await page(editor, world.general, "First", parent_id=home["id"])
    second = await page(editor, world.general, "Second", parent_id=home["id"])
    private = await page(editor, world.general, "Private tree", parent_id=home["id"])
    await publish(world, root_id=home["id"])
    fresh = await page(editor, world.general, "New arrival", parent_id=home["id"])
    for parent in (second["id"], home["id"]):
        moved = await editor.client.post(f"/pages/{first['id']}/move", json={"parent_id": parent})
        assert moved.status_code == 200, moved.text
    made_private = await world.owner.client.put(
        f"/pages/{private['id']}/privacy", json={"mode": "self", "confirm": True}
    )
    assert made_private.status_code == 200, made_private.text
    async with SessionLocal() as session:
        await session.execute(
            update(Page).where(Page.id == uuid.UUID(second["id"])).values(level_rank=10)
        )
        await session.commit()
    anon = api.client()
    assert (await anon.get(PUBLIC)).json()["root_id"] == home["id"]
    for blocked in (first, second, fresh, private):
        assert (await anon.get(f"{PUBLIC}/items/{blocked['id']}")).status_code == 404
        assert (await anon.get(f"{PUBLIC}/search", params={"q": blocked["title"]})).json() == []

    await publish(world, root_id=home["id"])
    assert (await anon.get(f"{PUBLIC}/items/{first['id']}")).status_code == 200
    assert (await anon.get(f"{PUBLIC}/items/{fresh['id']}")).status_code == 200
    assert (await anon.get(f"{PUBLIC}/items/{private['id']}")).status_code == 404


async def test_stale_preview_requires_a_person_to_review_new_scope(world: World, api: Api):
    await allow(world)
    url = f"/projects/{world.general}/site"
    await page(world.editor, world.general, "Original", level_rank=0)
    denied = await world.viewer.client.post(f"{url}/preview", json=SETTINGS)
    assert denied.status_code == 403
    preview = await world.editor.client.post(f"{url}/preview", json=SETTINGS)
    assert preview.status_code == 200, preview.text
    await page(world.editor, world.general, "Unreviewed", level_rank=0)
    stale = await world.editor.client.put(
        url,
        json={
            "settings": SETTINGS,
            "preview": preview.json()["preview"],
            "confirm": True,
        },
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "site.preview_stale"
    assert (await api.client().get(PUBLIC)).status_code == 404


async def test_relations_and_rollups_stay_within_confirmed_rows_and_visible_columns(
    world: World,
    api: Api,
):
    await allow(world)
    editor = world.editor
    totals = await create_database(editor, world.general, "Totals", level_rank=0)
    inputs = await create_database(editor, world.general, "Inputs", level_rank=0)
    amount = await add_property(editor, inputs, "Amount", "number")
    confidential = await add_property(editor, inputs, "Hidden amount", "number")
    relation = await add_property(editor, totals, "Inputs", "relation", database_id=inputs["id"])
    rollup = await add_property(
        editor,
        totals,
        "Subtotal",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=amount["id"],
        function="sum",
    )
    hidden_rollup = await add_property(
        editor,
        totals,
        "Hidden subtotal",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=confidential["id"],
        function="sum",
    )
    filtered_counts = [
        await add_property(
            editor,
            totals,
            name,
            "rollup",
            relation_property_id=relation["id"],
            target_property_id="title",
            function="count",
            filter={"property": column["id"], "operator": "less_than", "value": 0},
        )
        for name, column in (("Negative", amount), ("Hidden condition", confidential))
    ]
    item = await create_row(
        editor,
        inputs,
        "Published input",
        values={amount["id"]: 42, confidential["id"]: 87645},
    )
    await create_row(editor, totals, "Summary", values={relation["id"]: [item["id"]]})
    views = (await editor.client.get(f"/databases/{inputs['id']}/views")).json()
    view_path = f"/database-views/{views[0]['id']}"
    filtered = await editor.client.patch(
        view_path,
        json={
            "config": {
                "visible_properties": ["title", amount["id"]],
                "property_widths": {amount["id"]: 220},
                "property_wrap_limits": {"title": 2},
                "wrap_cells": True,
            }
        },
    )
    assert filtered.status_code == 200, filtered.text
    await publish(world)
    anon = api.client()

    def cells(response):
        assert response.status_code == 200, response.text
        return response.json()["views"][0]["groups"][0]["rows"][0]["cells"]

    summary = cells(await anon.get(f"{PUBLIC}/items/{totals['id']}"))
    assert summary[relation["id"]][0]["target"] == item["id"]
    assert summary[rollup["id"]][0]["text"] == "42"
    assert summary[hidden_rollup["id"]][0]["placeholder"]

    assert summary[filtered_counts[0]["id"]][0]["text"] == "0"
    assert summary[filtered_counts[1]["id"]][0]["placeholder"]

    public_inputs = await anon.get(f"{PUBLIC}/items/{inputs['id']}")
    assert public_inputs.status_code == 200, public_inputs.text
    title_column, amount_column = public_inputs.json()["views"][0]["columns"]
    assert title_column["wrap_limit"] == 2
    assert amount_column["width"] == 220
    assert amount_column["type"] == "number"

    row_path = f"{PUBLIC}/items/{item['id']}"

    async def row_detail():
        response = await anon.get(row_path)
        assert response.status_code == 200, response.text
        return response.json()["row"]

    assert (await row_detail())["cells"][amount["id"]][0]["text"] == "42"
    expanded = await editor.client.patch(
        view_path,
        json={"config": {"visible_properties": ["title", amount["id"], confidential["id"]]}},
    )
    assert expanded.status_code == 200, expanded.text
    assert confidential["id"] not in cells(await anon.get(f"{PUBLIC}/items/{inputs['id']}"))
    assert confidential["id"] not in (await row_detail())["cells"]
    assert (await anon.get(f"{PUBLIC}/search", params={"q": "87645"})).json() == []
    await publish(world)
    assert (
        cells(await anon.get(f"{PUBLIC}/items/{inputs['id']}"))[confidential["id"]][0]["text"]
        == "87645"
    )
    assert (await row_detail())["cells"][confidential["id"]][0]["text"] == "87645"

    inputs_detail = (await editor.client.get(f"/databases/{inputs['id']}")).json()
    narrowed = await editor.client.patch(
        view_path,
        json={
            "config": {"filter": {"property": "title", "operator": "equals", "value": "Other"}},
            "filter_revision": inputs_detail["views"][0]["filter_revision"],
            "schema_version": inputs_detail["schema_version"],
        },
    )
    assert narrowed.status_code == 200, narrowed.text
    # A row no view shows any more is not a page of the site either.
    assert (await anon.get(row_path)).status_code == 404


async def test_published_row_remains_readable_after_a_filter_option_is_removed(
    world: World, api: Api
):
    await allow(world)
    editor = world.editor
    database = await create_database(editor, world.general, level_rank=0)
    path = f"/databases/{database['id']}"
    stage = await add_property(editor, database, "Stage", "select", options=[{"name": "Open"}])
    notes = await add_property(editor, database, "Notes", "text")
    opened = option_id(stage, "Open")
    row = await create_row(
        editor, database, values={stage["id"]: opened, notes["id"]: "Still visible"}
    )
    await store(row["id"], paragraph(t("Published row body")))
    current = (await editor.client.get(path)).json()
    default = current["views"][0]
    view = await editor.client.patch(
        f"/database-views/{default['id']}",
        json={
            "filter_revision": default["filter_revision"],
            "schema_version": current["schema_version"],
            "config": {
                "visible_properties": [stage["id"], notes["id"]],
                "filter": {"property": stage["id"], "operator": "equals", "value": opened},
            },
        },
    )
    assert view.status_code == 200, view.text
    await publish(world)
    changed = await editor.client.patch(
        f"{path}/properties/{stage['id']}", json={"config": {"options": []}}
    )
    assert changed.status_code == 200, changed.text

    response = await api.client().get(f"{PUBLIC}/items/{row['id']}")
    assert response.status_code == 200, response.text
    assert "Published row body" in str(response.json()["content"])
    assert response.json()["row"]["cells"][notes["id"]][0]["text"] == "Still visible"


async def test_published_row_membership_queries_are_capped_for_nonmatching_views(
    world: World, api: Api
):
    await allow(world)
    editor = world.editor
    database = await create_database(editor, world.general, level_rank=0)
    path = f"/databases/{database['id']}"
    row = await create_row(editor, database, "Published row")
    notes = await add_property(editor, database, "Notes", "text")
    default = (await editor.client.get(f"{path}/views")).json()[0]
    changed = await editor.client.patch(
        f"/database-views/{default['id']}", json={"config": {"visible_properties": ["title"]}}
    )
    assert changed.status_code == 200, changed.text
    for index in range(34):
        view = await editor.client.post(
            f"{path}/views",
            json={
                "name": f"View {index}",
                "config": {
                    "visible_properties": ["title", notes["id"]],
                    "filter": {"property": "title", "operator": "equals", "value": f"Row {index}"},
                },
            },
        )
        assert view.status_code == 201, view.text
    await publish(world)
    queries = []

    def count_membership(_connection, _cursor, statement, *_):
        if "JOIN database_rows" in statement:
            queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", count_membership)
    try:
        response = await api.client().get(f"{PUBLIC}/items/{row['id']}")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count_membership)
    assert response.status_code == 200, response.text
    assert response.json()["row"] is None
    assert 0 < len(queries) <= 32


async def test_title_only_views_do_not_use_up_the_row_detail_view_limit(world: World, api: Api):
    await allow(world)
    editor = world.editor
    database = await create_database(editor, world.general, level_rank=0)
    path = f"/databases/{database['id']}"
    notes = await add_property(editor, database, "Notes", "text")
    row = await create_row(editor, database, values={notes["id"]: "Shown at the end"})
    default = (await editor.client.get(f"{path}/views")).json()[0]
    changed = await editor.client.patch(
        f"/database-views/{default['id']}", json={"config": {"visible_properties": ["title"]}}
    )
    assert changed.status_code == 200, changed.text
    for index in range(33):
        view = await editor.client.post(
            f"{path}/views",
            json={"name": f"Titles {index}", "config": {"visible_properties": ["title"]}},
        )
        assert view.status_code == 201, view.text
    last = await editor.client.post(
        f"{path}/views",
        json={"name": "With notes", "config": {"visible_properties": ["title", notes["id"]]}},
    )
    assert last.status_code == 201, last.text
    await publish(world)
    response = await api.client().get(f"{PUBLIC}/items/{row['id']}")
    assert response.status_code == 200, response.text
    assert response.json()["row"]["cells"][notes["id"]][0]["text"] == "Shown at the end"
