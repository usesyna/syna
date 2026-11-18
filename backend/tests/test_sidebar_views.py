"""The views at the top of the conversations section (threads, saved, scheduled) in a
person's sidebar layout: their order and the hidden ones, those three words only."""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.limits import SIDEBAR_LIST_MAX
from syna.sidebar.models import SidebarLayout

from .conftest import World
from .test_sidebar import EMPTY, get, put, url


async def test_the_views_are_saved_and_read_back(world: World) -> None:
    saved = await put(
        world.editor,
        world.acme,
        {
            "conversation_views": ["saved", "threads", "scheduled"],
            "hidden_conversation_views": ["scheduled"],
        },
    )
    assert saved["layout"] == {
        **EMPTY,
        "conversation_views": ["saved", "threads", "scheduled"],
        "hidden_conversation_views": ["scheduled"],
    }
    assert await get(world.editor, world.acme) == saved
    # Only the person's own sidebar.
    assert (await get(world.viewer, world.acme))["layout"] == EMPTY


async def test_only_the_three_views_are_accepted(world: World) -> None:
    for field in ("conversation_views", "hidden_conversation_views"):
        for value in (["invented"], ["saved", "mentions"]):
            response = await world.editor.client.put(
                url(world.acme), json={"layout": {field: value}}
            )
            assert response.status_code == 422, (field, value)
            assert response.json()["code"] == "request.invalid", (field, value)
    assert (await get(world.editor, world.acme))["updated_at"] is None


async def test_a_stored_layout_with_an_unknown_view_still_loads_without_it(
    db: AsyncSession, world: World
) -> None:
    await put(world.editor, world.acme, {"tools": ["search"]})
    await db.execute(
        update(SidebarLayout)
        .where(
            SidebarLayout.user_id == world.editor.id,
            SidebarLayout.workspace_id == uuid.UUID(world.acme),
        )
        .values(
            layout={
                **EMPTY,
                "tools": ["search"],
                "conversation_views": ["mentions", "saved", "threads"],
                "hidden_conversation_views": ["mentions"],
            }
        )
    )
    await db.commit()
    read = await get(world.editor, world.acme)
    assert read["layout"] == {
        **EMPTY,
        "tools": ["search"],
        "conversation_views": ["saved", "threads"],
    }


async def test_a_layout_saved_before_the_views_existed_reads_with_empty_lists(
    db: AsyncSession, world: World
) -> None:
    await put(world.editor, world.acme, {"tools": ["search"]})
    older = {key: value for key, value in EMPTY.items() if "conversation_views" not in key}
    await db.execute(
        update(SidebarLayout)
        .where(
            SidebarLayout.user_id == world.editor.id,
            SidebarLayout.workspace_id == uuid.UUID(world.acme),
        )
        .values(layout={**older, "tools": ["search"]})
    )
    await db.commit()
    read = await get(world.editor, world.acme)
    assert read["layout"] == {**EMPTY, "tools": ["search"]}


async def test_malformed_views_are_refused(world: World) -> None:
    for field in ("conversation_views", "hidden_conversation_views"):
        for value in (["Saved"], ["x" * 61], [""], ["<b>"], [1], "saved"):
            response = await world.editor.client.put(
                url(world.acme), json={"layout": {field: value}}
            )
            assert response.status_code == 422, (field, value)
            assert response.json()["code"] == "request.invalid", (field, value)
        too_many = ["saved"] * (SIDEBAR_LIST_MAX + 1)
        response = await world.editor.client.put(
            url(world.acme), json={"layout": {field: too_many}}
        )
        assert response.status_code == 422, field
    assert (await get(world.editor, world.acme))["updated_at"] is None


async def test_the_reset_brings_the_views_back(world: World) -> None:
    await put(world.editor, world.acme, {"hidden_conversation_views": ["threads", "saved"]})
    response = await world.editor.client.delete(url(world.acme))
    assert response.status_code == 204, response.text
    assert await get(world.editor, world.acme) == {"layout": EMPTY, "updated_at": None}
