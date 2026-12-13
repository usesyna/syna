"""Calls of one person that run at the same time never wait on each other forever.

A page's room stores its change in a transaction of its own while the call keeps the
token locked in its own: the locks the two transactions take must never cross in a way
the database cannot see.
"""

import asyncio
import contextlib
import uuid
from datetime import datetime

import pytest
from mcp.shared.exceptions import MCPError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.auth.token_locks import lock_tokens_for_change
from syna.auth.token_usage import flush_token_usage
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


async def test_a_burst_with_one_token_finishes_and_flushes_while_a_write_holds_it(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = await create_channel(world.editor, world.general, "here")
    there = await create_channel(world.editor, world.general, "there")
    rest, created = await api.token(world.editor, include_conversations=True)
    token_id = uuid.UUID(created["id"])
    post_message = messages.post_message
    locked = asyncio.Event()
    release = asyncio.Event()

    async def hold_first_write(*args, **kwargs):
        if kwargs["body"] == "one":
            locked.set()
            await release.wait()
        return await post_message(*args, **kwargs)

    monkeypatch.setattr(messages, "post_message", hold_first_write)
    burst = 24

    async with (
        connect(created["token"]) as client,
        asyncio.timeout(15),
        asyncio.TaskGroup() as writing,
    ):
        writing.create_task(ok(client, "post_message", conversation_id=here["id"], text="one"))
        await locked.wait()
        async with asyncio.TaskGroup() as concurrent:
            for _ in range(burst):
                concurrent.create_task(ok(client, "list_workspaces"))
            concurrent.create_task(
                ok(client, "post_message", conversation_id=there["id"], text="two")
            )
            me = concurrent.create_task(rest.get("/auth/me"))
        assert me.result().status_code == 200
        await flush_token_usage()
        counted = await db.scalar(
            select(PersonalAccessToken.mcp_calls).where(PersonalAccessToken.id == token_id)
        )
        assert counted == burst + 1
        release.set()

    assert await _posts(world, here, there) == 2
    await flush_token_usage()
    counted = await db.scalar(
        select(PersonalAccessToken.mcp_calls).where(PersonalAccessToken.id == token_id)
    )
    assert counted == burst + 2


async def _in_flight(client, **arguments) -> None:
    with contextlib.suppress(MCPError):
        await call(client, "post_message", **arguments)


@pytest.mark.parametrize("change", ["revoke", "deactivate", "suspend", "remove"])
async def test_revocation_completes_during_a_continuous_write_burst(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    held = await create_channel(world.editor, world.general, "held")
    burst = await create_channel(world.editor, world.general, "burst")
    _, created = await api.token(world.editor, workspace_id=world.acme, include_conversations=True)
    token_id = created["id"]
    post_message = messages.post_message
    locked, release, revoked = asyncio.Event(), asyncio.Event(), asyncio.Event()
    replies: asyncio.Queue[str] = asyncio.Queue()

    async def hold_first_write(*args, **kwargs):
        if kwargs["body"] == "in flight":
            locked.set()
            await release.wait()
        return await post_message(*args, **kwargs)

    async def revoke_token() -> None:
        member_url = f"/workspaces/{world.acme}/members/{world.editor.id}"
        if change == "revoke":
            response = await world.editor.client.delete(f"/auth/tokens/{token_id}")
        elif change == "deactivate":
            response = await world.owner.client.patch(
                f"/instance/users/{world.editor.id}", json={"is_active": False}
            )
        elif change == "suspend":
            response = await world.owner.client.patch(member_url, json={"status": "suspended"})
        else:
            response = await world.owner.client.delete(member_url)
        assert response.is_success, response.text
        revoked.set()

    async def write_repeatedly(client) -> None:
        while not revoked.is_set():
            try:
                result = await call(
                    client, "post_message", conversation_id=burst["id"], text="burst"
                )
            except MCPError:
                return
            assert result.error is not None
            replies.put_nowait(result.error["code"])

    monkeypatch.setattr(messages, "post_message", hold_first_write)
    async with connect(created["token"]) as client, asyncio.timeout(30):
        async with asyncio.TaskGroup() as tasks:
            # The write lands; the client's own follow-up request may meet the revoked token.
            tasks.create_task(_in_flight(client, conversation_id=held["id"], text="in flight"))
            await locked.wait()
            changing = tasks.create_task(revoke_token())
            await wait_until_blocked(changing)
            for _ in range(4):
                tasks.create_task(write_repeatedly(client))
            async with asyncio.timeout(15):
                assert [await replies.get() for _ in range(4)] == ["server.busy"] * 4
                release.set()
                await changing

        with pytest.raises(MCPError):
            await call(client, "post_message", conversation_id=burst["id"], text="after revocation")
    assert await _posts(world, held, burst) == 1


@pytest.mark.parametrize("change", ["revoke", "restrict"])
async def test_an_access_change_waits_for_a_write_that_holds_the_token(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    channel = await create_channel(world.editor, world.general, "here")
    _, created = await api.token(world.editor, include_conversations=True)
    token_id = uuid.UUID(created["id"])
    post_message = messages.post_message
    locked = asyncio.Event()
    release = asyncio.Event()

    async def hold_write(*args, **kwargs):
        locked.set()
        await release.wait()
        return await post_message(*args, **kwargs)

    async def change_access() -> None:
        if change == "revoke":
            response = await world.editor.client.delete(f"/auth/tokens/{token_id}")
            assert response.status_code == 204, response.text
        else:
            async with SessionLocal.begin() as session:
                tokens = await lock_tokens_for_change(
                    session, select(PersonalAccessToken).where(PersonalAccessToken.id == token_id)
                )
                tokens.one().include_conversations = False

    monkeypatch.setattr(messages, "post_message", hold_write)
    async with connect(created["token"]) as client:
        # The client checks a result against the tool list it fetches on first use: fetched
        # now, the write's result needs no request that could meet the changed token.
        await client.list_tools()
        async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
            tasks.create_task(ok(client, "post_message", conversation_id=channel["id"], text="one"))
            await locked.wait()
            changing = tasks.create_task(change_access())
            await wait_until_blocked(changing)
            assert not changing.done()
            release.set()

        if change == "revoke":
            with pytest.raises(MCPError):
                await call(client, "post_message", conversation_id=channel["id"], text="two")
        else:
            refused = await call(client, "post_message", conversation_id=channel["id"], text="two")
            assert refused.error["code"] == "tool.not_found"
    assert await _posts(world, channel) == 1
