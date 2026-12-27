"""A person deletes their own account: what goes, what stays and how it is signed."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User, UserSession
from syna.connections.models import Connection
from syna.db import Base
from syna.deletion.service import _APART, KEPT
from syna.workspaces.models import Workspace

from .conftest import PASSWORD, Actor, Api, World
from .messaging import create_channel, history, join, mention, open_direct, post
from .search_support import run_jobs
from .test_comments import open_thread
from .test_connections_api import Scenario, scenario  # noqa: F401
from .test_connections_api import create as connect
from .test_guests import invite_guest
from .test_pages import create as create_page
from .test_two_step import code, enrol

DELETED = {"en": "Deleted account", "it": "Account eliminato"}


async def plan(actor: Actor) -> dict:
    answer = await actor.client.get("/auth/me/deletion")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def delete(actor: Actor, status: int = 204, **confirmation) -> dict:
    answer = await actor.client.post(
        "/auth/me/deletion", json={"password": PASSWORD, **confirmation}
    )
    assert answer.status_code == status, answer.text
    return answer.json() if answer.content else {}


async def gone(actor: Actor) -> bool:
    return (await actor.client.get("/auth/me")).status_code == 401


# --- What goes and what stays ---------------------------------------------------


async def test_every_table_of_a_person_is_deleted_or_said_to_stay() -> None:
    """A row that would go with an account goes when it is deleted, unless it is named."""
    known = {
        (table.name, key.parent.name)
        for table in Base.metadata.sorted_tables
        for key in table.foreign_keys
        if key.column.table is User.__table__ and key.ondelete == "CASCADE"
    }
    assert known >= KEPT | _APART


async def _held_in(db: AsyncSession, *words: str) -> set[str]:
    """The tables that hold one of these words anywhere."""
    found = set()
    for table in Base.metadata.sorted_tables:
        for word in words:
            row = await db.scalar(
                text(f"SELECT 1 FROM {table.name} t WHERE to_jsonb(t)::text ILIKE :word LIMIT 1"),
                {"word": f"%{word}%"},
            )
            if row is not None:
                found.add(table.name)
    return found


async def test_nothing_of_the_person_is_left_and_what_they_wrote_is_signed(
    api: Api, world: World, db: AsyncSession
) -> None:
    leaver, other = world.editor, world.viewer
    await db.execute(update(User).where(User.id == leaver.id).values(name="Zelda Quill"))
    await db.commit()
    channel = await create_channel(world.owner, world.general, "news", level_rank=0)
    for actor in (leaver, other):
        await join(actor, channel)
    message = await post(leaver, channel, "The price is forty")
    await post(world.owner, channel, f"Thanks {mention(leaver)}")
    direct = await open_direct(leaver, world.acme, other)
    await post(leaver, direct, "Only for you")
    page = await create_page(leaver, world.general, "Prices")
    await open_thread(leaver, page["id"])
    forwarded = await leaver.client.post(
        f"/messages/{message['id']}/forward", json={"conversation_id": direct["id"]}
    )
    assert forwarded.status_code == 201, forwarded.text
    later = await leaver.client.post(
        f"/conversations/{channel['id']}/scheduled-messages",
        json={"body": "Never sent", "send_at": (datetime.now(UTC) + timedelta(days=9)).isoformat()},
    )
    assert later.status_code == 201, later.text
    draft = await leaver.client.put(
        "/me/drafts",
        json={
            "key": f"account:{leaver.id}:{channel['id']}",
            "content": {"blocks": ["Half written"], "attachments": []},
            "saved_at": datetime.now(UTC).isoformat(),
        },
    )
    assert draft.status_code < 300, draft.text
    await leaver.client.patch("/auth/me", json={"time_zone": "Europe/Rome", "language": "it"})
    token, _ = await api.token(leaver)
    phone = await api.app(leaver)
    await run_jobs()
    assert "memory_items" in await _held_in(db, "Zelda Quill")

    before = await plan(leaver)
    assert before["blockers"] == []
    assert set(before["left_workspaces"]) == {"Acme", "Other"}
    await delete(leaver)
    await run_jobs()

    for client in (leaver.client, token, phone):
        assert (await client.get("/auth/me")).status_code == 401
    # The log is never rewritten: what it wrote down then is no longer shown. The events of
    # the stream last an hour.
    left = await _held_in(db, "Zelda", "editor@example.com")
    assert left <= {"audit_events", "realtime_events"}
    assert await _held_in(db, "Never sent", "Half written") == set()
    row = await db.get_one(User, leaver.id)
    assert (row.is_active, row.password_hash, row.time_zone) == (False, None, None)

    shown = (await history(other, channel))["items"]
    assert "The price is forty" in {item["body"] for item in shown}
    assert (await other.client.get(f"/workspaces/{world.acme}/deleted-people")).json() == [
        str(leaver.id)
    ]
    assert str(leaver.id) not in {
        member["user_id"]
        for member in (await other.client.get(f"/workspaces/{world.acme}/members")).json()
    }
    for language, name in DELETED.items():
        headers = {"Accept-Language": language}
        answer = await world.owner.client.get(
            "/comment-threads",
            params={"target_type": "page", "target_id": page["id"]},
            headers=headers,
        )
        assert name in answer.text, answer.text
        [quote] = [
            item["forwarded"]
            for item in (
                await other.client.get(f"/conversations/{direct['id']}/messages", headers=headers)
            ).json()["items"]
            if item["forwarded"]
        ]
        assert quote["author_name"] == name
        revisions = await world.owner.client.get(f"/pages/{page['id']}", headers=headers)
        assert "Zelda" not in revisions.text
    # Nobody would read an answer.
    refused = await other.client.post(f"/conversations/{direct['id']}/messages", json={"body": "?"})
    assert (refused.status_code, refused.json()["code"]) == (409, "conversation.read_only")


async def test_the_log_says_it_without_saying_who(api: Api, world: World) -> None:
    await delete(world.editor)
    for workspace in (None, world.acme):
        events = await api.audit(world.owner, workspace, limit=200)
        about = [
            event
            for event in events
            if event["target_id"] == str(world.editor.id)
            or (event["actor"] or {}).get("user_id") == str(world.editor.id)
        ]
        assert about
        assert "editor@example.com" not in str(about)
        assert {event["ip"] for event in about if event["actor"]} <= {None, "127.0.0.1"}
    [event] = await api.audit(world.owner, action="user.delete")
    assert (event["metadata"], event["ip"], event["actor"]["name"]) == ({}, None, DELETED["en"])
    assert await api.audit(world.owner, action="user.deactivate") == []


async def test_the_log_tells_no_more_of_a_hidden_project_than_before(
    api: Api, world: World
) -> None:
    url = f"/projects/{world.secret}/members"
    body = {"user_id": str(world.viewer.id), "role": "viewer"}
    added = await world.owner.client.post(url, json=body)
    assert added.is_success, added.text

    async def told(reader: Actor) -> dict[str, dict]:
        events = await api.audit(reader, world.acme)
        return {e["id"]: e["metadata"] for e in events if e["target_id"] == str(world.secret)}

    before = [(reader, await told(reader)) for reader in (world.owner, world.admin)]
    assert any(before[0][1].values())
    await delete(world.viewer)
    for reader, seen in before:
        after = await told(reader)
        assert all(after[id].items() <= details.items() for id, details in seen.items())


async def test_the_address_can_be_invited_again_as_someone_new(api: Api, world: World) -> None:
    before = world.viewer.id
    await delete(world.viewer)
    users = (await world.owner.client.get("/instance/users")).json()
    assert str(before) not in {user["id"] for user in users}
    back = await world.owner.client.patch(f"/instance/users/{before}", json={"is_active": True})
    assert back.status_code == 404
    again = await api.join(world.owner, world.acme, "viewer@example.com", role="viewer")
    assert again.id != before


async def test_the_workspaces_nobody_else_is_in_go_with_it(
    api: Api, world: World, db: AsyncSession
) -> None:
    alone = await api.create_workspace(world.editor, "Just me")
    before = await plan(world.editor)
    assert "Just me" in before["deleted_workspaces"]
    await delete(world.editor)
    # Closed at once, and gone when the worker comes by.
    trashed = await db.scalar(select(Workspace.trashed_at).where(Workspace.id == alone["id"]))
    assert trashed is not None
    await run_jobs()
    assert await db.scalar(select(Workspace.id).where(Workspace.id == alone["id"])) is None


async def test_the_only_person_of_an_instance_can_go(api: Api) -> None:
    owner = await api.setup()
    await api.create_workspace(owner, "Mine")
    assert (await plan(owner))["blockers"] == []
    await delete(owner)
    status = (await api.client().get("/auth/status")).json()
    assert status["setup_required"] is True


async def test_their_own_connections_go_with_their_secrets(
    world: World,
    scenario: Scenario,  # noqa: F811
    db: AsyncSession,
) -> None:
    mine = await connect(world.editor, world.acme, scope="personal", name="Mine")
    brought = await connect(
        world.editor, world.acme, scope="personal", name="Brought", private=False
    )
    shared = await connect(world.owner, world.acme, name="Shared")
    await delete(world.editor)
    left = select(Connection.id, Connection.secrets).where(Connection.id != shared["id"])
    assert {str(id): secrets for id, secrets in await db.execute(left)} == {mine["id"]: None}
    assert brought["id"] != mine["id"]
    await db.rollback()
    await run_jobs()
    assert (await db.execute(left)).all() == []
    assert await db.scalar(select(Connection.id)) is not None


# --- What stands in the way -------------------------------------------------------


async def test_a_workspace_with_people_keeps_an_owner_and_the_instance_an_admin(
    api: Api, world: World
) -> None:
    before = await plan(world.owner)
    assert {(b["reason"], b["workspace"]) for b in before["blockers"]} == {
        ("last_instance_admin", None),
        ("last_owner", "Acme"),
        ("last_owner", "Other"),
    }
    refused = await delete(world.owner, 409)
    assert refused["code"] == "deletion.last_instance_admin"
    await world.owner.client.patch(
        f"/instance/users/{world.admin.id}", json={"is_instance_admin": True}
    )
    refused = await delete(world.owner, 409)
    assert (refused["code"], refused["params"]) == ("deletion.last_owner", {"workspace": "Acme"})
    for workspace, heir in ((world.acme, world.admin), (world.other, world.outsider)):
        answer = await world.owner.client.patch(
            f"/workspaces/{workspace}/members/{heir.id}", json={"role": "owner"}
        )
        assert answer.status_code == 200, answer.text
    assert (await plan(world.owner))["blockers"] == []
    await delete(world.owner)
    assert await gone(world.owner)


async def test_two_owners_who_leave_at_once_leave_one(api: Api, world: World) -> None:
    second = await api.join(world.owner, world.other, "second@example.com", role="admin")
    third = await api.join(world.owner, world.other, "third@example.com", role="admin")
    for actor in (second, third):
        await world.owner.client.patch(
            f"/workspaces/{world.other}/members/{actor.id}", json={"role": "owner"}
        )
    demoted = await second.client.patch(
        f"/workspaces/{world.other}/members/{world.owner.id}", json={"role": "editor"}
    )
    assert demoted.status_code == 200, demoted.text
    answers = await asyncio.gather(
        *(a.client.post("/auth/me/deletion", json={"password": PASSWORD}) for a in (second, third))
    )
    assert sorted(answer.status_code for answer in answers) == [204, 409]


async def test_a_workspace_on_hold_is_not_deleted(api: Api, world: World, db: AsyncSession) -> None:
    alone = await api.create_workspace(world.editor, "Kept")
    await db.execute(
        update(Workspace)
        .where(Workspace.id == alone["id"])
        .values(settings=Workspace.settings.op("||")(text("'{\"legal_hold\": true}'::jsonb")))
    )
    await db.commit()
    assert (await delete(world.editor, 409))["code"] == "deletion.held"


# --- Who may, and how they confirm ---------------------------------------------------


async def test_it_asks_who_they_are(api: Api, world: World) -> None:
    missing = await world.editor.client.post("/auth/me/deletion", json={})
    assert (missing.status_code, missing.json()["code"]) == (403, "auth.reconfirmation_required")
    assert (await delete(world.editor, 422, password="wrong-password"))["code"] == (
        "auth.wrong_password"
    )
    secret, _ = await enrol(world.editor)
    await delete(world.editor, 204, code=code(secret, 1))
    assert await gone(world.editor)


async def test_who_signs_in_with_the_company_signs_in_again(world: World, db: AsyncSession) -> None:
    await db.execute(update(User).where(User.id == world.editor.id).values(password_hash=None))
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.editor.id)
        .values(created_at=UserSession.created_at - timedelta(minutes=11))
    )
    await db.commit()
    late = await world.editor.client.post("/auth/me/deletion", json={})
    assert (late.status_code, late.json()["code"]) == (403, "auth.recent_sign_in_required")
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.editor.id)
        .values(created_at=UserSession.created_at + timedelta(minutes=11))
    )
    await db.commit()
    done = await world.editor.client.post("/auth/me/deletion", json={})
    assert done.status_code == 204, done.text


async def test_no_token_deletes_an_account_and_the_app_does(api: Api, world: World) -> None:
    token, _ = await api.token(world.editor)
    for call in (token.get("/auth/me/deletion"), token.post("/auth/me/deletion", json={})):
        assert (await call).status_code == 403
    phone = await api.app(world.editor)
    done = await phone.post("/auth/me/deletion", json={"password": PASSWORD})
    assert done.status_code == 204, done.text
    assert await gone(world.editor)


async def test_a_guest_goes_too_and_learns_only_of_their_conversations(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.owner, world.general, "visitors", level_rank=0)
    hidden = await create_channel(world.owner, world.general, "staff", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "guest@example.com", channel)
    await join(world.editor, channel)
    await join(world.viewer, hidden)
    await post(world.editor, channel, "hello")
    await post(world.viewer, hidden, "hello")
    await delete(world.editor)
    await delete(world.viewer)
    seen = await guest.client.get(f"/workspaces/{world.acme}/deleted-people")
    assert seen.json() == [str(world.editor.id)]
    await delete(guest)
    assert await gone(guest)
