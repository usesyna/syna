"""Calls of one person that run at the same time never wait on each other forever.

A page's room stores its change in a transaction of its own while the call keeps the
token locked in its own: the locks the two transactions take must never cross in a way
the database cannot see.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages import service as pages_service
from syna.pages.models import Page
from syna.pages.realtime import rooms

from .conftest import Api, World, wait_until_blocked
from .mcp_support import call, connect, ok


async def test_two_writes_of_one_token_to_one_page_both_finish(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first write stored its change and keeps a version of the page in its own
    transaction, which still holds the token; the second holds the room meanwhile and
    waits for that token. Keeping the version must not wait for the room's row lock."""
    _, owner = await api.token(world.owner)
    async with connect(owner["token"]) as client:
        page = (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title="Plan",
                level_rank=0,
                markdown="Start.",
            )
        ).data["page"]
    page_id = uuid.UUID(page["id"])
    _, created = await api.token(world.editor)
    save_version = pages_service.save_version
    second: list[asyncio.Task] = []

    async with connect(created["token"]) as client:
        await client.list_tools()

        async def another_write_meanwhile(*args, **kwargs):
            if not second:
                second.append(
                    asyncio.create_task(
                        call(client, "update_page", id=page["id"], markdown="Two", mode="append")
                    )
                )
                await wait_until_blocked(second[0])
                assert not second[0].done()
                room = rooms._rooms.get(page_id)
                assert room is not None
                assert room.lock.locked()
            return await save_version(*args, **kwargs)

        monkeypatch.setattr(pages_service, "save_version", another_write_meanwhile)
        async with asyncio.timeout(20):
            first = await call(client, "update_page", id=page["id"], markdown="One", mode="append")
            late = await second[0]

    assert not first.is_error, first.text
    assert not late.is_error, late.text
    await rooms.flush(page_id)
    text = await db.scalar(select(Page.content_text).where(Page.id == page_id))
    assert text.split("\n") == ["Start.", "One", "Two"]
