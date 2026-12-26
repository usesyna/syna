"""Databases shown inside a document: the ``databaseView`` block and every consumer of page
content."""

import json
import uuid

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem
from syna.pages import document
from syna.pages.references import visible_snapshot

from .conftest import Actor, Api, World
from .database_support import create_database, create_row
from .test_whiteboards_embedding import page, paragraph, store


def view_block(database_id: str, view_id: str | None = None) -> dict:
    """The block the editor writes for a database shown in a page."""
    attrs = {"databaseId": database_id}
    if view_id is not None:
        attrs["viewId"] = view_id
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "databaseView", "attrs": attrs}],
    }


async def mention_of(actor: Actor, page_id: str, target_id: str) -> dict | None:
    response = await actor.client.get(f"/pages/{page_id}/references")
    assert response.status_code == 200, response.text
    return next((m for m in response.json()["mentions"] if m["page_id"] == target_id), None)


def test_the_block_is_a_reference_to_the_database_and_adds_no_text() -> None:
    database_id, view_id = str(uuid.uuid4()), str(uuid.uuid4())
    doc = document.load(None)
    document.replace_content(
        doc,
        {
            "type": "doc",
            "content": [
                {
                    "type": "blockGroup",
                    "content": [paragraph("Tasks below"), view_block(database_id, view_id)],
                }
            ],
        },
    )
    text, snapshot = document.derive(doc)
    assert text == "Tasks below"
    assert document.references(snapshot) == (set(), {uuid.UUID(database_id)})
    assert snapshot["content"][0]["content"][1]["content"] == [
        {"type": "databaseView", "attrs": {"databaseId": database_id, "viewId": view_id}}
    ]


async def test_an_inline_database_is_a_child_database_resolved_for_who_may_read_it(
    world: World, db: AsyncSession
) -> None:
    host = await page(world.owner, world.general, "Host", level_rank=0)
    # Creating it from the page: a database page under it, then the block.
    inline = await create_database(world.owner, world.general, "Inline", parent_id=host["id"])
    hidden = await create_database(world.owner, world.general, "Payroll", level_rank=20)
    await create_row(world.owner, hidden, "Salary of Ada")
    await store(
        host["id"],
        paragraph("Intro"),
        view_block(inline["id"], inline["views"][0]["id"]),
        view_block(hidden["id"]),
    )

    seen = await mention_of(world.viewer, host["id"], inline["id"])
    assert (seen["state"], seen["title"], seen["kind"]) == ("available", "Inline", "database")
    restricted = await mention_of(world.viewer, host["id"], hidden["id"])
    assert restricted is None
    assert "Payroll" not in (await world.viewer.client.get(f"/pages/{host['id']}/references")).text
    # The database lists the pages that show it, to who can open them.
    backlinks = await world.admin.client.get(f"/pages/{hidden['id']}/backlinks")
    assert [p["title"] for p in backlinks.json()] == ["Host"]
    # The page's memory mirror and text hold no rows.
    mirror = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == host["id"]))
    assert "Salary" not in (mirror.body or "")
    # Trashed, then purged: removed for who can read the trash, hidden from the others;
    # once purged, a deleted block without a title.
    await world.owner.client.delete(f"/pages/{hidden['id']}")
    assert (await mention_of(world.admin, host["id"], hidden["id"]))["state"] == "removed"
    assert await mention_of(world.viewer, host["id"], hidden["id"]) is None
    await world.owner.client.post(f"/pages/{hidden['id']}/purge")
    purged = await mention_of(world.admin, host["id"], hidden["id"])
    assert (purged["state"], purged["title"]) == ("removed", None)


async def test_a_view_of_another_database_or_none_is_refused_alike(world: World) -> None:
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    payroll = await create_database(world.owner, world.general, "Payroll", level_rank=20)

    answers = []
    for view_id in (payroll["views"][0]["id"], str(uuid.uuid4())):
        response = await world.viewer.client.post(
            f"/databases/{tasks['id']}/query", json={"view_id": view_id}
        )
        answers.append((response.status_code, response.json()))
    assert answers[0] == answers[1]
    assert answers[0][0] == 404
    # The view's own database the viewer cannot read: as if it did not exist.
    unreadable = await world.viewer.client.post(
        f"/databases/{payroll['id']}/query", json={"view_id": payroll["views"][0]["id"]}
    )
    missing = await world.viewer.client.post(
        f"/databases/{uuid.uuid4()}/query", json={"view_id": payroll["views"][0]["id"]}
    )
    assert (unreadable.status_code, unreadable.json()) == (missing.status_code, missing.json())
    assert unreadable.status_code == 404


async def test_public_links_serve_nothing_of_a_database_shown_in_a_page(
    world: World, anonymous: AsyncClient
) -> None:
    allowed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"public_links": "editors"}
    )
    assert allowed.status_code == 200, allowed.text
    host = await page(world.owner, world.general, "Host", level_rank=0)
    tasks = await create_database(world.owner, world.general, "Tasks board", level_rank=0)
    await create_row(world.owner, tasks, "Ship the release")
    await store(host["id"], paragraph("Written by hand"), view_block(tasks["id"]))

    preview = await world.owner.client.post(f"/pages/{host['id']}/public-link/preview", json={})
    assert preview.status_code == 200, preview.text
    assert preview.json()["embedded_databases"] == 1
    scope = {
        name: preview.json()[name]
        for name in ("page_ids", "attachment_ids", "level_rank", "project_id")
    }
    created = await world.owner.client.post(
        f"/pages/{host['id']}/public-link", json={"confirm": True, **scope}
    )
    assert created.status_code == 201, created.text
    served = await anonymous.get(f"/public/shares/{created.json()['link']['token']}")
    body = json.dumps(served.json())
    assert "Written by hand" in body
    for hidden in ("databaseView", "Tasks board", "Ship the release", tasks["id"]):
        assert hidden not in body
    assert len(served.json()["content"]["content"][0]["content"]) == 1


async def test_agents_read_a_database_shown_in_a_page_as_a_reference_and_keep_it(
    world: World, api: Api
) -> None:
    from .mcp_support import connect, ok

    host = await page(world.owner, world.general, "Host", level_rank=0)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=10)
    payroll = await create_database(world.owner, world.general, "Payroll", level_rank=20)
    view_id = tasks["views"][0]["id"]
    await store(host["id"], view_block(tasks["id"], view_id), view_block(payroll["id"]))
    _, created = await api.token(world.editor)

    async with connect(created["token"]) as client:
        read = await ok(client, "get_page", id=host["id"])
        markdown = read.data["markdown"]
        assert (
            f"[{tasks['views'][0]['name']}](syna://database/{tasks['id']}/views/{view_id})"
            in markdown
        )
        assert payroll["id"] not in markdown
        assert "Payroll" not in read.dump()
        mentions = {m["id"]: m for m in read.data["mentions"]}
        assert mentions[tasks["id"]]["title"] == "Tasks"
        assert payroll["id"] not in mentions
        await ok(
            client,
            "update_page",
            id=host["id"],
            markdown=markdown,
            base_version=read.data["page"]["version"],
        )

    content = (await world.owner.client.get(f"/pages/{host['id']}/content")).json()["content"]
    blocks = [
        node for container in content["content"][0]["content"] for node in container["content"]
    ]
    assert blocks == [
        {"type": "databaseView", "attrs": {"databaseId": tasks["id"], "viewId": view_id}},
    ]


async def test_get_page_uses_first_live_view_name_after_embedded_view_is_deleted(
    world: World, api: Api
) -> None:
    from .mcp_support import connect, ok

    host = await page(world.editor, world.general, "Host")
    tasks = await create_database(world.editor, world.general, "Tasks")
    view = await world.editor.client.post(
        f"/databases/{tasks['id']}/views", json={"name": "Sprint"}
    )
    view_id = view.json()["id"]
    await store(host["id"], view_block(tasks["id"], view_id))
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        uri = f"syna://database/{tasks['id']}/views/{view_id}"
        before = await ok(client, "get_page", id=host["id"])
        assert before.data["markdown"] == f"[Sprint]({uri})"
        removed = await world.editor.client.delete(f"/database-views/{view_id}")
        assert removed.status_code == 204
        after = await ok(client, "get_page", id=host["id"])
        assert after.data["markdown"] == f"[{tasks['views'][0]['name']}]({uri})"


def test_markdown_export_writes_a_link_line_without_a_title() -> None:
    from syna.pages.markdown import page_content_to_markdown

    database_id = uuid.uuid4()
    content = {
        "type": "doc",
        "content": [{"type": "blockGroup", "content": [view_block(str(database_id))]}],
    }
    assert page_content_to_markdown(content) == f"[Database](/pages/{database_id})\n"


async def test_a_place_without_a_view_yet_stays_in_what_a_reader_is_sent(
    world: World, db: AsyncSession
) -> None:
    """Otherwise the page would come filtered, and so read only, to whoever is writing it."""
    shown = await create_database(world.owner, world.general, "Deals", level_rank=0)
    hidden = await create_database(world.owner, world.general, "Payroll", level_rank=20)
    waiting = view_block("", "")

    def snapshot(*blocks: dict) -> dict:
        return {"type": "doc", "content": [{"type": "blockGroup", "content": list(blocks)}]}

    original = snapshot(view_block(shown["id"], ""), waiting)
    workspace = uuid.UUID(world.acme)
    sent = await visible_snapshot(db, world.viewer.principal, workspace, original)
    assert sent == original
    secret = snapshot(waiting, view_block(hidden["id"], ""))
    sent = await visible_snapshot(db, world.viewer.principal, workspace, secret)
    assert sent == snapshot(waiting)
