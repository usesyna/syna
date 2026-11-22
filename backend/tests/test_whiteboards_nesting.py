"""Whiteboards nested under pages: the tree, creation, moves, trash and purge."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem
from syna.whiteboards.models import Whiteboard

from .conftest import Actor, Api, World
from .mcp_support import connect, ok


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


async def children(actor: Actor, page_id: str) -> list[tuple[str, str]]:
    response = await actor.client.get(f"/pages/{page_id}/children")
    assert response.status_code == 200, response.text
    return [(node["node"], node["title"]) for node in response.json()]


async def mirror_of(db: AsyncSession, board_id: str) -> MemoryItem | None:
    await db.rollback()
    return await db.scalar(
        select(MemoryItem)
        .where(MemoryItem.external_id == board_id)
        .execution_options(populate_existing=True)
    )


# --- Creation and the tree --------------------------------------------------


async def test_a_whiteboard_is_created_under_a_page_and_listed_among_its_children(
    world: World,
) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    await page(world.editor, world.general, "Intro", parent_id=handbook["id"])
    sketch = await board(
        world.editor, world.general, "Sketch", parent_page_id=handbook["id"], icon="🎨"
    )
    await page(world.editor, world.general, "Outro", parent_id=handbook["id"])

    assert (sketch["parent_page_id"], sketch["position"]) == (handbook["id"], 1)
    # The level of the page by default, like a sub-page.
    assert sketch["level_rank"] == 0
    assert [crumb["title"] for crumb in sketch["breadcrumbs"]] == ["Handbook"]
    assert await children(world.viewer, handbook["id"]) == [
        ("page", "Intro"),
        ("whiteboard", "Sketch"),
        ("page", "Outro"),
    ]
    node = (await world.viewer.client.get(f"/pages/{handbook['id']}/children")).json()[1]
    assert node == {
        "node": "whiteboard",
        "id": sketch["id"],
        "project_id": world.general,
        "parent_id": handbook["id"],
        "title": "Sketch",
        "icon": "🎨",
        "level_rank": 0,
        "has_children": False,
        "has_preview": False,
        "version": 0,
        "updated_at": node["updated_at"],
    }
    # The root of the tree lists pages only: whiteboards at the top level stay in their list.
    roots = (await world.viewer.client.get(f"/projects/{world.general}/pages")).json()
    assert [(n["node"], n["title"], n["has_children"]) for n in roots] == [
        ("page", "Handbook", True)
    ]
    listed = (await world.viewer.client.get(f"/projects/{world.general}/whiteboards")).json()
    assert [(b["id"], b["parent_page_id"]) for b in listed] == [(sketch["id"], handbook["id"])]
    assert (await world.viewer.client.get(f"/whiteboards/{sketch['id']}")).json()[
        "breadcrumbs"
    ] == [{"id": handbook["id"], "title": "Handbook", "icon": None}]


async def test_a_reader_learns_nothing_of_a_nested_whiteboard_they_cannot_open(
    world: World,
) -> None:
    open_page = await page(world.owner, world.general, "Open", level_rank=0)
    await board(world.owner, world.general, "Hidden", parent_page_id=open_page["id"], level_rank=20)

    # The viewer (clearance 0) reads the page but not the whiteboard: no node, no child.
    assert await children(world.viewer, open_page["id"]) == []
    seen = (await world.viewer.client.get(f"/pages/{open_page['id']}")).json()
    assert seen["has_children"] is False
    roots = (await world.viewer.client.get(f"/projects/{world.general}/pages")).json()
    assert [n["has_children"] for n in roots] == [False]
    assert await children(world.admin, open_page["id"]) == [("whiteboard", "Hidden")]


async def test_creating_under_a_page_checks_the_page_and_the_level(world: World, api: Api) -> None:
    other = (await api.create_project(world.owner, world.acme, "Docs"))["id"]
    elsewhere = await page(world.owner, other, "Elsewhere", level_rank=0)
    secret = await page(world.owner, world.general, "Secret", level_rank=20)
    internal = await page(world.owner, world.general, "Internal", level_rank=10)
    database = await page(world.owner, world.general, "Tasks", kind="database", level_rank=0)
    trashed = await page(world.owner, world.general, "Old", level_rank=0)
    await world.owner.client.delete(f"/pages/{trashed['id']}")
    url = f"/projects/{world.general}/whiteboards"

    for parent in (elsewhere["id"], secret["id"], trashed["id"], str(uuid.uuid4())):
        refused = await world.editor.client.post(url, json={"parent_page_id": parent})
        assert (refused.status_code, refused.json()["code"]) == (
            404,
            "whiteboard.parent_not_found",
        )
    refused = await world.editor.client.post(url, json={"parent_page_id": database["id"]})
    assert (refused.status_code, refused.json()["code"]) == (409, "whiteboard.parent_not_allowed")
    below = await world.owner.client.post(
        url, json={"parent_page_id": internal["id"], "level_rank": 0}
    )
    assert (below.status_code, below.json()["code"]) == (409, "whiteboard.level_below_parent")
    above = await board(world.owner, world.general, parent_page_id=internal["id"], level_rank=30)
    assert above["level_rank"] == 30
    # A viewer cannot create anything.
    assert (
        await world.viewer.client.post(url, json={"parent_page_id": internal["id"]})
    ).status_code == 403


# --- Moves and levels -------------------------------------------------------


async def test_a_whiteboard_is_moved_under_a_page_reordered_and_taken_back_to_the_top(
    world: World,
) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    notes = await page(world.editor, world.general, "Notes", level_rank=0)
    intro = await page(world.editor, world.general, "Intro", parent_id=handbook["id"])
    sketch = await board(world.editor, world.general, "Sketch", level_rank=0)
    url = f"/whiteboards/{sketch['id']}/move"

    moved = await world.editor.client.post(url, json={"parent_page_id": handbook["id"]})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["parent_page_id"], moved.json()["applied"]) == (handbook["id"], True)
    assert await children(world.editor, handbook["id"]) == [
        ("page", "Intro"),
        ("whiteboard", "Sketch"),
    ]
    # Before a sibling: the whiteboard goes first.
    before = await world.editor.client.post(
        url, json={"parent_page_id": handbook["id"], "before_id": intro["id"]}
    )
    assert before.status_code == 200, before.text
    assert await children(world.editor, handbook["id"]) == [
        ("whiteboard", "Sketch"),
        ("page", "Intro"),
    ]
    # A page can be placed before a whiteboard too.
    outro = await page(world.editor, world.general, "Outro", parent_id=handbook["id"])
    placed = await world.editor.client.post(
        f"/pages/{outro['id']}/move",
        json={"parent_id": handbook["id"], "before_id": sketch["id"]},
    )
    assert placed.status_code == 200, placed.text
    assert await children(world.editor, handbook["id"]) == [
        ("page", "Outro"),
        ("whiteboard", "Sketch"),
        ("page", "Intro"),
    ]
    # A sibling that is not under the page, nothing under the top level.
    refused = await world.editor.client.post(
        url, json={"parent_page_id": notes["id"], "before_id": intro["id"]}
    )
    assert refused.status_code == 409
    refused = await world.editor.client.post(url, json={"before_id": intro["id"]})
    assert (refused.status_code, refused.json()["code"]) == (409, "whiteboard.before_not_sibling")
    # Under another page, then back to the top level.
    assert (
        await world.editor.client.post(url, json={"parent_page_id": notes["id"]})
    ).status_code == 200
    assert await children(world.editor, handbook["id"]) == [("page", "Outro"), ("page", "Intro")]
    assert await children(world.editor, notes["id"]) == [("whiteboard", "Sketch")]
    top = await world.editor.client.post(url, json={})
    assert (top.status_code, top.json()["parent_page_id"]) == (200, None)
    assert await children(world.editor, notes["id"]) == []
    # Nothing goes under a whiteboard.
    nested = await world.editor.client.post(
        f"/projects/{world.general}/pages", json={"parent_id": sketch["id"]}
    )
    assert nested.status_code == 404


async def test_a_nested_whiteboard_is_never_less_confidential_than_its_page(
    world: World, db: AsyncSession
) -> None:
    internal = await page(world.owner, world.general, "Internal", level_rank=10)
    sketch = await board(world.owner, world.general, "Sketch", level_rank=0)
    image = await world.owner.client.post(
        f"/whiteboards/{sketch['id']}/images",
        files={"file": ("a.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png")},
    )
    assert image.status_code == 201, image.text

    # Moved under a more confidential page, it is raised with its images and mirror.
    moved = await world.owner.client.post(
        f"/whiteboards/{sketch['id']}/move", json={"parent_page_id": internal["id"]}
    )
    assert moved.json()["level_rank"] == 10
    attachment = (
        await world.owner.client.get(f"/attachments/{image.json()['attachment_id']}")
    ).json()
    assert attachment["level_rank"] == 10
    assert (await mirror_of(db, sketch["id"])).level_rank == 10
    assert (await world.viewer.client.get(f"/whiteboards/{sketch['id']}")).status_code == 404
    # Lowering it below the page is refused, as for a sub-page.
    lowered = await world.owner.client.put(
        f"/whiteboards/{sketch['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert (lowered.status_code, lowered.json()["code"]) == (409, "whiteboard.level_below_parent")
    # Raising the page raises the whiteboard, its images and its mirror.
    raised = await world.owner.client.put(
        f"/pages/{internal['id']}/level", json={"level_rank": 20, "dry_run": True}
    )
    assert raised.json()["raised_descendants"] == 1
    raised = await world.owner.client.put(f"/pages/{internal['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    assert (await world.owner.client.get(f"/whiteboards/{sketch['id']}")).json()["level_rank"] == 20
    assert (await mirror_of(db, sketch["id"])).level_rank == 20
    attachment = (
        await world.owner.client.get(f"/attachments/{image.json()['attachment_id']}")
    ).json()
    assert attachment["level_rank"] == 20


# --- Trash and purge --------------------------------------------------------


async def test_a_nested_whiteboard_follows_its_page_into_the_trash_and_back(
    world: World, db: AsyncSession
) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    chapter = await page(world.editor, world.general, "Chapter", parent_id=handbook["id"])
    deep = await board(world.editor, world.general, "Deep", parent_page_id=chapter["id"])
    alone = await board(world.editor, world.general, "Alone", parent_page_id=handbook["id"])
    # One trashed on its own first: it stays in the trash when the page comes back.
    assert (await world.editor.client.delete(f"/whiteboards/{alone['id']}")).status_code == 204

    assert (await world.editor.client.delete(f"/pages/{handbook['id']}")).status_code == 204
    read = (await world.editor.client.get(f"/whiteboards/{deep['id']}")).json()
    assert read["trashed_at"] is not None
    assert (await mirror_of(db, deep["id"])).trashed_at is not None
    # Trashed with its page, it is not listed on its own (the page's entry stands for it).
    trash = (await world.editor.client.get(f"/projects/{world.general}/whiteboard-trash")).json()
    assert [item["id"] for item in trash] == [alone["id"]]

    assert (await world.editor.client.post(f"/pages/{handbook['id']}/restore")).status_code == 200
    read = (await world.editor.client.get(f"/whiteboards/{deep['id']}")).json()
    assert (read["trashed_at"], read["parent_page_id"]) == (None, chapter["id"])
    assert (await mirror_of(db, deep["id"])).trashed_at is None
    assert (await world.editor.client.get(f"/whiteboards/{alone['id']}")).json()[
        "trashed_at"
    ] is not None
    # Restored on its own while its page is in the trash, it comes back at the top level.
    await world.editor.client.delete(f"/pages/{chapter['id']}")
    restored = await world.editor.client.post(f"/whiteboards/{deep['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert (restored.json()["parent_page_id"], restored.json()["trashed_at"]) == (None, None)


async def test_a_page_with_a_whiteboard_the_caller_cannot_open_is_not_trashed_by_them(
    world: World,
) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    await board(world.owner, world.general, "Secret", parent_page_id=handbook["id"], level_rank=30)

    refused = await world.editor.client.delete(f"/pages/{handbook['id']}")
    assert refused.status_code == 403
    assert "Secret" not in refused.text


async def test_purging_a_page_purges_the_whiteboards_under_it(
    world: World, api: Api, db: AsyncSession
) -> None:
    handbook = await page(world.owner, world.general, "Handbook", level_rank=0)
    chapter = await page(world.owner, world.general, "Chapter", parent_id=handbook["id"])
    deep = await board(world.owner, world.general, "Deep", parent_page_id=chapter["id"])
    image = await world.owner.client.post(
        f"/whiteboards/{deep['id']}/images",
        files={"file": ("a.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png")},
    )
    assert image.status_code == 201
    await world.owner.client.delete(f"/pages/{handbook['id']}")

    assert (await world.owner.client.post(f"/pages/{handbook['id']}/purge")).status_code == 204
    assert (await world.owner.client.get(f"/whiteboards/{deep['id']}")).status_code == 404
    assert await mirror_of(db, deep["id"]) is None
    assert (
        await world.owner.client.get(f"/attachments/{image.json()['attachment_id']}")
    ).status_code == 404
    purges = await api.audit(world.owner, world.acme, action="whiteboard.purge")
    assert [(e["target_id"], e["metadata"]["reason"]) for e in purges] == [(deep["id"], "manual")]


async def test_the_expired_trash_of_pages_takes_their_whiteboards(
    world: World, db: AsyncSession
) -> None:
    from datetime import UTC, datetime, timedelta

    from syna.pages import service as pages

    handbook = await page(world.owner, world.general, "Handbook", level_rank=0)
    deep = await board(world.owner, world.general, "Deep", parent_page_id=handbook["id"])
    await world.owner.client.delete(f"/pages/{handbook['id']}")

    await pages.purge_expired_trash(db, now=datetime.now(UTC) + timedelta(days=31))
    await db.commit()
    assert await db.scalar(select(Whiteboard).where(Whiteboard.id == uuid.UUID(deep["id"]))) is None
    assert await mirror_of(db, deep["id"]) is None


# --- Other projects ---------------------------------------------------------


async def test_moving_a_page_to_another_project_takes_its_whiteboards_and_counts_them(
    world: World, api: Api, db: AsyncSession
) -> None:
    handbook = await page(world.owner, world.secret, "Handbook", level_rank=0)
    deep = await board(world.owner, world.secret, "Deep", parent_page_id=handbook["id"])
    image = await world.owner.client.post(
        f"/whiteboards/{deep['id']}/images",
        files={"file": ("a.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png")},
    )
    url = f"/pages/{handbook['id']}/move"

    preview = await world.owner.client.post(
        url, json={"project_id": world.general, "parent_id": None, "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    change = preview.json()["move_change"]
    assert (change["items"], change["widening"]) == (2, True)
    refused = await world.owner.client.post(
        url, json={"project_id": world.general, "parent_id": None}
    )
    assert refused.json()["code"] == "page.widening_confirmation_required"
    assert (await world.viewer.client.get(f"/whiteboards/{deep['id']}")).status_code == 404

    moved = await world.owner.client.post(
        url, json={"project_id": world.general, "parent_id": None, "confirm_widening": True}
    )
    assert moved.status_code == 200, moved.text
    read = (await world.viewer.client.get(f"/whiteboards/{deep['id']}")).json()
    assert (read["project_id"], read["parent_page_id"]) == (world.general, handbook["id"])
    assert str((await mirror_of(db, deep["id"])).project_id) == world.general
    attachment = (
        await world.owner.client.get(f"/attachments/{image.json()['attachment_id']}")
    ).json()
    assert attachment["project_id"] == world.general


async def test_moving_a_whiteboard_under_a_page_of_another_project_is_confirmed(
    world: World,
) -> None:
    handbook = await page(world.owner, world.general, "Handbook", level_rank=0)
    roadmap = await board(world.owner, world.secret, "Roadmap", level_rank=0)
    url = f"/whiteboards/{roadmap['id']}/move"
    body = {"project_id": world.general, "parent_page_id": handbook["id"]}

    preview = await world.owner.client.post(url, json={**body, "dry_run": True})
    assert preview.status_code == 200, preview.text
    assert (preview.json()["applied"], preview.json()["parent_page_id"]) == (False, None)
    assert preview.json()["move_change"]["widening"] is True
    refused = await world.owner.client.post(url, json=body)
    assert refused.json()["code"] == "whiteboard.widening_confirmation_required"

    moved = await world.owner.client.post(url, json={**body, "confirm_widening": True})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["project_id"], moved.json()["parent_page_id"]) == (
        world.general,
        handbook["id"],
    )
    assert await children(world.viewer, handbook["id"]) == [("whiteboard", "Roadmap")]
    # A page of a project other than the target is not a parent.
    other_page = await page(world.owner, world.secret, "Elsewhere", level_rank=0)
    wrong = await world.owner.client.post(url, json={"parent_page_id": other_page["id"]})
    assert (wrong.status_code, wrong.json()["code"]) == (404, "whiteboard.parent_not_found")


# --- The agent server -------------------------------------------------------


async def test_the_agent_server_lists_nested_whiteboards_among_the_children(
    api: Api, world: World
) -> None:
    owner = world.owner
    parent = await page(owner, world.general, "Handbook", level_rank=0)
    child = await page(owner, world.general, "Intro", parent_id=parent["id"])
    sketch = await board(owner, world.general, "Sketch", parent_page_id=parent["id"])
    hidden = await board(owner, world.general, "Reorg", parent_page_id=parent["id"], level_rank=30)
    _, created = await api.token(world.editor, read_only=True)

    async with connect(created["token"]) as client:
        listed = await ok(client, "list_pages", parent_id=parent["id"])
        roots = await ok(client, "list_pages", project_id=world.general)

    assert [(node["node"], node["kind"], node["id"]) for node in listed.data["pages"]] == [
        ("page", "doc", child["id"]),
        ("whiteboard", "whiteboard", sketch["id"]),
    ]
    nested = listed.data["pages"][1]
    assert nested["uri"] == f"syna://whiteboard/{sketch['id']}"
    assert (nested["title"], nested["has_children"]) == ("Sketch", False)
    assert f"- Sketch [whiteboard, Public] syna://whiteboard/{sketch['id']}" in listed.text
    assert "Reorg" not in listed.dump()
    assert hidden["id"] not in listed.dump()
    # A whiteboard at the top of a project is not a page of its tree.
    assert {node["node"] for node in roots.data["pages"]} == {"page"}
