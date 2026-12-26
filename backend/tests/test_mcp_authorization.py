"""A tool call answers and writes only while it is still allowed to.

A call is authorised when its request arrives, then runs for a while: it waits
for a room or a lock, assembles a result. Whatever changed meanwhile (the token,
the person's membership, clearance or projects, the level of what was read)
stops it: nothing is written, stored, broadcast or returned.
"""

import asyncio
import dataclasses
import re
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from fastapi import HTTPException
from mcp.shared.exceptions import MCPError
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.auth.models import PersonalAccessToken, User, UserSession
from syna.auth.principal import (
    SESSION_COOKIE,
    Principal,
    principal_from_session_token,
    principal_of_token,
)
from syna.auth.token_locks import lock_tokens_for_change
from syna.config import get_settings
from syna.db import SessionLocal
from syna.mcp import tools
from syna.mcp.invoke import invoke
from syna.memory.models import MemoryItem
from syna.messaging.models import Conversation, Message
from syna.messaging.tasks import sync_memory
from syna.pages import document
from syna.pages.models import Page
from syna.pages.realtime import RoomManager, rooms
from syna.storage.models import Attachment
from syna.workspaces.models import WorkspaceMember

from .conftest import Actor, Api, World, wait_until_blocked
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok
from .messaging import create_channel, post
from .search_support import note, run_jobs
from .test_database_permissions import storage_dir  # noqa: F401
from .test_mcp_conversations import revoke
from .test_pages_realtime import Collaborator, Server, eventually, server  # noqa: F401
from .test_whiteboards_nesting import board

SECRET = "Kestrel"


async def _page(api: Api, world: World, level_rank: int = 10) -> dict:
    _, created = await api.token(world.owner)
    async with connect(created["token"]) as client:
        return (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title=f"{SECRET} plan",
                level_rank=level_rank,
                markdown=f"The {SECRET} plan.",
            )
        ).data["page"]


async def _set(model: type, where: object, **values: object) -> None:
    """Change a row from another transaction, as someone else would meanwhile."""
    async with SessionLocal() as other:
        if model is PersonalAccessToken:
            await lock_tokens_for_change(other, select(PersonalAccessToken.id).where(where))
        await other.execute(update(model).where(where).values(**values))
        await other.commit()


def _changes(world: World, page: dict, token_id: str) -> dict[str, Callable[[], Awaitable[None]]]:
    """What can happen to the editor's access while a call of theirs runs."""

    async def suspended() -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
        )
        assert response.status_code == 200, response.text

    async def clearance_lowered() -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
        )
        assert response.status_code == 200, response.text

    async def token_narrowed() -> None:
        await _set(
            PersonalAccessToken,
            PersonalAccessToken.id == uuid.UUID(token_id),
            max_level_rank=0,
        )

    async def page_raised() -> None:
        await _set(Page, Page.id == uuid.UUID(page["id"]), level_rank=30)

    return {
        "suspended": suspended,
        "clearance_lowered": clearance_lowered,
        "token_narrowed": token_narrowed,
        "page_raised": page_raised,
    }


REFUSALS = {
    "suspended": "auth.token_revoked",
    "clearance_lowered": "auth.token_revoked",
    "token_narrowed": "auth.token_revoked",
    "page_raised": "page.not_found",
}


@pytest.mark.parametrize("change", list(REFUSALS))
async def test_a_read_returns_nothing_once_access_changed_while_it_ran(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """The editor's token reaches all their workspaces: losing Acme leaves it valid, and
    what get_page assembled from Acme must not leave."""
    page = await _page(api, world)
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["get_page"]
    happen = _changes(world, page, created["id"])[change]

    async def then_changed(call, args):
        outcome = await spec.handler(call, args)
        await happen()
        return outcome

    monkeypatch.setitem(tools.TOOLS, "get_page", dataclasses.replace(spec, handler=then_changed))
    async with connect(created["token"]) as client:
        late = await call(client, "get_page", id=page["id"])

    assert late.error["code"] == REFUSALS[change]
    assert SECRET not in late.dump()


@pytest.mark.parametrize(
    "raised", [{"clearance_rank": 20}, {"role": "admin"}, {"role": "admin", "clearance_rank": 20}]
)
async def test_a_read_answers_when_access_was_raised_while_it_ran(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, raised: dict
) -> None:
    """Only a loss of access stops a call: a person promoted or cleared higher meanwhile
    still reads what they were allowed when the call started."""
    page = await _page(api, world)
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["get_page"]

    async def then_raised(call, args):
        outcome = await spec.handler(call, args)
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json=raised
        )
        assert response.status_code == 200, response.text
        return outcome

    monkeypatch.setitem(tools.TOOLS, "get_page", dataclasses.replace(spec, handler=then_raised))
    async with connect(created["token"]) as client:
        result = await ok(client, "get_page", id=page["id"])
    assert SECRET in result.text


@pytest.mark.parametrize("change", list(REFUSALS))
async def test_a_write_waiting_for_its_room_stores_nothing_once_access_changed(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """update_page passes its checks, then waits for the page's room: the room stores
    the change in a transaction of its own, so the call is checked again inside it."""
    from syna.pages import service as pages_service

    page = await _page(api, world)
    _, created = await api.token(world.editor)
    happen = _changes(world, page, created["id"])[change]
    lock = pages_service.lock_for_content

    async def changed_meanwhile(*args, **kwargs):
        found = await lock(*args, **kwargs)
        await happen()
        return found

    monkeypatch.setattr(pages_service, "lock_for_content", changed_meanwhile)
    async with connect(created["token"]) as client:
        late = await call(client, "update_page", id=page["id"], markdown="Late", mode="append")

    assert late.error["code"] == REFUSALS[change]
    assert SECRET not in late.dump()
    await rooms.flush(uuid.UUID(page["id"]))
    text, version = (
        await db.execute(
            select(Page.content_text, Page.version).where(Page.id == uuid.UUID(page["id"]))
        )
    ).one()
    assert (text, version) == (f"The {SECRET} plan.", page["version"])


# --- Every response passes the check -------------------------------------------


class _NoArguments(tools.Arguments):
    pass


async def _clearance(world: World, rank: int) -> None:
    await _set(
        WorkspaceMember,
        (WorkspaceMember.user_id == world.editor.id)
        & (WorkspaceMember.workspace_id == uuid.UUID(world.acme)),
        clearance_rank=rank,
        given_clearance_rank=rank,
    )


async def test_no_tool_and_no_resource_answers_once_access_changed(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever a tool is (a read, a write, a dry run of one, a conversation tool) and
    however it reaches its result, the result leaves the server only after the check:
    each tool of the catalogue answers here with content it read, after its person's
    clearance went down; so does each kind of resource."""
    _, created = await api.token(world.editor, include_conversations=True)

    def answering(name: str) -> tools.Handler:
        async def handler(call: tools.Call, args: tools.Arguments) -> tools.Outcome:
            await _clearance(world, 0)
            return tools.Outcome({"secret": SECRET}, f"{name}: {SECRET}")

        return handler

    catalogue = dict(tools.TOOLS)
    monkeypatch.setattr(get_settings(), "mcp_rate_limit_per_minute", len(catalogue) + 10)
    assert len(catalogue) >= 71
    for name, spec in catalogue.items():
        monkeypatch.setitem(
            tools.TOOLS,
            name,
            dataclasses.replace(spec, arguments=_NoArguments, handler=answering(name)),
        )
    monkeypatch.setattr(tools, "get_page", answering("page"))
    monkeypatch.setattr(tools, "get_memory_item", answering("memory"))

    refused: dict[str, str] = {}
    async with connect(created["token"]) as client:
        listed = {listed.name for listed in (await client.list_tools()).tools}
        assert listed == set(catalogue) - tools.ASSISTANT_ONLY
        for name in sorted(listed):
            await _clearance(world, 10)
            result = await call(client, name)
            assert SECRET not in result.dump(), name
            refused[name] = result.error["code"]
        for uri in (f"syna://page/{uuid.uuid4()}", f"syna://memory/{uuid.uuid4()}"):
            await _clearance(world, 10)
            with pytest.raises(MCPError) as raised:
                await client.read_resource(uri)
            assert SECRET not in str(raised.value)
    assert set(refused.values()) == {"auth.token_revoked"}, refused
    principal = await _session_of(world.editor)
    actor = tools.AssistantActor(uuid.uuid4(), uuid.uuid4())
    for name in sorted(tools.ASSISTANT_ONLY):
        await _clearance(world, 10)
        result = await invoke(principal, actor, name, {})
        assert result.outcome is None
        assert result.code == "auth.session_revoked", name


async def test_a_resource_read_returns_nothing_to_a_token_revoked_while_it_ran(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading a page waits for its room to store what people have open: a token
    revoked meanwhile gets nothing."""
    page = await _page(api, world, level_rank=0)
    _, created = await api.token(world.editor)
    flush = rooms.flush

    async def revoked_meanwhile(page_id: uuid.UUID) -> None:
        await flush(page_id)
        await revoke(created["id"])

    monkeypatch.setattr(tools.rooms, "flush", revoked_meanwhile)
    async with connect(created["token"]) as client:
        with pytest.raises(MCPError) as raised:
            await client.read_resource(f"syna://page/{page['id']}")
    assert SECRET not in str(raised.value)


# --- Time ------------------------------------------------------------------------


async def _expire_now(token_id: str) -> None:
    """The token reaches its expiry now, by the clock: later than the call's transaction began."""
    await _set(
        PersonalAccessToken,
        PersonalAccessToken.id == uuid.UUID(token_id),
        expires_at=func.clock_timestamp(),
    )


async def test_a_token_expiring_while_a_read_runs_gets_nothing(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The transaction of the call began before the expiry: the clock, not that start,
    tells whether the token still authenticates."""
    page = await _page(api, world, level_rank=0)
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["get_page"]

    async def then_expired(call, args):
        outcome = await spec.handler(call, args)
        await _expire_now(created["id"])
        return outcome

    monkeypatch.setitem(tools.TOOLS, "get_page", dataclasses.replace(spec, handler=then_expired))
    async with connect(created["token"]) as client:
        # The client knows the tools before the token goes.
        await client.list_tools()
        late = await call(client, "get_page", id=page["id"])

    assert late.error["code"] == "auth.token_revoked"
    assert SECRET not in late.dump()


async def test_a_token_expiring_while_a_write_waits_for_its_room_stores_nothing(
    api: Api, world: World, db: AsyncSession
) -> None:
    """Someone's edits hold the page's room while the agent's write waits for it; the
    token expires during the wait: the write is checked again once it has the room."""
    page = await _page(api, world, level_rank=0)
    page_id = uuid.UUID(page["id"])
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        await client.list_tools()
        async with rooms.open(page_id) as room, room.lock:
            write = asyncio.create_task(
                call(client, "update_page", id=page["id"], markdown="Late", mode="append")
            )
            for _ in range(500):
                if write.done() or room.lock._waiters:
                    break
                await asyncio.sleep(0.01)
            assert not write.done()
            await _expire_now(created["id"])
        late = await write

    assert late.error["code"] == "auth.token_revoked"
    await rooms.flush(page_id)
    text, version = (
        await db.execute(select(Page.content_text, Page.version).where(Page.id == page_id))
    ).one()
    assert (text, version) == (f"The {SECRET} plan.", page["version"])


@pytest.mark.parametrize("kind", ["page", "whiteboard"])
async def test_a_room_edit_is_audited_with_it_and_reported_once_stored(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The room stores an agent's edit in a transaction of its own and sends it to the
    people who have the page or board open: its ``mcp.write`` entry is committed in that
    same transaction, and once it is, the call says it happened, whatever comes after.
    Here the page or board is raised above the caller while the edit is announced to the
    other processes: the answer says what was changed, by id and version, and nothing of
    what is now out of reach."""
    from syna.pages import realtime
    from syna.whiteboards.models import Whiteboard

    if kind == "page":
        target = await _page(api, world, level_rank=0)
        model: type = Page
        tool, arguments = "update_page", {"id": target["id"], "markdown": "Late", "mode": "append"}
    else:
        target = await board(world.editor, world.general, f"{SECRET} board")
        model = Whiteboard
        tool = "add_whiteboard_elements"
        arguments = {
            "whiteboard_id": target["id"],
            "elements": [{"kind": "rectangle", "x": 0, "y": 0, "text": "Late"}],
        }
    _, created = await api.token(world.editor)
    announce = realtime.announce_stored

    async def raised_meanwhile(target_id: uuid.UUID) -> None:
        await _set(model, model.id == target_id, level_rank=30)
        await announce(target_id)

    monkeypatch.setattr(realtime, "announce_stored", raised_meanwhile)
    async with connect(created["token"]) as client:
        await client.list_tools()
        result = await ok(client, tool, **arguments)

    assert SECRET not in result.dump()
    assert result.data[kind]["id"] == target["id"]
    audited = (
        await db.scalars(
            select(AuditEvent.target_id).where(
                AuditEvent.action == "mcp.write",
                AuditEvent.details["token_id"].astext == created["id"],
            )
        )
    ).all()
    assert audited == [target["id"]]
    if kind == "page":
        await rooms.flush(uuid.UUID(target["id"]))
        stored = await db.scalar(
            select(Page.content_text).where(Page.id == uuid.UUID(target["id"]))
        )
        assert stored.endswith("Late")


@pytest.mark.parametrize("kind", ["page", "whiteboard"])
async def test_a_room_edit_whose_announcement_fails_is_still_reported_as_made(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The edit and its ``mcp.write`` entry are committed by the room before the other
    processes are told: when telling them fails, the edit still happened, and the call
    says so by id and version instead of answering that the server failed."""
    from syna.pages import realtime

    if kind == "page":
        target = await _page(api, world, level_rank=0)
        tool, arguments = "update_page", {"id": target["id"], "markdown": "Late", "mode": "append"}
    else:
        target = await board(world.editor, world.general, "Plans")
        tool = "add_whiteboard_elements"
        arguments = {
            "whiteboard_id": target["id"],
            "elements": [{"kind": "rectangle", "x": 0, "y": 0, "text": "Late"}],
        }
    _, created = await api.token(world.editor)

    async def unreachable(target_id: uuid.UUID) -> None:
        raise ConnectionError("the other processes cannot be told")

    monkeypatch.setattr(realtime, "announce_stored", unreachable)
    async with connect(created["token"]) as client:
        await client.list_tools()
        result = await ok(client, tool, **arguments)

    assert result.data[kind]["id"] == target["id"]
    assert result.data[kind]["version"] >= 1
    audited = (
        await db.scalars(
            select(AuditEvent.target_id).where(
                AuditEvent.action == "mcp.write",
                AuditEvent.details["token_id"].astext == created["id"],
            )
        )
    ).all()
    assert audited == [target["id"]]


@pytest.mark.parametrize("kind", ["page", "whiteboard"])
@pytest.mark.parametrize("failure", ["audit", "commit", "after_commit"])
async def test_a_room_edit_whose_transaction_fails_once_is_stored_with_its_entry_once(
    api: Api,
    world: World,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    failure: str,
) -> None:
    """The transaction that stores an agent's edit with its ``mcp.write`` entry fails once:
    at the entry, at the commit, or after a commit that did happen. The edit is still in
    the room and is stored later: with its entry, exactly once."""
    from syna.whiteboards.models import Whiteboard

    if kind == "page":
        target = await _page(api, world, level_rank=0)
        model: type = Page
        tool, arguments = "update_page", {"id": target["id"], "markdown": "Late", "mode": "append"}
    else:
        target = await board(world.editor, world.general, "Plans")
        model = Whiteboard
        tool = "add_whiteboard_elements"
        arguments = {
            "whiteboard_id": target["id"],
            "elements": [{"kind": "rectangle", "x": 0, "y": 0, "text": "Late"}],
        }
    _, created = await api.token(world.editor)
    entry = tools._audit_entry
    failed: list[bool] = []

    async def failing_once(call, session, **fields):
        if failed:
            return await entry(call, session, **fields)
        failed.append(True)
        lost = OperationalError("COMMIT", {}, Exception("connection lost"))
        if failure == "audit":
            raise lost
        await entry(call, session, **fields)

        def fail(_: object) -> None:
            raise lost

        moment = "before_commit" if failure == "commit" else "after_commit"
        event.listen(session.sync_session, moment, fail, once=True)

    monkeypatch.setattr(tools, "_audit_entry", failing_once)
    async with connect(created["token"]) as client:
        await client.list_tools()
        await call(client, tool, **arguments)

    assert failed
    stored = await db.scalar(select(model.content_text).where(model.id == uuid.UUID(target["id"])))
    audited = (
        await db.scalars(
            select(AuditEvent.target_id).where(
                AuditEvent.action == "mcp.write",
                AuditEvent.details["token_id"].astext == created["id"],
            )
        )
    ).all()
    assert "Late" in stored
    assert audited == [target["id"]]


@pytest.mark.parametrize("change", ["suspended", "revoked"])
async def test_a_write_that_waited_and_merged_another_process_is_still_checked(
    api: Api,
    world: World,
    db: AsyncSession,
    server: Server,  # noqa: F811
    change: str,
) -> None:
    """The order inside the room: the wait, the merge of what another API process stored,
    the version, the check of the call, and only then the change. A person suspended (or a
    token revoked) during the wait stores and broadcasts nothing of the call, while what
    the other process stored reaches the people who have the page open."""
    page = await _page(api, world)
    page_id = uuid.UUID(page["id"])
    _, created = await api.token(world.editor)
    reader = await Collaborator.join(server, world.admin, page)
    await reader.synced.wait()

    def elsewhere(doc) -> bool:
        document.append_content(doc, document.from_text("Elsewhere"))
        return True

    async def happen() -> None:
        if change == "revoked":
            await revoke(created["id"])
        else:
            await _changes(world, page, created["id"])["suspended"]()

    async with connect(created["token"]) as client:
        await client.list_tools()
        async with rooms.open(page_id) as room, room.lock:
            write = asyncio.create_task(
                call(client, "update_page", id=page["id"], markdown="Late", mode="append")
            )
            for _ in range(500):
                if write.done() or room.lock._waiters:
                    break
                await asyncio.sleep(0.01)
            assert not write.done()
            await RoomManager().write(page_id, elsewhere)
            await happen()
        late = await write

    assert late.error["code"] == "auth.token_revoked"
    await eventually(lambda: "Elsewhere" in reader.text)
    await reader.delivered()
    assert "Late" not in reader.text
    await reader.leave()
    await rooms.flush(page_id)
    text, version = (
        await db.execute(select(Page.content_text, Page.version).where(Page.id == page_id))
    ).one()
    assert (text.split("\n"), version) == (
        [f"The {SECRET} plan.", "Elsewhere"],
        page["version"] + 1,
    )


async def test_a_call_and_a_member_removal_take_their_locks_in_one_order(
    api: Api, world: World
) -> None:
    """Removing a member locks the membership, then the private channels of the workspace;
    an agent's post takes the person's membership first too, then its channel. So the post
    waits for the removal instead of crossing it, and finds the person gone: nothing is
    posted, and the removal is never the one the database ends."""
    channel = await create_channel(world.editor, world.general, "core", is_private=True)
    _, created = await api.token(world.editor, include_conversations=True)
    async with connect(created["token"]) as client:
        await client.list_tools()
        async with SessionLocal() as holder:
            # The post is the one to detect a crossing, if there were one.
            await holder.execute(text("SET LOCAL deadlock_timeout = '10s'"))
            await holder.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                    WorkspaceMember.user_id == world.editor.id,
                )
            )
            posting = asyncio.create_task(
                call(client, "post_message", conversation_id=channel["id"], text="hello")
            )
            await wait_until_blocked(posting)
            assert not posting.done()
            await holder.execute(
                select(Conversation.id)
                .where(Conversation.id == uuid.UUID(channel["id"]))
                .with_for_update(key_share=True)
            )
            await holder.commit()
        late = await posting

    assert late.error["code"] == "auth.token_revoked"
    async with SessionLocal() as session:
        posted = await session.scalar(
            select(func.count(Message.id)).where(
                Message.conversation_id == uuid.UUID(channel["id"]),
                Message.author_id == world.editor.id,
            )
        )
    assert posted == 0


@pytest.mark.parametrize(
    ("name", "refusal"),
    [("search", "memory_item.not_found"), ("query_database", "database.not_found")],
)
async def test_hits_and_rows_returned_without_loading_them_are_followed_too(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, name: str, refusal: str
) -> None:
    """A search hit and a row of a query are read as plain values, not as objects the
    session loads: they are followed with what was read, so one raised above the reader
    before the answer leaves stops the answer like anything else the call read."""
    await _page(api, world)
    database = await create_database(world.owner, world.general, f"{SECRET} base", level_rank=10)
    await create_row(world.owner, database, f"{SECRET} row")
    await run_jobs()
    arguments = {"query": SECRET} if name == "search" else {"database_id": database["id"]}
    _, created = await api.token(world.editor)
    spec = tools.TOOLS[name]

    async def then_raised(call, args):
        outcome = await spec.handler(call, args)
        assert SECRET in outcome.text
        async with SessionLocal() as other:
            # Everything but the database itself: its rows, and the items a search finds.
            await other.execute(
                update(Page).where(Page.id != uuid.UUID(database["id"])).values(level_rank=30)
            )
            await other.execute(update(MemoryItem).values(level_rank=30))
            await other.commit()
        return outcome

    monkeypatch.setitem(tools.TOOLS, name, dataclasses.replace(spec, handler=then_raised))
    async with connect(created["token"]) as client:
        late = await call(client, name, **arguments)

    assert late.error["code"] == refusal
    assert SECRET not in late.dump()


async def test_a_refusal_quoting_stored_text_leaves_only_while_its_content_is_readable(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal may quote what is stored (here the name of a property): it passes the
    whole check, the content the call loaded included, after its rollback. A database
    raised above the caller while the refusal is made answers like one that does not
    exist."""
    database = await create_database(world.owner, world.general, "Plans", level_rank=10)
    prop = await add_property(world.owner, database, f"{SECRET} notes", "text")
    await create_row(world.owner, database, "One")
    _, created = await api.token(world.editor)
    arguments = {"database_id": database["id"], "calculations": {prop["id"]: "sum"}}
    async with connect(created["token"]) as client:
        refused = await call(client, "calculate_database", **arguments)
    assert SECRET in refused.dump(), refused.text
    spec = tools.TOOLS["calculate_database"]

    async def then_raised(call, args):
        try:
            return await spec.handler(call, args)
        finally:
            await _set(Page, Page.id == uuid.UUID(database["id"]), level_rank=30)

    monkeypatch.setitem(
        tools.TOOLS, "calculate_database", dataclasses.replace(spec, handler=then_raised)
    )
    async with connect(created["token"]) as client:
        late = await call(client, "calculate_database", **arguments)

    assert late.error["code"] == "database.not_found"
    assert SECRET not in late.dump()


async def test_content_loaded_before_a_statement_changed_its_table_is_still_compared(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trashing rows changes the table of pages with one statement: the database the call
    loaded from that table is still compared, so one raised above the caller before the
    answer leaves stops it like anything else the call read."""
    database = await create_database(world.owner, world.general, f"{SECRET} base", level_rank=10)
    row = await create_row(world.owner, database, "One")
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["trash_rows"]

    async def then_raised(call, args):
        outcome = await spec.handler(call, args)
        await asyncio.wait_for(
            _set(Page, Page.id == uuid.UUID(database["id"]), level_rank=30), timeout=10
        )
        return outcome

    monkeypatch.setitem(tools.TOOLS, "trash_rows", dataclasses.replace(spec, handler=then_raised))
    async with connect(created["token"]) as client:
        late = await call(client, "trash_rows", database_id=database["id"], row_ids=[row["id"]])

    assert late.error["code"] == "database_row.not_found"
    assert SECRET not in late.dump()


async def _made_private(world: World, channel: dict, note: dict) -> None:
    response = await world.editor.client.patch(
        f"/conversations/{channel['id']}", json={"is_private": True}
    )
    assert response.status_code == 200, response.text


async def _trashed(world: World, channel: dict, note: dict) -> None:
    await _set(
        MemoryItem,
        MemoryItem.id == uuid.UUID(note["id"]),
        trashed_at=func.now(),
        trash_reason="user",
    )


async def _held_for_review(world: World, channel: dict, note: dict) -> None:
    await _set(
        MemoryItem,
        MemoryItem.id == uuid.UUID(note["id"]),
        kind="fact",
        origin="auto",
        review_status="pending",
    )


@pytest.mark.parametrize("change", [_made_private, _trashed, _held_for_review])
async def test_search_hits_pass_the_readers_current_visibility_before_they_leave(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, change
) -> None:
    """Hits are read as plain values: right before the answer leaves, the reader's access
    as it is now is applied to them again, every part of it (a public channel made
    private, an item trashed, a fact held for review), not only project and level."""
    channel = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    await post(world.editor, channel, f"the {SECRET} waits")
    await sync_memory.func(conversation_id=channel["id"])
    _, owner_token = await api.token(world.owner)
    async with connect(owner_token["token"]) as client:
        note = (
            await ok(
                client,
                "create_note",
                project_id=world.general,
                title=f"{SECRET} note",
                text=f"The {SECRET} note.",
                level_rank=0,
            )
        ).data["item"]
    await run_jobs()
    _, created = await api.token(world.viewer, include_conversations=True)
    async with connect(created["token"]) as client:
        found = await ok(client, "search", query=SECRET)
    titles = " ".join(hit["title"] or "" for hit in found.data["hits"])
    assert "Launch" in titles, titles
    assert f"{SECRET} note" in titles, titles
    spec = tools.TOOLS["search"]

    async def then_changed(call, args):
        outcome = await spec.handler(call, args)
        await change(world, channel, note)
        return outcome

    monkeypatch.setitem(tools.TOOLS, "search", dataclasses.replace(spec, handler=then_changed))
    async with connect(created["token"]) as client:
        late = await call(client, "search", query=SECRET)

    assert late.error["code"] == "memory_item.not_found"
    assert SECRET not in late.dump()


async def test_message_hits_pass_the_readers_current_access_before_they_leave(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A public channel the reader never joined, made private while their search runs:
    its messages do not leave."""
    channel = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    await post(world.editor, channel, f"the {SECRET} waits")
    _, created = await api.token(world.viewer, include_conversations=True)
    spec = tools.TOOLS["search_messages"]

    async def then_private(call, args):
        outcome = await spec.handler(call, args)
        assert SECRET in outcome.text
        await _made_private(world, channel, {})
        return outcome

    monkeypatch.setitem(
        tools.TOOLS, "search_messages", dataclasses.replace(spec, handler=then_private)
    )
    async with connect(created["token"]) as client:
        late = await call(client, "search_messages", query=SECRET)

    assert late.error["code"] == "conversation.not_found"
    assert SECRET not in late.dump()


async def _numbers(world: World) -> dict:
    """A database of amounts, and one that relates to it with a rollup of them."""
    amounts = await create_database(world.owner, world.general, "Amounts", level_rank=10)
    amount = await add_property(world.owner, amounts, "Amount", "number")
    small = await create_row(world.owner, amounts, "Small", values={amount["id"]: 5})
    large = await create_row(world.owner, amounts, "Large", values={amount["id"]: 700})
    plans = await create_database(world.owner, world.general, "Plans", level_rank=10)
    relation = await add_property(
        world.owner, plans, "Amounts", "relation", database_id=amounts["id"]
    )
    spent = await add_property(
        world.owner,
        plans,
        "Spent",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=amount["id"],
        function="sum",
    )
    plan = await create_row(
        world.owner, plans, "Plan", values={relation["id"]: [small["id"], large["id"]]}
    )
    return {
        "amounts": amounts,
        "amount": amount,
        "large": large,
        "plans": plans,
        "spent": spent,
        "plan": plan,
    }


@pytest.mark.parametrize("name", ["calculate_database", "query_database", "get_row"])
async def test_what_a_database_answer_is_computed_from_is_checked_before_it_leaves(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A sum, a total or a rollup is computed from rows the answer does not show: one of
    them raised above the caller before the answer leaves makes the call answer
    ``server.busy``, and the same call made again computes under the new access."""
    made = await _numbers(world)
    arguments = {
        "calculate_database": {
            "database_id": made["amounts"]["id"],
            "calculations": {made["amount"]["id"]: "sum"},
        },
        # The large amount is not among the rows returned: only the total counts it.
        "query_database": {
            "database_id": made["amounts"]["id"],
            "sorts": [{"property": made["amount"]["id"], "direction": "ascending"}],
            "limit": 1,
        },
        "get_row": {"row_id": made["plan"]["id"]},
    }[name]
    _, created = await api.token(world.editor)
    spec = tools.TOOLS[name]

    async def then_raised(call, args):
        outcome = await spec.handler(call, args)
        assert "705" in outcome.text or "2 matching" in outcome.text, outcome.text
        await _set(Page, Page.id == uuid.UUID(made["large"]["id"]), level_rank=30)
        return outcome

    monkeypatch.setitem(tools.TOOLS, name, dataclasses.replace(spec, handler=then_raised))
    async with connect(created["token"]) as client:
        late = await call(client, name, **arguments)
    assert late.error["code"] == "server.busy", late.text
    assert not re.search(r"\b705\b", late.dump())

    monkeypatch.setitem(tools.TOOLS, name, spec)
    async with connect(created["token"]) as client:
        again = await ok(client, name, **arguments)
    assert not re.search(r"\b705\b", again.dump())
    assert "2 matching" not in again.text


async def test_a_file_named_in_a_row_is_checked_before_the_row_leaves(
    api: Api,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    storage_dir: Path,  # noqa: F811
) -> None:
    """A files value names attachments, which have a level of their own: one raised above
    the caller before the row leaves stops the answer."""
    response = await world.owner.client.post(
        f"/projects/{world.general}/attachments",
        files={"file": (f"{SECRET}.txt", b"data", "text/plain")},
        data={"level_rank": "10"},
    )
    assert response.status_code == 201, response.text
    attachment = response.json()["id"]
    database = await create_database(world.owner, world.general, "Docs", level_rank=10)
    files = await add_property(world.owner, database, "Files", "files")
    row = await create_row(world.owner, database, "Docs", values={files["id"]: [attachment]})
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["get_row"]

    async def then_raised(call, args):
        outcome = await spec.handler(call, args)
        assert SECRET in outcome.text
        await _set(Attachment, Attachment.id == uuid.UUID(attachment), level_rank=30)
        return outcome

    monkeypatch.setitem(tools.TOOLS, "get_row", dataclasses.replace(spec, handler=then_raised))
    async with connect(created["token"]) as client:
        late = await call(client, "get_row", row_id=row["id"])

    assert late.error["code"] == "database_row.not_found"
    assert SECRET not in late.dump()


@pytest.mark.parametrize("name", ["query_database", "get_row"])
async def test_a_file_a_rollup_names_is_checked_before_the_answer_leaves(
    api: Api,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    storage_dir: Path,  # noqa: F811
    name: str,
) -> None:
    """A rollup can show the names of the files of related rows: one trashed before the
    answer leaves makes the call answer ``server.busy``, and the same call made again
    computes without it."""
    response = await world.owner.client.post(
        f"/projects/{world.general}/attachments",
        files={"file": (f"{SECRET}.txt", b"data", "text/plain")},
        data={"level_rank": "10"},
    )
    assert response.status_code == 201, response.text
    attachment = response.json()["id"]
    contracts = await create_database(world.owner, world.general, "Contracts", level_rank=10)
    files = await add_property(world.owner, contracts, "Files", "files")
    signed = await create_row(world.owner, contracts, "Signed", values={files["id"]: [attachment]})
    plans = await create_database(world.owner, world.general, "Plans", level_rank=10)
    relation = await add_property(
        world.owner, plans, "Contracts", "relation", database_id=contracts["id"]
    )
    await add_property(
        world.owner,
        plans,
        "Documents",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=files["id"],
        function="show_original",
    )
    plan = await create_row(world.owner, plans, "Plan", values={relation["id"]: [signed["id"]]})
    arguments = {
        "query_database": {"database_id": plans["id"]},
        "get_row": {"row_id": plan["id"]},
    }[name]
    _, created = await api.token(world.editor)
    spec = tools.TOOLS[name]

    async def then_trashed(call, args):
        outcome = await spec.handler(call, args)
        assert SECRET in outcome.text, outcome.text
        await _set(Attachment, Attachment.id == uuid.UUID(attachment), trashed_at=func.now())
        return outcome

    monkeypatch.setitem(tools.TOOLS, name, dataclasses.replace(spec, handler=then_trashed))
    async with connect(created["token"]) as client:
        late = await call(client, name, **arguments)
    assert late.error["code"] == "server.busy", late.text
    assert SECRET not in late.dump()

    monkeypatch.setitem(tools.TOOLS, name, spec)
    async with connect(created["token"]) as client:
        again = await ok(client, name, **arguments)
    assert SECRET not in again.dump()


# --- Browser sessions --------------------------------------------------------
#
# The assistant calls the tools for the person who asked, with the principal of their
# browser session: it is checked like a token's, the session's row in place of the token's.


async def _session_of(actor: Actor) -> Principal:
    async with SessionLocal() as session:
        principal = await principal_from_session_token(
            session, actor.client.cookies[SESSION_COOKIE]
        )
    assert principal is not None
    return principal


async def _run(
    principal: Principal,
    name: str,
    meanwhile: Callable[[], Awaitable[None]] | None = None,
    **arguments: object,
) -> tools.Outcome | tools.ToolError:
    """A tool call made as the server makes one, with ``principal``: its result or its
    refusal. ``meanwhile`` happens once the tool has its result, before the final check."""
    spec = tools.TOOLS[name]
    args = spec.arguments.model_validate(arguments)
    async with SessionLocal() as session:
        call = tools.Call(session, principal, "test", name)
        try:
            await tools.start(call)
            outcome = await spec.handler(call, args)
            if meanwhile is not None:
                await meanwhile()
            await tools.still_authorized(call, writes=spec.writes)
        except tools.ToolError as exc:
            await session.rollback()
            return exc
        except HTTPException as exc:
            # As the server answers a service's 404.
            await session.rollback()
            code = f"{spec.target}.not_found" if exc.status_code == 404 else str(exc.status_code)
            return tools.ToolError(code, str(exc.detail))
        await session.commit()
    return outcome


async def _secret_page(api: Api, world: World) -> dict:
    """A page of the private project Secret, which the editor reads as one of its members."""
    added = await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.editor.id)}
    )
    assert added.status_code == 201, added.text
    _, created = await api.token(world.owner)
    async with connect(created["token"]) as client:
        return (
            await ok(
                client,
                "create_page",
                project_id=world.secret,
                title=f"{SECRET} plan",
                level_rank=10,
                markdown=f"The {SECRET} plan.",
            )
        ).data["page"]


def _session_changes(world: World, page: dict) -> dict[str, Callable[[], Awaitable[None]]]:
    """What can happen to the editor's session and access while a call of theirs runs."""

    async def signed_out() -> None:
        async with SessionLocal() as other:
            await other.execute(delete(UserSession).where(UserSession.user_id == world.editor.id))
            await other.commit()

    async def expired() -> None:
        await _set(
            UserSession,
            UserSession.user_id == world.editor.id,
            expires_at=func.clock_timestamp(),
        )

    async def deactivated() -> None:
        await _set(User, User.id == world.editor.id, is_active=False)

    async def suspended() -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
        )
        assert response.status_code == 200, response.text

    async def clearance_lowered() -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
        )
        assert response.status_code == 200, response.text

    async def removed_from_project() -> None:
        response = await world.owner.client.delete(
            f"/projects/{world.secret}/members/{world.editor.id}"
        )
        assert response.status_code == 204, response.text

    async def page_raised() -> None:
        await _set(Page, Page.id == uuid.UUID(page["id"]), level_rank=30)

    return {
        "signed_out": signed_out,
        "expired": expired,
        "deactivated": deactivated,
        "suspended": suspended,
        "clearance_lowered": clearance_lowered,
        "removed_from_project": removed_from_project,
        "page_raised": page_raised,
    }


SESSION_REFUSALS = {
    "signed_out": "auth.session_revoked",
    "expired": "auth.session_revoked",
    "deactivated": "auth.session_revoked",
    "suspended": "auth.session_revoked",
    "clearance_lowered": "auth.session_revoked",
    "removed_from_project": "auth.session_revoked",
    "page_raised": "page.not_found",
}


async def test_a_session_call_answers_while_nothing_changed(api: Api, world: World) -> None:
    page = await _secret_page(api, world)
    principal = await _session_of(world.editor)

    result = await _run(principal, "get_page", id=page["id"])

    assert isinstance(result, tools.Outcome)
    assert SECRET in result.text


@pytest.mark.parametrize("change", list(SESSION_REFUSALS))
async def test_a_session_read_returns_nothing_once_access_changed_while_it_ran(
    api: Api, world: World, change: str
) -> None:
    page = await _secret_page(api, world)
    principal = await _session_of(world.editor)
    happen = _session_changes(world, page)[change]

    result = await _run(principal, "get_page", happen, id=page["id"])

    assert isinstance(result, tools.ToolError)
    assert result.code == SESSION_REFUSALS[change]
    assert SECRET not in result.message


@pytest.mark.parametrize("change", list(SESSION_REFUSALS))
async def test_a_session_write_stores_nothing_once_access_changed_while_it_ran(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """update_page passes its checks, then its person's session or access changes before
    the room stores the edit: it is checked again there, and nothing is stored."""
    from syna.pages import service as pages_service

    page = await _secret_page(api, world)
    principal = await _session_of(world.editor)
    happen = _session_changes(world, page)[change]
    lock = pages_service.lock_for_content

    async def changed_meanwhile(*args, **kwargs):
        found = await lock(*args, **kwargs)
        await happen()
        return found

    monkeypatch.setattr(pages_service, "lock_for_content", changed_meanwhile)
    result = await _run(principal, "update_page", id=page["id"], markdown="Late", mode="append")

    assert isinstance(result, tools.ToolError)
    assert result.code == SESSION_REFUSALS[change]
    await rooms.flush(uuid.UUID(page["id"]))
    text, version = (
        await db.execute(
            select(Page.content_text, Page.version).where(Page.id == uuid.UUID(page["id"]))
        )
    ).one()
    assert (text, version) == (f"The {SECRET} plan.", page["version"])


async def test_a_session_signed_out_before_the_call_starts_is_refused(
    api: Api, world: World
) -> None:
    page = await _secret_page(api, world)
    principal = await _session_of(world.editor)
    response = await world.editor.client.post("/auth/logout")
    assert response.status_code == 204, response.text

    result = await _run(principal, "get_page", id=page["id"])

    assert isinstance(result, tools.ToolError)
    assert result.code == "auth.session_revoked"


async def test_a_session_write_holds_the_sessions_row_until_it_ends(world: World) -> None:
    """A sign-out waits for a write in progress, as a revocation waits for a token's."""
    principal = await _session_of(world.editor)
    async with SessionLocal() as session:
        call = tools.Call(session, principal, "test", "create_note")
        await tools.start(call)
        await tools.still_authorized(call, writes=True)
        async with SessionLocal() as other:
            await other.execute(text("SET LOCAL lock_timeout = '200ms'"))
            with pytest.raises(OperationalError):
                await other.execute(
                    delete(UserSession).where(UserSession.id == principal.session_id)
                )
            await other.rollback()
        await session.commit()


async def test_a_principal_narrowed_to_a_workspace_is_compared_as_its_credential(
    api: Api, world: World
) -> None:
    """The assistant narrows the person's session to the workspace of the conversation:
    the narrowed principal answers there, reaches nothing elsewhere, and is still
    refused once the session ends."""
    page = await _secret_page(api, world)
    session_principal = await _session_of(world.editor)
    narrowed = dataclasses.replace(session_principal, workspace_id=uuid.UUID(world.acme))
    elsewhere = dataclasses.replace(session_principal, workspace_id=uuid.UUID(world.other))

    here = await _run(narrowed, "get_page", id=page["id"])
    assert isinstance(here, tools.Outcome)
    assert SECRET in here.text

    there = await _run(elsewhere, "get_page", id=page["id"])
    assert isinstance(there, tools.ToolError)
    assert there.code == "page.not_found"

    async def expired() -> None:
        await _set(
            UserSession,
            UserSession.id == session_principal.session_id,
            expires_at=func.clock_timestamp(),
        )

    late = await _run(narrowed, "get_page", expired, id=page["id"])
    assert isinstance(late, tools.ToolError)
    assert late.code == "auth.session_revoked"


async def test_a_token_is_narrowed_only_within_its_own_scope(api: Api, world: World) -> None:
    """A token that reaches every workspace may be narrowed to one; a token scoped to a
    workspace never stands for another."""
    page = await _secret_page(api, world)
    _, everywhere = await api.token(world.editor)
    _, other_only = await api.token(world.editor, workspace_id=world.other)
    async with SessionLocal() as session:
        unscoped = await principal_of_token(session, uuid.UUID(everywhere["id"]))
        scoped = await principal_of_token(session, uuid.UUID(other_only["id"]))
    assert unscoped is not None
    assert scoped is not None
    acme = uuid.UUID(world.acme)

    narrowed = await _run(
        dataclasses.replace(unscoped, workspace_id=acme), "get_page", id=page["id"]
    )
    assert isinstance(narrowed, tools.Outcome)
    assert SECRET in narrowed.text

    elsewhere = await _run(
        dataclasses.replace(scoped, workspace_id=acme), "get_page", id=page["id"]
    )
    assert isinstance(elsewhere, tools.ToolError)
    assert elsewhere.code == "auth.token_revoked"


async def test_a_hidden_id_in_a_batch_reads_as_not_found(
    api: Api, world: World, db: AsyncSession
) -> None:
    """Each id of a batch is checked on its own, and what the token cannot read answers in the
    same words as what does not exist."""
    visible_page = await _page(api, world)
    visible_item = await note(db, world.owner, world.general, "Open note", "Anyone may read this")
    hidden_item = await note(
        db, world.owner, world.secret, "Osprey note", "The Osprey note", level_rank=0
    )
    _, created = await api.token(world.owner)
    async with connect(created["token"]) as owner:
        hidden_page = (
            await ok(
                owner,
                "create_page",
                project_id=world.secret,
                title="Osprey page",
                markdown="The Osprey page.",
            )
        ).data["page"]
    missing = str(uuid.uuid4())

    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        items = await ok(
            client, "get_memory_item", ids=[str(hidden_item.id), str(visible_item.id), missing]
        )
        read_pages = await ok(
            client, "get_page", ids=[hidden_page["id"], visible_page["id"], missing]
        )

    hidden, shown, absent = items.data["items"]
    assert hidden == {"id": str(hidden_item.id), "found": False}
    assert shown["item"]["title"] == "Open note"
    assert absent == {"id": missing, "found": False}
    assert f"{hidden_item.id}: not found" in items.text
    hidden, shown, absent = read_pages.data["pages"]
    assert hidden == {"id": hidden_page["id"], "found": False}
    assert shown["page"]["title"] == f"{SECRET} plan"
    assert absent == {"id": missing, "found": False}
    assert f"{hidden_page['id']}: not found" in read_pages.text
    assert f"{missing}: not found" in read_pages.text
    for result in (items, read_pages):
        assert "Osprey" not in result.dump()


async def test_my_tasks_recheck_the_row_that_tells_there_is_more(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """has_more shows that a row past the page exists: once it is unreadable, nothing leaves."""
    database = await create_database(world.owner, world.general, "Studio", level_rank=0)
    reviewer = await add_property(world.owner, database, "Reviewer", "person")
    mine = {reviewer["id"]: [str(world.editor.id)]}
    older = await create_row(world.owner, database, "Older task", values=mine)
    await create_row(world.owner, database, "Newer task", values=mine)
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["list_my_tasks"]

    async def then_raised(call, args):
        outcome = await spec.handler(call, args)
        await _set(Page, Page.id == uuid.UUID(older["id"]), level_rank=20)
        return outcome

    monkeypatch.setitem(
        tools.TOOLS, "list_my_tasks", dataclasses.replace(spec, handler=then_raised)
    )
    async with connect(created["token"]) as client:
        late = await call(client, "list_my_tasks", limit=1)

    assert late.error is not None
    assert "has_more" not in late.dump()
