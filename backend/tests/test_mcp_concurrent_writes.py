"""Calls of one person that run at the same time never wait on each other forever.

A page's room stores its change in a transaction of its own while the call keeps the
token locked in its own: the locks the two transactions take must never cross in a way
the database cannot see.
"""

import asyncio
import uuid
from datetime import datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.mcp import tools as pages_tools
from syna.messaging import messages
from syna.messaging.models import Message
from syna.pages import document, realtime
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
    """A second call can wait for the token while the first finishes its committed write."""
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
    room_write = pages_tools._room_write
    second: list[asyncio.Task] = []

    async with connect(created["token"]) as client:
        await client.list_tools()

        async def another_write_meanwhile(*args, **kwargs):
            result = await room_write(*args, **kwargs)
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
            return result

        monkeypatch.setattr(pages_tools, "_room_write", another_write_meanwhile)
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
    """Each concurrent write keeps its own title and body in the same checkpoint."""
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
    store_content = pages_service.store_content
    room_write = pages_tools._room_write
    second_reached_room = asyncio.Event()
    second: list[asyncio.Task] = []

    async with connect(created["token"]) as client:
        await client.list_tools()

        async def enter_room(*args, **kwargs):
            if second:
                second_reached_room.set()
            return await room_write(*args, **kwargs)

        async def another_write_meanwhile(*args, **kwargs):
            version = await store_content(*args, **kwargs)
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
                await second_reached_room.wait()
            return version

        monkeypatch.setattr(pages_tools, "_room_write", enter_room)
        monkeypatch.setattr(pages_service, "store_content", another_write_meanwhile)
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
    assert title == "Second"
    revisions_url = f"/pages/{page_id}/revisions"
    listed = await world.editor.client.get(revisions_url)
    assert listed.status_code == 200, listed.text
    assert [revision["title"] for revision in listed.json()] == ["Second", "First", "Plan"]
    for revision, expected in zip(
        listed.json(), ["Start.\nOne\nTwo", "Start.\nOne", "Start."], strict=True
    ):
        detail = await world.editor.client.get(f"{revisions_url}/{revision['id']}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["title"] == revision["title"]
        assert detail.json()["text"] == expected


@pytest.mark.parametrize("title", [None, "First"])
async def test_page_update_response_matches_its_own_committed_version(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, title: str | None
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        page = (
            await ok(
                client, "create_page", project_id=world.general, title="Plan", markdown="Start."
            )
        ).data["page"]
        url = f"/pages/{page['id']}"
        room_write = pages_tools._room_write
        first_committed = asyncio.Event()
        second_committed = asyncio.Event()
        first_metadata = {}

        async def wait_after_first_commit(*args, **kwargs):
            result = await room_write(*args, **kwargs)
            if first_committed.is_set():
                second_committed.set()
            else:
                first_metadata.update((await world.editor.client.get(url)).json())
                first_committed.set()
                await second_committed.wait()
            return result

        monkeypatch.setattr(pages_tools, "_room_write", wait_after_first_commit)
        async with asyncio.timeout(20), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(
                ok(client, "update_page", id=page["id"], markdown="One", mode="append", title=title)
            )
            await first_committed.wait()
            second = await ok(
                client, "update_page", id=page["id"], markdown="Two", mode="append", title="Second"
            )

    first_result = first.result()
    first_page = first_result.data["page"]
    second_page = second.data["page"]
    assert first_page["version"] == first_metadata["version"] == second_page["version"] - 1
    assert first_page["title"] == first_metadata["title"] == (title or "Plan")
    assert second_page["title"] == "Second"
    assert f"{first_page['title']} [page," in first_result.text
    assert datetime.fromisoformat(first_page["updated_at"]) == datetime.fromisoformat(
        first_metadata["updated_at"]
    )
    assert datetime.fromisoformat(first_page["updated_at"]) < datetime.fromisoformat(
        second_page["updated_at"]
    )


@pytest.mark.parametrize(
    ("title", "intervening_title"), [(None, None), ("New plan", None), ("New plan", "Newer title")]
)
@pytest.mark.parametrize("browser_edit", [False, True])
async def test_retry_keeps_the_checkpoint_with_unknown_attribution(
    api: Api,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    title: str | None,
    intervening_title: str | None,
    browser_edit: bool,
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        page = (
            await ok(
                client, "create_page", project_id=world.general, title="Plan", markdown="Start."
            )
        ).data["page"]
        page_id = uuid.UUID(page["id"])
        url = f"/pages/{page_id}"
        revisions_url = f"{url}/revisions"
        editor = world.editor.client
        [original] = (await editor.get(revisions_url)).json()
        store_content = pages_service.store_content
        failed = False

        async def fail_once(*args, **kwargs):
            nonlocal failed
            version = await store_content(*args, **kwargs)
            if not failed:
                failed = True
                raise OSError("The room transaction could not commit")
            return version

        monkeypatch.setattr(pages_service, "store_content", fail_once)
        monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 120)
        async with rooms.open(page_id) as room:
            result = await call(
                client,
                "update_page",
                id=page["id"],
                markdown="Agent edit",
                mode="append",
                title=title,
            )
            assert result.is_error
            assert failed
            assert room.dirty
            assert (await editor.get(revisions_url)).json() == [original]
            assert (await editor.get(url)).json()["title"] == "Plan"

            if intervening_title is not None:
                renamed = await world.owner.client.patch(url, json={"title": intervening_title})
                assert renamed.status_code == 200, renamed.text

            if browser_edit:
                document.append_content(room.doc, document.from_text("Browser edit"))
                room.note_editor(world.editor.id)
            await rooms.flush(page_id)

    saved, _ = (await editor.get(revisions_url)).json()
    detail = (await editor.get(f"{revisions_url}/{saved['id']}")).json()
    additions = ["Agent edit", *(["Browser edit"] if browser_edit else [])]
    expected_title = intervening_title or title or "Plan"
    assert saved["agent"] is None
    assert saved["title"] == detail["title"] == expected_title
    assert detail["text"].splitlines() == ["Start.", *additions]
    assert (await editor.get(url)).json()["title"] == expected_title
    for target in [{}, {"to_revision_id": saved["id"]}]:
        comparison = await editor.get(
            f"/pages/{page_id}/revision-comparison",
            params={"from_revision_id": original["id"], **target},
        )
        assert comparison.status_code == 200, comparison.text
        added = [row for row in comparison.json()["rows"] if row["kind"] == "added"]
        assert [row["after"]["text"] for row in added] == additions
        assert all(
            row["author"]["name"] is None and row["author"]["agent"] is None for row in added
        )


@pytest.mark.parametrize("access_change", ["demote_editor", "revoke_token"])
async def test_retry_drops_pending_rename_when_original_credential_loses_write_access(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, access_change: str
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        page = (
            await ok(
                client, "create_page", project_id=world.general, title="Plan", markdown="Start."
            )
        ).data["page"]
        page_id = uuid.UUID(page["id"])
        url = f"/pages/{page_id}"
        owner = world.owner.client
        commit = AsyncSession.commit
        store_content = pages_service.store_content
        failed = False

        async def mark_commit(session, *args, **kwargs):
            version = await store_content(session, *args, **kwargs)
            if kwargs.get("agent_revision") is not None and not failed:
                session.info["fail_first_store"] = True
            return version

        async def fail_first_store(session):
            nonlocal failed
            if session.info.pop("fail_first_store", False):
                await session.rollback()
                failed = True
                raise OSError("The room transaction rolled back")
            await commit(session)

        monkeypatch.setattr(pages_service, "store_content", mark_commit)
        monkeypatch.setattr(AsyncSession, "commit", fail_first_store)
        monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 120)
        async with rooms.open(page_id) as room:
            result = await call(
                client,
                "update_page",
                id=page["id"],
                markdown="Pending edit",
                mode="append",
                title="Pending title",
            )
            assert result.is_error
            assert failed
            assert room.dirty
            assert (await owner.get(url)).json()["title"] == "Plan"

            if access_change == "demote_editor":
                member = await owner.patch(
                    f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
                )
                assert member.status_code == 200, member.text
                assert (await world.editor.client.get(url)).json()["role"] == "viewer"
            else:
                await revoke(token["id"])

            await rooms.flush(page_id)
            assert not room.dirty
            assert (await owner.get(url)).json()["title"] == "Plan"
            saved, original = (await owner.get(f"{url}/revisions")).json()
            assert saved["title"] == original["title"] == "Plan"
            assert saved["agent"] is None
            assert (await owner.get(f"{url}/content")).json()["text"] == "Start.\nPending edit"
            assert not await api.audit(world.owner, world.acme, action="page.rename")


@pytest.mark.parametrize("browser_edit", [False, True])
async def test_retry_only_stores_pending_edits_after_commit_ack_is_lost(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, browser_edit: bool
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        page = (
            await ok(
                client, "create_page", project_id=world.general, title="Plan", markdown="Start."
            )
        ).data["page"]
        page_id = uuid.UUID(page["id"])
        url = f"/pages/{page_id}"
        editor = world.editor.client
        commit = AsyncSession.commit
        store_content = pages_service.store_content
        failed_commit = False

        async def mark_commit(session, *args, **kwargs):
            version = await store_content(session, *args, **kwargs)
            if kwargs.get("agent_revision") is not None and not failed_commit:
                session.info["lose_commit_ack"] = True
            return version

        async def lose_commit_ack(session):
            nonlocal failed_commit
            await commit(session)
            if session.info.pop("lose_commit_ack", False):
                failed_commit = True
                raise OSError("The room lost the commit acknowledgment")

        monkeypatch.setattr(pages_service, "store_content", mark_commit)
        monkeypatch.setattr(AsyncSession, "commit", lose_commit_ack)
        async with rooms.open(page_id) as room:
            await call(
                client,
                "update_page",
                id=page["id"],
                markdown="Agent edit",
                mode="append",
                title="Agent title",
            )
            assert failed_commit
            assert room.dirty
            before = (await editor.get(f"{url}/revisions")).json()
            assert [revision["title"] for revision in before] == ["Agent title", "Plan"]
            renamed = await editor.patch(url, json={"title": "Newer title"})
            assert renamed.status_code == 200, renamed.text
            if browser_edit:
                document.append_content(room.doc, document.from_text("Browser edit"))
                room.note_editor(world.owner.id)
            await rooms.flush(page_id)
            assert not room.dirty
            assert room.version == 2 + browser_edit

        assert (await editor.get(url)).json()["title"] == "Newer title"
        assert (await editor.get(f"{url}/revisions")).json() == before
        content = (await editor.get(f"{url}/content")).json()
        assert content["version"] == 2 + browser_edit
        assert content["text"].splitlines() == [
            "Start.",
            "Agent edit",
            *(["Browser edit"] if browser_edit else []),
        ]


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
