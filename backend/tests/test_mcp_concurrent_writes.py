"""Calls of one person that run at the same time never wait on each other forever.

A page's room stores its change in a transaction of its own while the call keeps the
token locked in its own: the locks the two transactions take must never cross in a way
the database cannot see.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.messaging import messages
from syna.messaging.models import Message
from syna.pages import service as pages_service
from syna.pages.models import Page
from syna.pages.realtime import rooms

from .conftest import Api, World, wait_until_blocked
from .mcp_support import call, connect, ok
from .messaging import create_channel
from .test_mcp_conversations import revoke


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


async def test_two_writes_of_one_token_that_also_rename_one_page_both_finish(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first write stored its change and is about to rename the page in its own
    transaction, which still holds the token; the second holds the room, with the page's
    row, and reads the token again. Two calls with one token only share that lock: the
    second goes on, the room lets go of the row and the first renames the page."""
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
    update_page = pages_service.update_page
    second: list[asyncio.Task] = []

    async with connect(created["token"]) as client:
        await client.list_tools()

        async def another_write_meanwhile(*args, **kwargs):
            if not second:
                second.append(
                    asyncio.create_task(
                        call(
                            client,
                            "update_page",
                            id=page["id"],
                            markdown="Two",
                            mode="append",
                            title="Second",
                        )
                    )
                )
                await wait_until_blocked(second[0])
            return await update_page(*args, **kwargs)

        monkeypatch.setattr(pages_service, "update_page", another_write_meanwhile)
        async with asyncio.timeout(20):
            first = await call(
                client, "update_page", id=page["id"], markdown="One", mode="append", title="First"
            )
            late = await second[0]

    assert not first.is_error, first.text
    assert not late.is_error, late.text
    await rooms.flush(page_id)
    text, title = (
        await db.execute(select(Page.content_text, Page.title).where(Page.id == page_id))
    ).one()
    assert text.split("\n") == ["Start.", "One", "Two"]
    assert title in ("First", "Second")


async def _posts(world: World, *channels: dict) -> int:
    async with SessionLocal() as session:
        return await session.scalar(
            select(func.count(Message.id)).where(
                Message.conversation_id.in_([uuid.UUID(channel["id"]) for channel in channels]),
                Message.author_id == world.editor.id,
            )
        )


async def test_two_posts_of_one_token_both_finish_and_both_count(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two calls with one token hold its row together, each until it commits: neither
    writes that row while it holds it (the count of calls is written after the commit),
    so neither waits for the other to let go of what it holds itself."""
    here = await create_channel(world.editor, world.general, "here")
    there = await create_channel(world.editor, world.general, "there")
    _, created = await api.token(world.editor, include_conversations=True)
    post_message = messages.post_message
    second: list[asyncio.Task] = []

    async with connect(created["token"]) as client:
        await client.list_tools()

        async def another_post_meanwhile(*args, **kwargs):
            if not second:
                second.append(
                    asyncio.create_task(
                        call(client, "post_message", conversation_id=there["id"], text="two")
                    )
                )
                await wait_until_blocked(second[0])
            return await post_message(*args, **kwargs)

        monkeypatch.setattr(messages, "post_message", another_post_meanwhile)
        async with asyncio.timeout(20):
            first = await call(client, "post_message", conversation_id=here["id"], text="one")
            late = await second[0]

    assert not first.is_error, first.text
    assert not late.is_error, late.text
    assert await _posts(world, here, there) == 2
    counted = await db.scalar(
        select(PersonalAccessToken.mcp_calls).where(
            PersonalAccessToken.id == uuid.UUID(created["id"])
        )
    )
    assert counted == 2


async def test_a_revocation_waits_for_a_write_that_holds_the_token(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sharing the lock is between calls only: revoking the token deletes its row, which
    waits for the write that holds it. The write finishes as allowed; the token is gone
    right after."""
    channel = await create_channel(world.editor, world.general, "here")
    _, created = await api.token(world.editor, include_conversations=True)
    post_message = messages.post_message
    revoking: list[asyncio.Task] = []

    async with connect(created["token"]) as client:
        await client.list_tools()

        async def revoked_meanwhile(*args, **kwargs):
            revoking.append(asyncio.create_task(revoke(created["id"])))
            await wait_until_blocked(revoking[0])
            assert not revoking[0].done()
            return await post_message(*args, **kwargs)

        monkeypatch.setattr(messages, "post_message", revoked_meanwhile)
        async with asyncio.timeout(20):
            posted = await call(client, "post_message", conversation_id=channel["id"], text="one")
            await revoking[0]

    assert not posted.is_error, posted.text
    assert await _posts(world, channel) == 1
    async with SessionLocal() as session:
        assert await session.get(PersonalAccessToken, uuid.UUID(created["id"])) is None
