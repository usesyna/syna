"""Whiteboards embedded in pages: the block, references, backlinks, the preview and every
consumer of page content."""

import json
import uuid

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionLocal
from syna.memory.models import MemoryItem
from syna.pages import document, service
from syna.pages import tasks as page_tasks

from .conftest import Actor, Api, World

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


async def page(actor: Actor, project_id: str, title: str = "Page", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def board(actor: Actor, project_id: str, title: str = "Board", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/whiteboards", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def upload_preview(actor: Actor, whiteboard_id: str, data: bytes):
    url = f"/whiteboards/{whiteboard_id}"
    scene = (await actor.client.get(f"{url}/scene")).json()
    return await actor.client.put(
        f"{url}/preview",
        params={key: scene[key] for key in ("version", "scene_hash")},
        content=data,
        headers={"content-type": "image/png"},
    )


def paragraph(text: str) -> dict:
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


def embed(whiteboard_id: str) -> dict:
    """The block the editor writes for an embedded whiteboard."""
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "whiteboard", "attrs": {"whiteboardId": whiteboard_id}}],
    }


async def store(page_id: str, *blocks: dict) -> None:
    """Store a document the way the realtime server does, then run the debounced pass."""
    doc = document.load(None)
    document.replace_content(
        doc, {"type": "doc", "content": [{"type": "blockGroup", "content": list(blocks)}]}
    )
    plain, snapshot = document.derive(doc)
    async with SessionLocal() as session:
        await service.store_content(
            session,
            uuid.UUID(page_id),
            state=doc.get_update(),
            text=plain,
            snapshot=snapshot,
            editor_id=None,
        )
        await session.commit()
    await page_tasks.sync_memory.func(page_id=page_id)


async def embedded(actor: Actor, page_id: str) -> list[dict]:
    response = await actor.client.get(f"/pages/{page_id}/references")
    assert response.status_code == 200, response.text
    return response.json()["whiteboards"]


# --- The block and its references -------------------------------------------


def test_the_block_holds_only_the_id_and_adds_nothing_to_the_text() -> None:
    board_id = str(uuid.uuid4())
    doc = document.load(None)
    document.replace_content(
        doc,
        {
            "type": "doc",
            "content": [{"type": "blockGroup", "content": [paragraph("Plan"), embed(board_id)]}],
        },
    )
    text, snapshot = document.derive(doc)
    assert text == "Plan"
    assert document.embedded_whiteboards(snapshot) == [uuid.UUID(board_id)]
    assert snapshot["content"][0]["content"][1]["content"] == [
        {"type": "whiteboard", "attrs": {"whiteboardId": board_id}}
    ]
    # An id that is not one is ignored.
    assert (
        document.embedded_whiteboards(
            {"type": "doc", "content": [{"type": "whiteboard", "attrs": {"whiteboardId": "x"}}]}
        )
        == []
    )


async def test_references_resolve_an_embedded_whiteboard_for_who_may_read_it(
    world: World, api: Api
) -> None:
    host = await page(world.owner, world.general, "Host", level_rank=0)
    open_board = await board(world.owner, world.general, "Open", level_rank=0, icon="🎨")
    hidden = await board(world.owner, world.general, "Hidden", level_rank=20)
    secret = await board(world.owner, world.secret, "Secret", level_rank=0)
    foreign = await board(world.outsider, world.other_general, "Foreign", level_rank=0)
    missing = str(uuid.uuid4())
    await store(
        host["id"],
        embed(open_board["id"]),
        embed(hidden["id"]),
        embed(secret["id"]),
        embed(foreign["id"]),
        embed(missing),
    )

    seen = await embedded(world.viewer, host["id"])
    assert seen[0] == {
        "whiteboard_id": open_board["id"],
        "state": "available",
        "project_id": world.general,
        "title": "Open",
        "icon": "🎨",
        "level_rank": 0,
        "version": 0,
        "has_preview": False,
    }
    # What the viewer may not open is left out, and so is an id of no whiteboard at all.
    assert seen[1:] == []
    # The owner reads the ones of this workspace, never the foreign one.
    owner_view = await embedded(world.owner, host["id"])
    assert [entry["state"] for entry in owner_view] == [
        "available",
        "available",
        "available",
    ]
    # A trashed whiteboard reads as removed to who can see the trash; purged, as removed too,
    # for the page to keep the block.
    await world.owner.client.delete(f"/whiteboards/{open_board['id']}")
    removed = (await embedded(world.viewer, host["id"]))[0]
    assert (removed["state"], removed["icon"]) == ("removed", None)
    await world.owner.client.post(f"/whiteboards/{open_board['id']}/purge")
    purged = await embedded(world.viewer, host["id"])
    assert [(entry["whiteboard_id"], entry["state"]) for entry in purged] == [
        (open_board["id"], "removed")
    ]
    # One the viewer could not open is out of their view once purged, as it was before; the
    # owner who could have opened it sees it as removed.
    await world.owner.client.delete(f"/whiteboards/{hidden['id']}")
    await world.owner.client.post(f"/whiteboards/{hidden['id']}/purge")
    assert [entry["whiteboard_id"] for entry in await embedded(world.viewer, host["id"])] == [
        open_board["id"]
    ]
    assert {
        entry["whiteboard_id"]: entry["state"] for entry in await embedded(world.owner, host["id"])
    } == {
        open_board["id"]: "removed",
        hidden["id"]: "removed",
        secret["id"]: "available",
    }


async def test_a_whiteboard_lists_the_pages_that_embed_it_to_who_can_open_them(
    world: World,
) -> None:
    sketch = await board(world.owner, world.general, "Sketch", level_rank=0)
    public_page = await page(world.owner, world.general, "Public", level_rank=0)
    internal_page = await page(world.owner, world.general, "Internal", level_rank=10)
    await store(public_page["id"], embed(sketch["id"]))
    await store(internal_page["id"], embed(sketch["id"]))
    url = f"/whiteboards/{sketch['id']}/backlinks"

    assert [p["title"] for p in (await world.editor.client.get(url)).json()] == [
        "Internal",
        "Public",
    ]
    # The viewer (clearance 0) does not learn that a level 10 page embeds it.
    assert [p["title"] for p in (await world.viewer.client.get(url)).json()] == ["Public"]
    assert (await world.outsider.client.get(url)).status_code == 404
    # Removing the block removes the backlink.
    await store(public_page["id"], paragraph("No board"))
    assert [p["title"] for p in (await world.viewer.client.get(url)).json()] == []
    # Trashed, it has no backlinks.
    await world.owner.client.delete(f"/whiteboards/{sketch['id']}")
    assert (await world.owner.client.get(url)).json() == []


async def test_the_preview_is_cached_by_its_content_and_never_served_to_others(
    world: World,
) -> None:
    sketch = await board(world.owner, world.general, "Sketch", level_rank=10)
    url = f"/whiteboards/{sketch['id']}/preview"
    stored = await upload_preview(world.owner, sketch["id"], PNG)
    assert stored.status_code == 204

    first = await world.editor.client.get(url)
    assert (first.status_code, first.content) == (200, PNG)
    etag = first.headers["etag"]
    assert "private" in first.headers["cache-control"]
    again = await world.editor.client.get(url, headers={"if-none-match": etag})
    assert (again.status_code, again.content) == (304, b"")
    # Someone who cannot open the whiteboard gets nothing, whatever they send.
    for actor in (world.viewer, world.outsider):
        refused = await actor.client.get(url, headers={"if-none-match": etag})
        assert refused.status_code == 404
    changed = PNG + b"\x01"
    await upload_preview(world.owner, sketch["id"], changed)
    fresh = await world.editor.client.get(url, headers={"if-none-match": etag})
    assert (fresh.status_code, fresh.content) == (200, changed)


# --- Consumers of page content ----------------------------------------------


async def test_the_page_mirror_holds_no_whiteboard_text(world: World, db: AsyncSession) -> None:
    sketch = await board(world.owner, world.general, "Napkin plan", level_rank=0)
    host = await page(world.owner, world.general, "Host", level_rank=0)
    await store(host["id"], paragraph("Intro"), embed(sketch["id"]))

    mirror = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == host["id"]))
    assert "Napkin" not in (mirror.body or "")
    assert sketch["id"] not in (mirror.body or "")
    content = (await world.owner.client.get(f"/pages/{host['id']}/content")).json()
    assert content["text"] == "Intro"


async def test_public_links_serve_nothing_of_whiteboards(
    world: World, anonymous: AsyncClient
) -> None:
    allowed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"public_links": "editors"}
    )
    assert allowed.status_code == 200, allowed.text
    root = await page(world.owner, world.general, "Handbook", level_rank=0)
    child = await page(world.owner, world.general, "Chapter", parent_id=root["id"])
    nested = await board(world.owner, world.general, "Nested", parent_page_id=root["id"])
    shown = await board(world.owner, world.general, "Shown", level_rank=0)
    assert (await upload_preview(world.owner, shown["id"], PNG)).status_code == 204
    await store(root["id"], paragraph("Written by hand"), embed(shown["id"]), embed(nested["id"]))

    preview = await world.owner.client.post(
        f"/pages/{root['id']}/public-link/preview", json={"include_subpages": True}
    )
    assert preview.status_code == 200, preview.text
    shown_preview = preview.json()
    # Nested whiteboards are not sub-pages of the link; embedded ones are left out and said so.
    assert shown_preview["subpages"] == 1
    assert shown_preview["page_ids"] == [root["id"], child["id"]]
    assert shown_preview["embedded_whiteboards"] == 2
    scope = {
        name: shown_preview[name]
        for name in ("page_ids", "attachment_ids", "level_rank", "project_id")
    }
    created = await world.owner.client.post(
        f"/pages/{root['id']}/public-link",
        json={"confirm": True, "include_subpages": True, **scope},
    )
    assert created.status_code == 201, created.text
    token = created.json()["link"]["token"]

    served = await anonymous.get(f"/public/shares/{token}")
    assert served.status_code == 200, served.text
    body = json.dumps(served.json())
    assert "Written by hand" in body
    for hidden in ("whiteboard", "Shown", "Nested", shown["id"], nested["id"]):
        assert hidden not in body
    # The block is dropped with its container: no empty block stands in for it.
    blocks = served.json()["content"]["content"][0]["content"]
    assert len(blocks) == 1
    for path in (f"/pages/{nested['id']}", f"/whiteboards/{shown['id']}/preview"):
        assert (await anonymous.get(f"/public/shares/{token}{path}")).status_code == 404


async def test_agents_read_an_embedded_whiteboard_as_a_reference_and_keep_it(
    world: World, api: Api
) -> None:
    from .mcp_support import connect, ok

    host = await page(world.owner, world.general, "Host", level_rank=0)
    readable = await board(world.owner, world.general, "Readable", level_rank=10)
    hidden = await board(world.owner, world.general, "Hidden plan", level_rank=20)
    await store(host["id"], paragraph("Intro"), embed(readable["id"]), embed(hidden["id"]))
    _, created = await api.token(world.editor)

    async with connect(created["token"]) as client:
        read = await ok(client, "get_page", id=host["id"])
        markdown = read.data["markdown"]
        assert f"[Readable](syna://whiteboard/{readable['id']})" in markdown
        assert hidden["id"] not in markdown
        assert "Hidden plan" not in read.dump()
        assert read.data["whiteboards"] == [
            {
                "id": readable["id"],
                "uri": f"syna://whiteboard/{readable['id']}",
                "title": "Readable",
                "project_id": world.general,
                "level_rank": 10,
            },
        ]
        # Writing back the visible Markdown keeps the readable embed.
        written = await ok(
            client,
            "update_page",
            id=host["id"],
            markdown=markdown + f"\n\nSee [the plan](syna://whiteboard/{readable['id']}) above.\n",
            base_version=read.data["page"]["version"],
        )
        assert written.data["page"]["version"] == read.data["page"]["version"] + 1

    content = (await world.owner.client.get(f"/pages/{host['id']}/content")).json()["content"]
    assert document.embedded_whiteboards(content) == [
        uuid.UUID(readable["id"]),
    ]
    # A link to a whiteboard among other words keeps the words only.
    assert "syna://whiteboard" not in json.dumps(content)
    assert (
        "See the plan above."
        in (await world.owner.client.get(f"/pages/{host['id']}/content")).json()["text"]
    )


def test_markdown_export_writes_a_link_line_without_a_title_and_import_never_fails() -> None:
    from syna.pages.markdown import markdown_to_page_content, page_content_to_markdown

    board_id = uuid.uuid4()
    content = {
        "type": "doc",
        "content": [
            {
                "type": "blockGroup",
                "content": [
                    paragraph("Intro"),
                    embed(str(board_id)),
                    embed("not an id"),
                ],
            }
        ],
    }
    markdown = page_content_to_markdown(content)
    assert markdown == f"Intro\n\n[Whiteboard](/whiteboards/{board_id})\n"
    # Read back, it is an ordinary link.
    back = json.dumps(markdown_to_page_content(markdown))
    assert f"/whiteboards/{board_id}" in back
    # An address an agent may write is not kept by the default import.
    imported = json.dumps(markdown_to_page_content(f"[x](syna://whiteboard/{board_id})"))
    assert "syna://" not in imported


async def test_the_width_of_a_page_survives_whiteboards_embeds_moves_and_levels(
    world: World,
) -> None:
    owner = world.owner
    folder = await page(owner, world.general, "Folder")
    wide = await page(owner, world.general, "Wide")
    url = f"/pages/{wide['id']}"
    assert (await owner.client.patch(url, json={"full_width": True})).status_code == 200
    nested = await board(owner, world.general, "Sketch", parent_page_id=wide["id"])
    await store(wide["id"], paragraph("Intro"), embed(nested["id"]))

    moved = await owner.client.post(f"{url}/move", json={"parent_id": folder["id"]})
    assert (moved.status_code, moved.json()["full_width"]) == (200, True), moved.text
    raised = await owner.client.put(f"{url}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    assert (await owner.client.get(url)).json()["full_width"] is True
    # The whiteboard under it has no width of its own.
    assert "full_width" not in (await owner.client.get(f"/whiteboards/{nested['id']}")).json()
