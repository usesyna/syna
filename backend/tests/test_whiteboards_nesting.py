"""Whiteboards nested under pages: the tree, creation, moves, trash and purge."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem

from .conftest import Actor, Api, World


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
    sketch = await board(world.editor, world.general, "Sketch", parent_page_id=handbook["id"])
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
