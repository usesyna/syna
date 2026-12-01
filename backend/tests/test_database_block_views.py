"""The view of a database block: a view of the database that belongs to the page showing it.

Acme's General project has the default level 10: owner (everything), admin (20), editor (10),
viewer (0).
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.models import DatabaseView
from syna.pages import service as pages

from .conftest import Actor, Api, World, wait_for_waiters
from .database_support import add_property, create_database, create_row, run_query
from .test_database_view_block import view_block
from .test_page_duplicate import content_of, duplicate_of
from .test_whiteboards_embedding import page, paragraph, store


async def block_view(actor: Actor, database: dict, page_id: str, expect: int = 201, **body):
    response = await actor.client.post(
        f"/databases/{database['id']}/views",
        json={"name": "For this page", "page_id": page_id, **body},
    )
    assert response.status_code == expect, response.text
    return response.json()


async def age(db: AsyncSession, view_id: str) -> None:
    """Make a view old enough to leave with its block."""
    await db.execute(
        update(DatabaseView)
        .where(DatabaseView.id == uuid.UUID(view_id))
        .values(created_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await db.commit()


def shown_views(content: dict) -> list[dict]:
    found, pending = [], [content]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if node.get("type") == "databaseView":
                found.append(node["attrs"])
            pending.extend(reversed(node.get("content") or []))
    return found


async def test_the_view_of_a_block_stays_out_of_the_database_and_its_page_edits_it(
    world: World,
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    await create_row(world.editor, tasks, "Ship")
    own = await block_view(world.editor, tasks, host["id"], config={"row_limit": 10})
    assert own["page_id"] == host["id"]
    await store(host["id"], view_block(tasks["id"], own["id"]))

    # Not among the database's views, wherever they are listed.
    database = (await world.editor.client.get(f"/databases/{tasks['id']}")).json()
    assert own["id"] not in [view["id"] for view in database["views"]]
    listed = (await world.editor.client.get(f"/databases/{tasks['id']}/views")).json()
    assert own["id"] not in [view["id"] for view in listed]
    # Read by the readers of the page and the database, its rows like any view's.
    read = await world.viewer.client.get(f"/database-views/{own['id']}")
    assert read.status_code == 200, read.text
    assert read.json()["config"]["row_limit"] == 10
    rows = await world.viewer.client.post(
        f"/databases/{tasks['id']}/query", json={"view_id": own["id"]}
    )
    assert [row["title"] for row in rows.json()["rows"]] == ["Ship"]

    # Changed by the editors of the page; a reader keeps changes to themselves.
    refused = await world.viewer.client.patch(
        f"/database-views/{own['id']}", json={"config": {"row_limit": 50}}
    )
    assert refused.status_code == 403
    changed = await world.editor.client.patch(
        f"/database-views/{own['id']}", json={"name": "Mine", "config": {"row_limit": 50}}
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["name"], changed.json()["config"]["row_limit"]) == ("Mine", 50)
    # The database's views are left as they were.
    again = (await world.editor.client.get(f"/databases/{tasks['id']}")).json()["views"]
    assert again == database["views"]

    # It is not managed as one of the database's views.
    for response in (
        await world.editor.client.delete(f"/database-views/{own['id']}"),
        await world.editor.client.post(
            f"/database-views/{own['id']}/duplicate", json={"name": "Copy"}
        ),
        await world.editor.client.post(f"/database-views/{own['id']}/move", json={}),
    ):
        assert response.status_code == 404, response.text


async def test_who_may_make_the_view_of_a_block(world: World) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    payroll = await page(world.admin, world.general, "Payroll notes", level_rank=20)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    await block_view(world.viewer, tasks, host["id"], 403)
    # A page the caller cannot open is answered like a missing one.
    hidden = await block_view(world.editor, tasks, payroll["id"], 404)
    missing = await block_view(world.editor, tasks, str(uuid.uuid4()), 404)
    assert hidden == missing
    # A form belongs to the database itself.
    await block_view(world.editor, tasks, host["id"], 422, layout="form")
    # The view of a page the reader of the database cannot open stays out of reach.
    own = await block_view(world.admin, tasks, payroll["id"])
    for actor in (world.editor, world.viewer):
        response = await actor.client.get(f"/database-views/{own['id']}")
        assert response.status_code == 404
        response = await actor.client.patch(f"/database-views/{own['id']}", json={"name": "X"})
        assert response.status_code == 404


@pytest.mark.parametrize("change", ["create", "update"])
async def test_a_view_of_a_page_waits_for_a_level_change_of_the_page_and_checks_again(
    world: World, db: AsyncSession, change: str
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    own = await block_view(world.editor, tasks, host["id"])
    await store(host["id"], view_block(tasks["id"], own["id"]))
    found = await pages.get_page(db, world.owner.principal, uuid.UUID(host["id"]))
    await pages.change_level(
        db, world.owner.principal, found, 20, confirm_lowering=False, dry_run=False
    )

    pending = asyncio.create_task(
        world.editor.client.post(
            f"/databases/{tasks['id']}/views", json={"name": "Late", "page_id": host["id"]}
        )
        if change == "create"
        else world.editor.client.patch(f"/database-views/{own['id']}", json={"name": "Late"})
    )
    await wait_for_waiters(1)
    await db.commit()

    result = await pending
    assert result.status_code == 404, result.text
    names = await db.scalars(
        select(DatabaseView.name).where(DatabaseView.page_id == uuid.UUID(host["id"]))
    )
    assert names.all() == ["For this page"]


async def test_a_view_of_a_page_waits_for_a_level_change_of_its_database_elsewhere(
    world: World, api: Api, db: AsyncSession
) -> None:
    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.owner, lab, "Tasks", level_rank=0)
    own = await block_view(world.editor, tasks, host["id"])
    await store(host["id"], view_block(tasks["id"], own["id"]))
    found = await pages.get_page(db, world.owner.principal, uuid.UUID(tasks["id"]))
    await pages.change_level(
        db, world.owner.principal, found, 20, confirm_lowering=False, dry_run=False
    )

    pending = asyncio.create_task(
        world.editor.client.patch(f"/database-views/{own['id']}", json={"name": "Late"})
    )
    await wait_for_waiters(1)
    await db.commit()

    result = await pending
    assert result.status_code == 404, result.text
    name = await db.scalar(select(DatabaseView.name).where(DatabaseView.id == uuid.UUID(own["id"])))
    assert name == "For this page"


async def test_a_view_started_from_another_waits_for_a_level_change_of_its_page(
    world: World, db: AsyncSession
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    other = await page(world.editor, world.general, "Plans", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    source = await block_view(world.editor, tasks, other["id"], name="Plans board")
    await store(other["id"], view_block(tasks["id"], source["id"]))
    found = await pages.get_page(db, world.owner.principal, uuid.UUID(other["id"]))
    await pages.change_level(
        db, world.owner.principal, found, 20, confirm_lowering=False, dry_run=False
    )

    pending = asyncio.create_task(
        world.editor.client.post(
            f"/databases/{tasks['id']}/views",
            json={"name": "Copy", "page_id": host["id"], "source_view_id": source["id"]},
        )
    )
    await wait_for_waiters(1)
    await db.commit()

    result = await pending
    assert result.status_code == 404, result.text
    names = await db.scalars(
        select(DatabaseView.name).where(DatabaseView.page_id == uuid.UUID(host["id"]))
    )
    assert names.all() == []


async def test_a_view_started_from_another_copies_it_as_it_is_once_a_property_goes(
    world: World, db: AsyncSession
) -> None:
    from syna.databases.access import load_database

    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    due = await add_property(world.editor, tasks, "Due", "date")
    sorts = [{"property": due["id"], "direction": "ascending"}]
    saved = await world.editor.client.post(
        f"/databases/{tasks['id']}/views", json={"name": "By date", "config": {"sorts": sorts}}
    )
    assert saved.status_code == 201, saved.text
    # A property change holds the schema while the copy is asked for.
    await load_database(db, uuid.UUID(tasks["id"]), for_update=True)
    pending = asyncio.create_task(
        world.editor.client.post(
            f"/databases/{tasks['id']}/views",
            json={"name": "Copy", "page_id": host["id"], "source_view_id": saved.json()["id"]},
        )
    )
    await wait_for_waiters(1)
    await db.execute(
        update(DatabaseView)
        .where(DatabaseView.id == uuid.UUID(saved.json()["id"]))
        .values(config={"sorts": []})
    )
    await db.commit()

    result = await pending
    assert result.status_code == 201, result.text
    assert result.json()["config"]["sorts"] == []


async def test_a_reader_of_the_database_alone_cannot_run_the_view_of_a_hidden_page(
    world: World, api: Api
) -> None:
    from .mcp_support import call, connect

    payroll = await page(world.admin, world.general, "Payroll notes", level_rank=20)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    await create_row(world.editor, tasks, "Ship")
    own = await block_view(world.admin, tasks, payroll["id"], config={"row_limit": 10})
    await store(payroll["id"], view_block(tasks["id"], own["id"]))
    missing = str(uuid.uuid4())

    for actor in (world.editor, world.viewer):
        answers = []
        for view_id in (own["id"], missing):
            for route in ("query", "calculations"):
                response = await actor.client.post(
                    f"/databases/{tasks['id']}/{route}", json={"view_id": view_id}
                )
                assert response.status_code == 404, response.text
                answers.append(response.json())
        # Answered exactly like a view that does not exist.
        assert answers[:2] == answers[2:]
    # The reader of the page runs it.
    rows = await run_query(world.admin, tasks, view_id=own["id"])
    assert [row["title"] for row in rows["rows"]] == ["Ship"]

    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        for tool in ("query_database", "calculate_database"):
            result = await call(client, tool, database_id=tasks["id"], view_id=own["id"])
            assert result.is_error, result.text
            assert "Ship" not in result.text


async def test_what_the_view_of_a_block_answers_is_made_from_its_page_too(
    world: World, db: AsyncSession
) -> None:
    from syna.databases import query
    from syna.databases.access import get_database
    from syna.databases.compute import Used
    from syna.mcp.authorization import Authorization
    from syna.pages.models import Page

    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    await create_row(world.editor, tasks, "Ship")
    own = await block_view(world.editor, tasks, host["id"])
    await store(host["id"], view_block(tasks["id"], own["id"]))

    auth = Authorization()
    auth.track_reads(db)
    found = await get_database(db, world.editor.principal, uuid.UUID(tasks["id"]))
    used = Used()
    result = await query.query(
        db, world.editor.principal, found, query.QuerySpec(view_id=uuid.UUID(own["id"])), used=used
    )
    assert [row["title"] for row in result.rows] == ["Ship"]
    host_id = uuid.UUID(host["id"])
    # The page is among the rows the final check reads again, and what the answer is held at.
    assert (Page, (host_id,)) in auth.loaded
    assert used.rows[host_id] == (uuid.UUID(world.general), 0)


async def test_the_view_leaves_with_its_block_and_comes_back_with_it(
    world: World, db: AsyncSession
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    own = await block_view(world.editor, tasks, host["id"])
    url = f"/database-views/{own['id']}"
    # A new view waits for its block to be stored.
    await store(host["id"], paragraph("Not yet"))
    assert (await world.editor.client.get(url)).status_code == 200
    await store(host["id"], paragraph("Here"), view_block(tasks["id"], own["id"]))

    # The block is removed, even right after it was added: the view goes with it.
    await store(host["id"], paragraph("Gone"))
    assert (await world.editor.client.get(url)).status_code == 404
    # Back with the block (an undo, a restored revision).
    await store(host["id"], view_block(tasks["id"], own["id"]))
    assert (await world.editor.client.get(url)).status_code == 200

    # The page in the trash keeps it; restored, the page shows it again.
    assert (await world.editor.client.delete(f"/pages/{host['id']}")).status_code < 300
    restored = await world.editor.client.post(f"/pages/{host['id']}/restore")
    assert restored.status_code < 300, restored.text
    assert (await world.editor.client.get(url)).status_code == 200
    # Purged, the page takes it along.
    assert (await world.editor.client.delete(f"/pages/{host['id']}")).status_code < 300
    purged = await world.owner.client.post(f"/pages/{host['id']}/purge")
    assert purged.status_code < 300, purged.text
    assert (
        await db.scalar(select(DatabaseView).where(DatabaseView.id == uuid.UUID(own["id"]))) is None
    )


async def test_a_view_no_block_ever_showed_goes_after_a_while(
    world: World, db: AsyncSession
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    abandoned = await block_view(world.editor, tasks, host["id"])
    await store(host["id"], paragraph("No block"))
    assert (await world.editor.client.get(f"/database-views/{abandoned['id']}")).status_code == 200
    await age(db, abandoned["id"])
    await store(host["id"], paragraph("Still no block"))
    assert (await world.editor.client.get(f"/database-views/{abandoned['id']}")).status_code == 404


async def test_a_deleted_property_detaches_from_the_view_of_a_block_until_restored(
    world: World,
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    due = await add_property(world.editor, tasks, "Due", "date")
    own = await block_view(
        world.editor,
        tasks,
        host["id"],
        config={"sorts": [{"property": due["id"], "direction": "descending"}]},
    )
    await store(host["id"], view_block(tasks["id"], own["id"]))
    url = f"/database-views/{own['id']}"

    removed = await world.editor.client.delete(f"/databases/{tasks['id']}/properties/{due['id']}")
    assert removed.status_code < 300, removed.text
    assert (await world.editor.client.get(url)).json()["config"]["sorts"] == []
    restored = await world.editor.client.post(
        f"/databases/{tasks['id']}/properties/{due['id']}/restore"
    )
    assert restored.status_code < 300, restored.text
    assert (await world.editor.client.get(url)).json()["config"]["sorts"] == [
        {"property": due["id"], "direction": "descending"}
    ]
    # A renamed property is the same property: the view keeps it.
    renamed = await world.editor.client.patch(
        f"/databases/{tasks['id']}/properties/{due['id']}", json={"name": "Deadline"}
    )
    assert renamed.status_code == 200, renamed.text
    assert (await world.editor.client.get(url)).json()["config"]["sorts"][0]["property"] == due[
        "id"
    ]


async def test_a_view_back_with_its_block_follows_the_properties_changed_meanwhile(
    world: World,
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    due = await add_property(world.editor, tasks, "Due", "date")
    sorts = [{"property": due["id"], "direction": "descending"}]
    own = await block_view(world.editor, tasks, host["id"], config={"sorts": sorts})
    url = f"/database-views/{own['id']}"
    property_url = f"/databases/{tasks['id']}/properties/{due['id']}"
    await store(host["id"], view_block(tasks["id"], own["id"]))
    await store(host["id"], paragraph("Block removed"))
    assert (await world.editor.client.get(url)).status_code == 404

    # The property is deleted while the view is in the trash: back, the view leaves it out.
    assert (await world.editor.client.delete(property_url)).status_code < 300
    await store(host["id"], view_block(tasks["id"], own["id"]))
    assert (await world.editor.client.get(url)).json()["config"]["sorts"] == []
    # Restored while the view is in the trash again: back, the view has it again.
    await store(host["id"], paragraph("Block removed again"))
    assert (await world.editor.client.post(f"{property_url}/restore")).status_code < 300
    await store(host["id"], view_block(tasks["id"], own["id"]))
    assert (await world.editor.client.get(url)).json()["config"]["sorts"] == sorts


async def test_a_copy_of_the_page_has_copies_of_the_views_of_its_blocks(
    world: World, db: AsyncSession
) -> None:
    root = await page(world.owner, world.general, "Handbook", level_rank=0)
    kept = await create_database(world.owner, world.general, "Kept", level_rank=0)
    inline = await create_database(
        world.owner, world.general, "Inline", level_rank=0, parent_id=root["id"]
    )
    own = await block_view(world.owner, kept, root["id"], config={"row_limit": 10})
    inner = await block_view(world.owner, inline, root["id"], layout="board")
    shared = kept["views"][0]["id"]
    await store(
        root["id"],
        view_block(kept["id"], own["id"]),
        view_block(inline["id"], inner["id"]),
        view_block(kept["id"], shared),
    )

    copy = await duplicate_of(world.owner, root["id"], include_subpages=True)
    [mine, theirs, saved] = shown_views((await content_of(world.owner, copy["id"]))["content"])
    # A saved view of the database is shown as it is.
    assert saved == {"databaseId": kept["id"], "viewId": shared}
    # The views of the blocks are the copy's own.
    assert mine["databaseId"] == kept["id"]
    assert mine["viewId"] != own["id"]
    copied = await db.get(DatabaseView, uuid.UUID(mine["viewId"]))
    assert (str(copied.page_id), copied.name, copied.config["row_limit"]) == (
        copy["id"],
        "For this page",
        10,
    )
    # The view of a database copied along goes with the copy of that database.
    [inline_copy] = [
        node["id"]
        for node in (await world.owner.client.get(f"/pages/{copy['id']}/children")).json()
    ]
    assert theirs["databaseId"] == inline_copy
    moved = await db.get(DatabaseView, uuid.UUID(theirs["viewId"]))
    assert (str(moved.database_id), str(moved.page_id), moved.layout) == (
        inline_copy,
        copy["id"],
        "board",
    )
    # The original keeps its own.
    assert shown_views((await content_of(world.owner, root["id"]))["content"])[0] == {
        "databaseId": kept["id"],
        "viewId": own["id"],
    }
    response = await world.owner.client.get(f"/database-views/{own['id']}")
    assert response.status_code == 200
    # A query through the copy's view reads the rows like the original's.
    await create_row(world.owner, kept, "Row")
    rows = await run_query(world.owner, kept, view_id=mine["viewId"])
    assert [row["title"] for row in rows["rows"]] == ["Row"]


async def test_agents_read_and_write_back_the_view_of_a_block(
    world: World, api: Api, db: AsyncSession
) -> None:
    from .mcp_support import connect, ok

    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    own = await block_view(world.editor, tasks, host["id"], name="Sprint board")
    await store(host["id"], view_block(tasks["id"], own["id"]))
    await age(db, own["id"])
    _, created = await api.token(world.editor)

    async with connect(created["token"]) as client:
        read = await ok(client, "get_page", id=host["id"])
        uri = f"syna://database/{tasks['id']}/views/{own['id']}"
        assert read.data["markdown"] == f"[Sprint board]({uri})"
        await ok(
            client,
            "update_page",
            id=host["id"],
            markdown=read.data["markdown"] + "\n\nMore text",
            base_version=read.data["page"]["version"],
        )
        # The database's views listed to agents leave it out.
        database = await ok(client, "get_database", id=tasks["id"])
        assert own["id"] not in database.dump()

    content = (await content_of(world.editor, host["id"]))["content"]
    assert shown_views(content) == [{"databaseId": tasks["id"], "viewId": own["id"]}]
    assert (await world.editor.client.get(f"/database-views/{own['id']}")).status_code == 200


async def test_a_site_shows_the_view_of_a_block_only_in_that_block(world: World, api: Api) -> None:
    from .test_sharing import allow
    from .test_sites import PUBLIC, _nodes, publish

    await allow(world)
    editor = world.editor
    home = await page(editor, world.general, "Home", level_rank=0)
    left_out = await page(editor, world.general, "Drafts", level_rank=0, parent_id=home["id"])
    tasks = await create_database(
        editor, world.general, "Tasks", level_rank=0, parent_id=home["id"]
    )
    await create_row(editor, tasks, "Published row")
    notes = await page(editor, world.general, "Notes", level_rank=0, parent_id=home["id"])
    own = await block_view(editor, tasks, home["id"], name="Home board", layout="list")
    hidden = await block_view(editor, tasks, left_out["id"], name="Draft view")
    # Views of the served page that none of its blocks shows.
    await block_view(editor, tasks, home["id"], name="Never shown")
    borrowed = await block_view(editor, tasks, home["id"], name="Shown elsewhere")
    await store(home["id"], paragraph("Welcome"), view_block(tasks["id"], own["id"]))
    await store(left_out["id"], view_block(tasks["id"], hidden["id"]))
    await store(notes["id"], view_block(tasks["id"], borrowed["id"]))

    preview = await publish(world, root_id=home["id"], excluded_ids=[left_out["id"]])
    assert "Draft view" not in str(preview)
    anon = api.client()
    index = await anon.get(PUBLIC, params={"item": home["id"]})
    assert index.status_code == 200, index.text
    [embed] = [
        node for node in _nodes(index.json()["item"]["content"]) if node["type"] == "siteEmbed"
    ]
    assert embed["attrs"] == {"pageId": tasks["id"], "viewId": own["id"]}
    item = await anon.get(f"{PUBLIC}/items/{tasks['id']}")
    assert item.status_code == 200, item.text
    views = item.json()["views"]
    # The database's own views first, then the view of the block, marked as the block's.
    assert [(view["name"], view["page_id"]) for view in views] == [
        (tasks["views"][0]["name"], None),
        ("Home board", home["id"]),
    ]
    assert [row["cells"]["title"][0]["text"] for row in views[1]["groups"][0]["rows"]] == [
        "Published row"
    ]
    for name in ("Draft view", "Never shown", "Shown elsewhere"):
        assert name not in item.text
        assert name not in str(preview)


async def test_a_link_shows_the_view_of_a_block_only_while_its_block_shows_it(
    world: World, anonymous: AsyncClient
) -> None:
    from .test_sharing import allow, assert_gone, publish, read

    await allow(world)
    owner = world.owner
    host = await page(owner, world.general, "Roadmap", level_rank=0)
    tasks = await create_database(owner, world.general, "Tasks", level_rank=0, parent_id=host["id"])
    await create_row(owner, tasks, "Published row")
    own = await block_view(owner, tasks, host["id"], name="Roadmap board")
    unshown = await block_view(owner, tasks, host["id"], name="Never shown")
    await store(host["id"], view_block(tasks["id"], own["id"]))
    token = (await publish(owner, host["id"], include_subpages=True, database_values=True))["link"][
        "token"
    ]

    shown = await read(anonymous, token, f"/pages/{tasks['id']}/views/{own['id']}")
    assert shown.status_code == 200, shown.text
    await assert_gone(anonymous, token, f"/pages/{tasks['id']}/views/{unshown['id']}")
    listed = await read(anonymous, token, f"/pages/{tasks['id']}")
    assert "Never shown" not in listed.text


def living(*blocks: dict) -> dict:
    """A living block whose nested blocks hold ``blocks``: public readers never receive them."""
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {"type": "livingBlock", "attrs": {"ruleId": str(uuid.uuid4()), "status": "ready"}},
            {"type": "blockGroup", "content": list(blocks)},
        ],
    }


async def test_a_view_of_a_block_within_a_living_block_is_not_public(
    world: World, api: Api, anonymous: AsyncClient
) -> None:
    from .test_sharing import allow, assert_gone, publish, read
    from .test_sites import PUBLIC
    from .test_sites import publish as publish_site

    await allow(world)
    owner = world.owner
    home = await page(owner, world.general, "Home", level_rank=0)
    tasks = await create_database(owner, world.general, "Tasks", level_rank=0, parent_id=home["id"])
    await create_row(owner, tasks, "Published row")
    shown = await block_view(owner, tasks, home["id"], name="Shown board")
    nested = await block_view(owner, tasks, home["id"], name="Generated board")
    await store(
        home["id"],
        view_block(tasks["id"], shown["id"]),
        living(view_block(tasks["id"], nested["id"])),
    )

    await publish_site(world, root_id=home["id"])
    item = await api.client().get(f"{PUBLIC}/items/{tasks['id']}")
    assert item.status_code == 200, item.text
    assert "Shown board" in item.text
    assert "Generated board" not in item.text

    token = (await publish(owner, home["id"], include_subpages=True, database_values=True))["link"][
        "token"
    ]
    served = await read(anonymous, token, f"/pages/{tasks['id']}/views/{shown['id']}")
    assert served.status_code == 200, served.text
    await assert_gone(anonymous, token, f"/pages/{tasks['id']}/views/{nested['id']}")


async def test_undoing_a_move_is_refused_once_the_view_of_a_moved_block_changed(
    api: Api, world: World
) -> None:
    from .test_page_move_files import move

    lab = (await api.create_project(world.owner, world.acme, "Lab"))["id"]
    host = await page(world.owner, world.general, "Host", level_rank=0)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    own = await block_view(world.owner, tasks, host["id"])
    await store(host["id"], view_block(tasks["id"], own["id"]))
    moved = await move(world.owner, host["id"], lab, remember=True)
    # The database stayed behind; the view of the block moved with its page.
    changed = await world.owner.client.patch(
        f"/database-views/{own['id']}", json={"name": "Changed after the move"}
    )
    assert changed.status_code == 200, changed.text

    undone = await world.owner.client.post(
        f"/pages/{host['id']}/move", json={"parent_id": None, "undo_token": moved["undo_token"]}
    )
    assert undone.status_code == 409, undone.text
    assert undone.json()["code"] == "page.move_history_changed"


async def test_the_view_of_a_block_starts_from_another_view_as_it_is_saved(
    world: World,
) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    payroll = await page(world.admin, world.general, "Payroll notes", level_rank=20)
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    site = await add_property(world.editor, tasks, "Site", "url")
    due = await add_property(world.editor, tasks, "Due", "date")
    condition = {"property": site["id"], "operator": "equals", "value": "https://a.example"}
    saved = await world.editor.client.post(
        f"/databases/{tasks['id']}/views", json={"name": "Links", "config": {"filter": condition}}
    )
    assert saved.status_code == 201, saved.text
    source = saved.json()
    converted = await world.editor.client.post(
        f"/databases/{tasks['id']}/properties/{site['id']}/convert", json={"type": "text"}
    )
    assert converted.status_code == 200, converted.text
    marked = {**condition, "needs_repair": True}
    sorts = [{"property": due["id"], "direction": "ascending"}]

    # Sent back as shown, a condition awaiting repair is refused as a new filter...
    await block_view(world.editor, tasks, host["id"], 422, config={"filter": marked})
    # ...the view started from the saved one keeps it, with the changes made on top.
    own = await block_view(
        world.editor,
        tasks,
        host["id"],
        name="Links here",
        source_view_id=source["id"],
        config={"sorts": sorts},
    )
    assert (own["page_id"], own["name"]) == (host["id"], "Links here")
    assert (own["config"]["filter"], own["config"]["sorts"]) == (marked, sorts)
    # The source is left as it was.
    again = (await world.editor.client.get(f"/databases/{tasks['id']}/views")).json()
    assert next(view for view in again if view["id"] == source["id"])["config"]["sorts"] == []

    # A changed filter is based on the source's revision, as a change to the source would be.
    title = {"property": "title", "operator": "contains", "value": "Ship"}
    stale = await block_view(
        world.editor,
        tasks,
        host["id"],
        409,
        source_view_id=source["id"],
        config={"filter": {"and": [marked, title]}},
        filter_revision=0,
        schema_version=0,
    )
    assert stale["code"] == "database_view.filter_revision_conflict"
    fresh = await block_view(
        world.editor,
        tasks,
        host["id"],
        source_view_id=source["id"],
        config={"filter": {"and": [marked, title]}},
        filter_revision=source_filter_revision(again, source["id"]),
        schema_version=(await world.editor.client.get(f"/databases/{tasks['id']}")).json()[
            "schema_version"
        ],
    )
    assert fresh["config"]["filter"] == {"and": [marked, title]}

    # Only from a view the person reads, of the same database.
    hidden = await block_view(world.admin, tasks, payroll["id"])
    other = await create_database(world.editor, world.general, "Other", level_rank=0)
    for source_id in (hidden["id"], other["views"][0]["id"]):
        await block_view(world.editor, tasks, host["id"], 404, source_view_id=source_id)
    # A view of the database itself is not made from another: that is a duplicate.
    response = await world.editor.client.post(
        f"/databases/{tasks['id']}/views", json={"name": "Copy", "source_view_id": source["id"]}
    )
    assert response.status_code == 422, response.text


def source_filter_revision(views: list[dict], view_id: str) -> int:
    return next(view for view in views if view["id"] == view_id)["filter_revision"]
