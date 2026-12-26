"""Mentions of people who are invited and have not joined yet."""

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.comments.models import Comment
from syna.databases.invited import INVITED
from syna.db import engine
from syna.messaging.models import Message, ThreadFollower
from syna.notifications.email import headline
from syna.pages.models import Page, PageReference, PageRevision, ReferenceTarget
from syna.workspaces import invited_mentions, invites

from .automation_support import run_due
from .conftest import Actor, Api, World, wait_until_blocked
from .database_support import create_row
from .mcp_support import call, connect, ok
from .messaging import add_member, create_channel, history, open_direct, post
from .search_support import note
from .test_comments import open_thread, reply
from .test_invited_people import (
    EMAIL,
    Invited,
    _bring,
    accept,
    expire,
    invite,
    places_naming,
    table,
    withdraw,
)
from .test_mail import Outbox, send_due, smtp  # noqa: F401
from .test_mcp_conversations import token as mcp_token
from .test_push import PushService, device, run_push, service, subscribe  # noqa: F401
from .test_sharing import page, paragraph, person, store, t
from .test_sso import FakeIdentityProvider, add_provider, idp, sign_in, sso_error  # noqa: F401

MENTIONED = "invited_mentions"


def named(invited: Invited) -> dict:
    return {"type": "userMention", "attrs": {"userId": invited.id}}


def said(invited: Invited) -> str:
    return f"Ask [[user:{invited.id}]] first"


async def written(actor: Actor, project_id: str, invited: Invited, title: str, **fields) -> dict:
    """A page that mentions the person, read by the pass that follows a change."""
    made = await page(actor, project_id, title, **fields)
    await store(made["id"], paragraph(t("Ask "), person(SimpleNamespace(id=invited.id))))
    await run_due()
    return made


async def told(actor: Actor) -> list[dict]:
    listed = await actor.client.get("/notifications")
    assert listed.status_code == 200, listed.text
    return listed.json()["items"]


async def stands_for(actor: Actor, world: World, invited: Invited) -> list[dict]:
    found = await actor.client.get(
        f"/workspaces/{world.acme}/invited-people", params={"ids": [invited.id]}
    )
    assert found.status_code == 200, found.text
    return found.json()


async def test_one_notice_after_joining_for_what_they_can_open(
    api: Api, world: World, db: AsyncSession
) -> None:
    invited = await invite(world)
    # Nothing is sent before they join: neither to them nor about them.
    plan = await written(world.owner, world.general, invited, "Plan", level_rank=0)
    await written(world.owner, world.general, invited, "Salaries", level_rank=30)
    thread = await open_thread(world.editor, plan["id"], [t("See "), named(invited)])
    await reply(world.editor, thread["thread"]["id"], [named(invited)])
    general = await create_channel(world.owner, world.general, "launch")
    first = await post(world.editor, general, said(invited))
    await post(world.editor, general, said(invited), thread_root_id=first["id"])
    hidden = await create_channel(world.owner, world.general, "board", is_private=True)
    await post(world.owner, hidden, said(invited))
    kinds = await db.scalars(text("SELECT kind FROM notifications"))
    assert not {"mention", "comment_mention", MENTIONED} & set(kinds)
    assert first["mentions"] == [{"type": "invited", "id": invited.id}]
    before = await db.execute(
        select(Page.version, Page.content_json, Page.updated_at).where(
            Page.id == uuid.UUID(plan["id"])
        )
    )
    revisions = await db.scalars(select(PageRevision.id))
    before, revisions = before.one(), set(revisions)
    await db.rollback()

    luca = await accept(api, invited)
    await run_due()
    [notice] = await told(luca)
    assert (notice["kind"], notice["count"], notice["mentions"]) == (MENTIONED, 3, 3)
    assert [(place["kind"], place["title"]) for place in notice["places"]] == [
        ("message", "#launch"),
        ("comment", "Plan"),
        ("page", "Plan"),
    ]
    assert notice["path"] == notice["places"][0]["path"]
    assert "Salaries" not in str(notice)
    assert "board" not in str(notice)

    # Messages and comments name the account, and do not read as edited.
    messages = {item["id"]: item for item in (await history(luca, general))["items"]}
    assert messages[first["id"]]["body"] == f"Ask [[user:{luca.id}]] first"
    assert messages[first["id"]]["mentions"] == [{"type": "user", "id": str(luca.id)}]
    assert messages[first["id"]]["edited_at"] is None
    shown = await luca.client.get(
        "/comment-threads", params={"target_type": "page", "target_id": plan["id"]}
    )
    assert invited.id not in shown.text
    assert str(luca.id) in shown.text
    assert set(await db.scalars(select(Comment.edited_at))) == {None}
    # Who is mentioned in a reply follows the thread.
    # The page is as it was: who reads it learns who the id stands for.
    after = await db.execute(
        select(Page.version, Page.content_json, Page.updated_at).where(
            Page.id == uuid.UUID(plan["id"])
        )
    )
    assert after.one() == before
    assert set(await db.scalars(select(PageRevision.id))) == revisions
    assert await stands_for(world.viewer, world, invited) == [
        {"id": invited.id, "state": "joined", "email": None, "user_id": str(luca.id)}
    ]


async def test_tasks_and_mentions_come_in_one_notice(api: Api, world: World) -> None:
    invited = await invite(world)
    work, owner = await table(world)
    await create_row(world.owner, work, "Brief", values={owner: [invited.id]})
    await written(world.owner, world.general, invited, "Plan", level_rank=0)
    luca = await accept(api, invited)
    [notice] = await told(luca)
    assert (notice["kind"], notice["count"], notice["mentions"]) == ("invited_assignments", 1, 1)
    assert notice["path"].endswith("/tasks")
    assert [place["title"] for place in notice["places"]] == ["Plan"]


async def test_the_e_mail_says_how_many_places_and_names_none(
    api: Api,
    world: World,
    db: AsyncSession,
    smtp: Outbox,  # noqa: F811
) -> None:
    email = "luca@corp-mail.org"
    invited = await invite(world, email)
    await written(world.owner, world.general, invited, "Merger with Globex", level_rank=0)
    general = await create_channel(world.owner, world.general, "launch")
    await post(world.owner, general, said(invited))
    luca = await accept(api, invited, email)
    # What was sent before is the invitation.
    smtp.messages.clear()
    assert await send_due(db, luca, invited.id, source_type="invite") == 1
    [message] = smtp.messages
    assert message["Subject"] == "You were mentioned in 2 places before you joined"
    assert "/w/acme/notifications" in smtp.text()
    assert "Merger" not in smtp.text() + smtp.html()
    assert "launch" not in smtp.text() + smtp.html()


async def test_nothing_they_can_open_tells_nothing(api: Api, world: World) -> None:
    invited = await invite(world)
    await written(world.owner, world.general, invited, "Salaries", level_rank=30)
    luca = await accept(api, invited)
    assert await told(luca) == []


async def test_a_place_closed_after_joining_leaves_the_notice(api: Api, world: World) -> None:
    invited = await invite(world)
    plan = await written(world.owner, world.general, invited, "Plan", level_rank=0)
    other = await written(world.owner, world.general, invited, "Other", level_rank=0)
    luca = await accept(api, invited)
    assert [notice["count"] for notice in await told(luca)] == [2]
    raised = await world.owner.client.put(f"/pages/{plan['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    [notice] = await told(luca)
    assert [place["title"] for place in notice["places"]] == ["Other"]
    assert "Plan" not in str(notice)
    trashed = await world.owner.client.delete(f"/pages/{other['id']}")
    assert trashed.is_success, trashed.text
    assert await told(luca) == []


@pytest.mark.parametrize("kind", ["page", "comment", "source", "message"])
async def test_a_notice_without_open_places_is_not_counted(
    api: Api,
    world: World,
    db: AsyncSession,
    smtp: Outbox,  # noqa: F811
    service: PushService,  # noqa: F811
    kind: str,
) -> None:
    email, owner = "luca@corp-mail.org", world.owner
    invited = await invite(world, email)
    if kind == "message":
        channel = await create_channel(owner, world.general, "launch", level_rank=0)
        path = f"/messages/{(await post(owner, channel, said(invited)))['id']}"
    elif kind == "source":
        item = await note(db, owner, world.general, "Contract", "Signed", level_rank=0)
        await db.commit()
        path = f"/memory/items/{item.id}"
        await open_thread(owner, str(item.id), [named(invited)], target_type="memory_item")
    else:
        plan = await page(owner, world.general, "Plan", level_rank=0)
        path = f"/pages/{plan['id']}"
        if kind == "comment":
            await open_thread(owner, plan["id"], [named(invited)])
        else:
            await store(plan["id"], paragraph(person(SimpleNamespace(id=invited.id))))
            await run_due()
    luca = await accept(api, invited, email)
    subscription, _ = device()
    await subscribe(luca, subscription)

    async def unread() -> tuple[int, int, int]:
        listed = (await luca.client.get("/notifications")).json()
        counted = (await luca.client.get("/notifications/counts")).json()
        return len(listed["items"]), listed["unread_count"], counted["total"]

    assert await unread() == (1, 1, 1)
    if kind == "message":
        closed = await owner.client.delete(path)
    else:
        closed = await owner.client.put(f"{path}/level", json={"level_rank": 30})
    assert closed.is_success, closed.text
    assert await unread() == (0, 0, 0)
    smtp.messages.clear()
    assert await send_due(db, luca, invited.id, source_type="invite") == 0
    assert smtp.messages == []
    assert await run_push(db, luca) == 0
    assert service.requests == []


async def test_closed_notices_leave_no_gap_in_the_list(api: Api, world: World) -> None:
    """What does not show takes no place from what does."""
    invited = await invite(world)
    plan = await written(world.owner, world.general, invited, "Plan", level_rank=0)
    channel = await create_channel(world.owner, world.general, "launch", level_rank=0)
    luca = await accept(api, invited)
    added = await add_member(world.owner, channel, luca)
    assert added.is_success, added.text
    await post(world.owner, channel, f"[[user:{luca.id}]] welcome")
    raised = await world.owner.client.put(f"/pages/{plan['id']}/level", json={"level_rank": 30})
    assert raised.is_success, raised.text
    listed = (await luca.client.get("/notifications", params={"limit": 2})).json()
    # Being added to the channel, and the message in it.
    assert (len(listed["items"]), listed["has_more"], listed["unread_count"]) == (2, False, 2)


async def test_a_page_not_read_yet_counts_as_it_is_when_they_join(api: Api, world: World) -> None:
    invited = await invite(world)
    plan = await page(world.owner, world.general, "Plan", level_rank=0)
    before = await written(world.owner, world.general, invited, "Before", level_rank=0)
    # One mentions them and the other no longer does, and neither was read again.
    await store(plan["id"], paragraph(person(SimpleNamespace(id=invited.id))))
    await store(before["id"], paragraph(t("Nobody")))
    luca = await accept(api, invited)
    [notice] = await told(luca)
    assert [place["title"] for place in notice["places"]] == ["Plan"]
    # Read again, it tells nothing new.
    await run_due()
    await store(plan["id"], paragraph(t("More "), person(SimpleNamespace(id=invited.id))))
    await run_due()
    [again] = await told(luca)
    assert again["places"] == notice["places"]


async def _written_as_they_join(world: World, *invited: Invited) -> None:
    """Pages saved right after they joined, with what was typed before."""
    for one in invited:
        made = await page(world.owner, world.general, f"Late {one.id}", level_rank=0)
        await store(made["id"], paragraph(person(SimpleNamespace(id=one.id))))


async def test_a_page_read_long_after_they_joined_counts_too(
    api: Api, world: World, db: AsyncSession
) -> None:
    invited = await invite(world)
    luca = await accept(api, invited)
    await _written_as_they_join(world, invited)
    # The job that reads the pages stood still for a while.
    for change in (
        "UPDATE invites SET accepted_at = accepted_at - interval '20 minutes'",
        "UPDATE pages SET memory_sync_requested_at = memory_sync_requested_at "
        "- interval '20 minutes'",
        "UPDATE page_references SET created_at = created_at - interval '20 minutes'",
    ):
        await db.execute(text(change))
    await db.commit()
    await run_due()
    [notice] = await told(luca)
    assert notice["mentions"] == 1


@pytest.mark.parametrize("kept", [True, False])
async def test_a_page_written_again_before_it_is_read_still_counts(
    api: Api, world: World, db: AsyncSession, kept: bool
) -> None:
    """While it goes on mentioning them. Added long after they joined, a mention does not."""
    invited = await invite(world)
    luca = await accept(api, invited)
    made = await page(world.owner, world.general, "Late", level_rank=0)
    later = await page(world.owner, world.general, "Later", level_rank=0)
    mention = paragraph(person(SimpleNamespace(id=invited.id)))
    await store(made["id"], mention)
    for name, column in (
        ("invites", "accepted_at"),
        ("pages", "memory_sync_requested_at"),
        ("page_references", "created_at"),
    ):
        await db.execute(text(f"UPDATE {name} SET {column} = {column} - interval '20 minutes'"))
    await db.commit()
    await store(made["id"], *([mention] if kept else []), paragraph(t("More")))
    await store(later["id"], mention)
    await run_due()
    assert [[place["title"] for place in notice["places"]] for notice in await told(luca)] == (
        [["Late"]] if kept else []
    )


@pytest.mark.parametrize("told_before", [False, True])
async def test_invitations_closed_together_give_one_notice(
    api: Api, world: World, told_before: bool
) -> None:
    _, [guest] = await _bring(world, EMAIL)
    invited = await invite(world)
    if told_before:
        await written(world.owner, world.general, guest, "Plan", level_rank=0)
    luca = await accept(api, invited)
    assert len(await told(luca)) == told_before
    await _written_as_they_join(world, guest, invited)
    await run_due()
    [notice] = await told(luca)
    assert notice["mentions"] == 2 + told_before


async def test_many_mentions_take_as_many_queries_as_a_few(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(invited_mentions, "_BATCH", 2, raising=False)
    invited, other = await invite(world), await invite(world, "other@example.com")
    plan = await page(world.owner, world.general, "Plan", level_rank=0)
    channels = [await create_channel(world.owner, world.general, f"c{n}") for n in range(3)]
    for channel in channels:
        first = await post(world.editor, channel, "Hello")
        for _ in range(4):
            body = f"[[user:{invited.id}]] [[user:{other.id}]] [[user:{invited.id.upper()}]]"
            await post(world.editor, channel, body, thread_root_id=first["id"])
    thread = await open_thread(world.editor, plan["id"], [named(invited), named(other)])
    for _ in range(4):
        await reply(world.editor, thread["thread"]["id"], [t("See "), named(invited)])
    statements: list[str] = []

    def count(conn, cursor, statement, *_) -> None:
        if statement.lstrip().startswith(("UPDATE messages", "UPDATE comments", "INSERT INTO th")):
            statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        luca = await accept(api, invited)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
    assert statements == []
    [notice] = await told(luca)
    assert [place["title"] for place in notice["places"]] == ["Plan", "#c2", "#c1", "#c0"]
    assert set(await db.scalars(select(Message.body).where(Message.body.contains("[[user:")))) == {
        f"[[user:{luca.id}]] [[user:{other.id}]] [[user:{luca.id}]]"
    }
    mentions = await db.scalars(select(Message.mentions).where(Message.body.contains("[[user:")))
    assert all(
        found == [{"type": "user", "id": str(luca.id)}, {"type": "invited", "id": other.id}]
        for found in mentions
    )
    followers = select(ThreadFollower.id).where(ThreadFollower.user_id == luca.id)
    assert len((await db.scalars(followers)).all()) == 3
    comments = (await db.scalars(select(Comment).order_by(Comment.created_at))).all()
    assert invited.id not in json.dumps([comment.body for comment in comments])
    assert set(comments[0].mentioned_user_ids) == {luca.id, uuid.UUID(other.id)}
    assert {comment.edited_at for comment in comments} == {None}


async def test_single_sign_on_tells_too(
    api: Api,
    world: World,
    idp: FakeIdentityProvider,  # noqa: F811
) -> None:
    provider = await add_provider(world.owner)
    invited = await invite(world)
    general = await create_channel(world.owner, world.general, "launch")
    await post(world.owner, general, said(invited))
    client = api.client()
    assert sso_error(await sign_in(client, provider["id"], idp, email=EMAIL)) is None
    me = await client.get("/auth/me")
    luca = Actor(client, uuid.UUID(me.json()["user"]["id"]), EMAIL)
    assert [notice["kind"] for notice in await told(luca)] == [MENTIONED]


async def test_a_guest_made_a_member_is_told_of_their_mentions(api: Api, world: World) -> None:
    invited = await invite(world)
    general = await create_channel(world.owner, world.general, "launch")
    sent = await post(world.owner, general, said(invited))
    _, [guest] = await _bring(world, EMAIL)
    luca = await accept(api, guest)
    assert await told(luca) == []
    made = await world.owner.client.post(
        f"/workspaces/{world.acme}/guests/{luca.id}/conversion",
        json={"role": "editor", "clearance_rank": 10, "confirm": True},
    )
    assert made.status_code == 200, made.text
    assert [place["title"] for place in (await told(luca))[0]["places"]] == ["#launch"]
    [item] = (await history(world.owner, general))["items"]
    assert (item["id"], item["body"]) == (sent["id"], f"Ask [[user:{luca.id}]] first")


async def test_a_client_that_still_says_the_invitation_mentions_the_account(
    api: Api, world: World
) -> None:
    invited = await invite(world)
    general = await create_channel(world.owner, world.general, "launch")
    plan = await page(world.owner, world.general, "Plan", level_rank=0)
    luca = await accept(api, invited)
    sent = await post(world.editor, general, said(invited))
    assert sent["mentions"] == [{"type": "user", "id": str(luca.id)}]
    assert invited.id not in sent["body"]
    thread = await open_thread(world.editor, plan["id"], [named(invited)])
    assert invited.id not in json.dumps(thread)
    assert {notice["kind"] for notice in await told(luca)} == {"mention", "comment_mention"}


async def test_expired_withdrawn_and_foreign_invitations(world: World, db: AsyncSession) -> None:
    invited = await invite(world)
    general = await create_channel(world.owner, world.general, "launch")
    plan = await page(world.owner, world.general, "Plan", level_rank=0)
    await expire(invited)
    # The mention stays, and says to who sees the invitations that the link is over.
    sent = await post(world.owner, general, said(invited))
    assert sent["mentions"] == [{"type": "invited", "id": invited.id}]
    thread = await open_thread(world.owner, plan["id"], [named(invited)])
    [seen] = [user for user in thread["references"]["users"] if user["invited"]]
    assert (seen["name"], seen["invited"]) == (EMAIL, "expired")
    assert (await stands_for(world.owner, world, invited))[0]["state"] == "expired"

    gone = await withdraw(world.owner, world, invited)
    assert gone.status_code == 204, gone.text
    assert await stands_for(world.owner, world, invited) == []
    [item] = (await history(world.owner, general))["items"]
    assert item["body"] == said(invited)
    after = await post(world.owner, general, said(invited))
    assert after["mentions"] == []
    await open_thread(world.owner, plan["id"], [named(invited)], expect=422)
    assert await places_naming(db, "bianchi") <= {"audit_events.metadata"}

    # One of another workspace is nobody here.
    foreign = await world.owner.client.post(
        f"/workspaces/{world.other}/invites",
        json={"email": EMAIL, "role": "editor", "clearance_rank": 10},
    )
    assert foreign.status_code == 201, foreign.text
    other = Invited(foreign.json()["id"], foreign.json()["token"])
    assert (await post(world.owner, general, said(other)))["mentions"] == []
    await open_thread(world.owner, plan["id"], [named(other)], expect=422)


async def test_the_address_reaches_nobody_else(
    api: Api, world: World, db: AsyncSession, streams, tmp_path, monkeypatch
) -> None:
    from syna.config import get_settings

    from .test_exports import build, download, request
    from .test_sharing import allow, publish, read

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    await allow(world)
    invited = await invite(world)
    stream = await streams.connect(world.editor)
    general = await create_channel(world.owner, world.general, "launch")
    plan = await written(world.owner, world.general, invited, "Plan", level_rank=0)
    thread = await open_thread(world.owner, plan["id"], [t("See "), named(invited)])
    await post(world.owner, general, said(invited))
    direct = await open_direct(world.owner, world.acme, world.editor)
    await post(world.owner, direct, said(invited))
    await run_due()
    link = (await publish(world.owner, plan["id"]))["link"]["token"]

    on_page = {"target_type": "page", "target_id": plan["id"]}
    for actor in (world.editor, world.viewer):
        answers = [
            await actor.client.get(f"/pages/{plan['id']}"),
            await actor.client.get(f"/pages/{plan['id']}/content"),
            await actor.client.get(f"/pages/{plan['id']}/history"),
            await actor.client.get(f"/conversations/{general['id']}/messages"),
            await actor.client.get(f"/workspaces/{world.acme}/conversations"),
            await actor.client.get("/search", params={"q": "partner.example"}),
            await actor.client.get("/search", params={"q": "Ask"}),
            await actor.client.get("/notifications"),
        ]
        threads = await actor.client.get("/comment-threads", params=on_page)
        [seen] = [user for user in threads.json()["references"]["users"] if user["invited"]]
        assert (seen["name"], seen["invited"]) == (INVITED, "invited")
        for answer in (*answers, threads):
            assert "bianchi" not in answer.text.lower(), answer.url
        async with connect(await mcp_token(api, actor, include_conversations=True)) as client:
            for tool, arguments in (
                ("read_conversation", {"conversation_id": general["id"]}),
                ("get_page", {"id": plan["id"]}),
                ("get_comment_thread", {"thread_id": thread["thread"]["id"]}),
                ("list_members", {"workspace_id": world.acme}),
                ("search", {"query": "Ask"}),
            ):
                result = await call(client, tool, **arguments)
                assert "bianchi" not in result.text.lower(), tool
                assert "bianchi" not in json.dumps(result.data, default=str).lower(), tool
    assert "bianchi" not in (await read(api.client(), link)).text.lower()
    assert invited.id not in (await read(api.client(), link)).text

    export = await build(
        await request(world.owner, world.acme, project_id=world.general, level_rank=40)
    )
    archive = await download(world.owner, export)
    assert b"bianchi" not in b"".join(archive.read(n) for n in archive.namelist()).lower()
    # What is written down says it for the admins too: it may end up before others.
    everywhere = await places_naming(db, "bianchi")
    assert everywhere <= {"invites.email", "audit_events.metadata"}, everywhere
    seen = [frame async for frame in _until(stream, "message.created")]
    assert "bianchi" not in json.dumps(seen).lower()


async def _until(stream, kind: str):
    while True:
        frame = await stream.next()
        yield frame
        if frame["type"] == kind:
            return


async def test_agents_mention_invited_people(api: Api, world: World) -> None:
    invited = await invite(world)
    general = await create_channel(world.owner, world.general, "launch")
    async with connect(await mcp_token(api, world.editor, include_conversations=True)) as client:
        await ok(client, "post_message", conversation_id=general["id"], text=said(invited))
    luca = await accept(api, invited)
    async with connect(await mcp_token(api, luca, include_conversations=True)) as client:
        listed = await ok(client, "list_notifications")
    assert "mentioned you before you joined: #launch" in listed.text
    assert [place["kind"] for place in listed.data["items"][0]["places"]] == ["message"]


async def test_a_message_written_while_they_join_waits_or_is_refused(
    world: World, db: AsyncSession
) -> None:
    invited = await invite(world, world.outsider.email)
    general = await create_channel(world.owner, world.general, "launch")
    first = await post(world.owner, general, said(invited))
    pending = await invites.get_pending_invite(db, invited.token, lock=True)
    await invites.accept_invite(db, pending, await db.get_one(User, world.outsider.id))
    url = f"/conversations/{general['id']}/messages"
    refused = await world.editor.client.post(url, json={"body": said(invited)})
    assert (refused.status_code, refused.json()["code"]) == (409, "invite.changing")
    writing = asyncio.create_task(world.editor.client.post(url, json={"body": said(invited)}))
    await asyncio.sleep(0.3)
    assert not writing.done()
    await db.commit()
    sent = await writing
    assert sent.status_code == 201, sent.text
    account = f"Ask [[user:{world.outsider.id}]] first"
    assert sent.json()["body"] == account
    items = (await history(world.owner, general))["items"]
    assert {item["body"] for item in items} == {account}
    assert first["id"] in {item["id"] for item in items}


async def test_a_join_waits_for_a_message_under_way(
    api: Api, world: World, db: AsyncSession
) -> None:
    invited = await invite(world)
    general = await create_channel(world.owner, world.general, "launch")
    # A text that mentions them holds who joins until it is there to be found.
    await db.execute(
        text("SELECT id FROM workspaces WHERE id = :id FOR SHARE"), {"id": uuid.UUID(world.acme)}
    )
    joining = asyncio.create_task(accept(api, invited))
    await wait_until_blocked(joining)
    await db.rollback()
    luca = await joining
    sent = await post(world.editor, general, said(invited))
    assert sent["mentions"] == [{"type": "user", "id": str(luca.id)}]


async def test_many_writing_while_they_join_lose_nothing(api: Api, world: World) -> None:
    invited = await invite(world)
    general = await create_channel(world.owner, world.general, "launch")

    await post(world.editor, general, said(invited))

    async def write() -> None:
        for _ in range(4):
            await post(world.editor, general, said(invited))

    luca, *_ = await asyncio.gather(accept(api, invited), write(), write())
    items = (await history(world.owner, general, limit=50))["items"]
    assert {item["body"] for item in items} == {f"Ask [[user:{luca.id}]] first"}
    assert len(items) == 9


async def test_a_page_keeps_a_reference_only_while_they_wait(
    world: World, db: AsyncSession
) -> None:
    invited = await invite(world)
    plan = await written(world.owner, world.general, invited, "Plan", level_rank=0)
    waiting = select(PageReference.target_id).where(
        PageReference.target_type == ReferenceTarget.INVITE
    )
    assert [str(id_) for id_ in await db.scalars(waiting)] == [invited.id]
    await store(plan["id"], paragraph(t("Nobody")))
    await run_due()
    assert (await db.scalars(waiting)).all() == []


@pytest.mark.parametrize(
    ("language", "kind", "things", "mentions", "expected"),
    [
        ("en", MENTIONED, 1, 1, "You were mentioned in 1 place before you joined"),
        ("it", MENTIONED, 3, 3, "Ti hanno menzionato in 3 posti prima del tuo ingresso"),
        (
            "en",
            "invited_assignments",
            2,
            1,
            "You have 2 things assigned, and were mentioned in 1 place",
        ),
        (
            "it",
            "invited_assignments",
            1,
            4,
            "Hai 1 cosa assegnata e ti hanno menzionato in 4 posti",
        ),
    ],
)
def test_outside_syna_the_notice_says_how_many(
    language: str, kind: str, things: int, mentions: int, expected: str
) -> None:
    assert headline(language, None, kind, None, things, mentions) == expected
