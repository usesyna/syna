"""Presence of the people of a workspace, custom status and typing indicators."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.db import SessionLocal
from syna.messaging import throttle
from syna.messaging.models import UserStatus
from syna.ratelimit import RateLimiter
from syna.realtime import presence as realtime_presence
from syna.realtime.models import RealtimeConnection

from .conftest import Actor, Api, World
from .messaging import create_channel, join
from .test_guests import invite_guest


async def presence(actor: Actor, workspace_id: str) -> dict[str, dict]:
    response = await actor.client.get(f"/workspaces/{workspace_id}/presence")
    assert response.status_code == 200, response.text
    return {item["user_id"]: item for item in response.json()}


async def test_presence_lists_the_members_of_the_workspace_with_their_status(
    world: World, db: AsyncSession
) -> None:
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.editor.id))
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.admin.id, active=False))
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.outsider.id))
    await db.commit()
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )
    until = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    status = await world.editor.client.put(
        "/auth/me/status", json={"text": " In a meeting ", "emoji": "📅", "expires_at": until}
    )

    assert status.json()["status"]["text"] == "In a meeting"
    listed = await presence(world.owner, world.acme)
    assert set(listed) == {str(world.owner.id), str(world.admin.id), str(world.editor.id)}
    assert [
        listed[str(actor.id)]["presence"] for actor in (world.owner, world.admin, world.editor)
    ] == [
        "offline",
        "away",
        "online",
    ]
    assert listed[str(world.editor.id)]["status"]["emoji"] == "📅"
    assert listed[str(world.admin.id)]["status"] is None
    # The editor is also in the other workspace: same person, same presence and status.
    elsewhere = await presence(world.outsider, world.other)
    assert elsewhere[str(world.editor.id)]["status"]["text"] == "In a meeting"
    assert elsewhere[str(world.outsider.id)]["presence"] == "online"
    assert (
        await world.outsider.client.get(f"/workspaces/{world.acme}/presence")
    ).status_code == 404
    assert (await world.viewer.client.get(f"/workspaces/{world.acme}/presence")).status_code == 404


async def my_status(actor: Actor) -> dict:
    response = await actor.client.get("/auth/me/status")
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_status_expires_or_is_cleared(world: World, db: AsyncSession) -> None:
    client = world.editor.client
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    assert await my_status(world.editor) == {
        "status": None,
        "away": False,
        "notifications_paused_until": None,
    }
    assert (await client.put("/auth/me/status", json={"text": "x" * 101})).status_code == 422
    assert (await client.put("/auth/me/status", json={"emoji": "two words"})).status_code == 422
    # One standard emoji: no custom emoji of a workspace, which a status cannot carry across.
    assert (await client.put("/auth/me/status", json={"emoji": ":party:"})).status_code == 422
    expired = await client.put("/auth/me/status", json={"text": "late", "expires_at": past})
    assert expired.status_code == 422
    assert (await client.put("/auth/me/status", json={"text": "Lunch"})).json()["status"] == {
        "text": "Lunch",
        "emoji": "",
        "expires_at": None,
    }
    assert (await client.put("/auth/me/status", json={"emoji": "🌴"})).json()["status"][
        "text"
    ] == ""
    assert (await my_status(world.editor))["status"]["emoji"] == "🌴"

    await db.execute(update(UserStatus).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    await db.commit()
    assert (await presence(world.owner, world.acme))[str(world.editor.id)]["status"] is None
    assert (await my_status(world.editor))["status"] is None
    # Past its end, the row is gone the next time the person looks.
    assert (await db.scalar(select(func.count()).select_from(UserStatus))) == 0

    await client.put("/auth/me/status", json={"text": "Back"})
    assert (await client.put("/auth/me/status", json={})).json()["status"] is None  # clears
    await client.put("/auth/me/status", json={"text": "Back again"})
    cleared = await client.delete("/auth/me/status")
    assert (cleared.status_code, cleared.json()["status"]) == (200, None)
    assert (await my_status(world.editor))["status"] is None


async def test_away_by_hand_shows_as_away_while_connected(world: World, db: AsyncSession) -> None:
    connection = RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.editor.id)
    db.add(connection)
    await db.commit()
    assert (await presence(world.owner, world.acme))[str(world.editor.id)]["presence"] == "online"

    away = await world.editor.client.put("/auth/me/away", json={"away": True})
    assert (away.status_code, away.json()["away"]) == (200, True)
    assert (await presence(world.owner, world.acme))[str(world.editor.id)]["presence"] == "away"
    # Offline stays offline.
    await db.delete(connection)
    await db.commit()
    assert (await presence(world.owner, world.acme))[str(world.editor.id)]["presence"] == "offline"
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.editor.id))
    await db.commit()
    assert (await my_status(world.editor))["away"] is True

    back = await world.editor.client.put("/auth/me/away", json={"away": False})
    assert back.json()["away"] is False
    assert (await presence(world.owner, world.acme))[str(world.editor.id)]["presence"] == "online"


async def test_presence_reannounces_after_the_user_lock_is_busy(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = world.editor.id
    hub_id, connection_id = uuid.uuid4(), uuid.uuid4()
    announcements = []
    publish = realtime_presence.publish_ephemeral

    async def capture(session, event, data, recipients):
        announcements.append((event, data))
        await publish(session, event, data, recipients)

    monkeypatch.setattr(realtime_presence, "publish_ephemeral", capture)
    async with SessionLocal.begin() as holder:
        await holder.execute(
            select(
                func.pg_advisory_xact_lock(
                    realtime_presence._PRESENCE_LOCK, func.hashtext(str(user_id))
                )
            )
        )
        async with asyncio.timeout(3), SessionLocal.begin() as other:
            await realtime_presence.connect(other, hub_id, connection_id, user_id)
        assert (await realtime_presence.presence_of(holder, [user_id]))[user_id] == "online"
        assert announcements == []
        async with asyncio.timeout(3):
            away = await world.editor.client.put("/auth/me/away", json={"away": True})
        assert (away.status_code, away.json()["code"]) == (503, "server.busy")
        assert away.headers["Retry-After"] == "1"
        repair = realtime_presence._announcement_tasks[user_id]

    async with asyncio.timeout(3):
        await repair
    assert announcements
    assert all(
        event == "presence.changed" and data == {"user_id": user_id, "presence": "online"}
        for event, data in announcements
    )
    async with SessionLocal.begin() as holder, asyncio.timeout(3):
        await holder.get(User, user_id, with_for_update=True)
        away = await world.editor.client.put("/auth/me/away", json={"away": True})
        assert (away.status_code, away.json()["code"]) == (503, "server.busy")
    away = await world.editor.client.put("/auth/me/away", json={"away": True})
    assert (away.status_code, away.json()["away"]) == (200, True)


async def test_only_a_browser_session_changes_status_away_or_the_pause(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One change allowed: a refused attempt must not use it.
    monkeypatch.setattr(throttle, "status_changes", RateLimiter(limit=1, window=60.0))
    client, _ = await api.token(world.editor)
    until = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    for method, path, body in (
        ("PUT", "/auth/me/status", {"text": "Lunch"}),
        ("DELETE", "/auth/me/status", None),
        ("PUT", "/auth/me/away", {"away": True}),
        ("PATCH", "/notifications/settings", {"paused_until": until}),
        ("PATCH", "/notifications/settings", {"paused_until": None, "email_enabled": True}),
    ):
        refused = await client.request(method, path, json=body)
        assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")
    shown = await my_status(world.editor)
    assert (shown["status"], shown["notifications_paused_until"]) == (None, None)
    # Other settings stay open to a token; the person still pauses from the browser.
    other = await client.patch("/notifications/settings", json={"email_delay_minutes": 30})
    assert other.status_code == 200, other.text
    paused = await world.editor.client.patch(
        "/notifications/settings", json={"paused_until": until}
    )
    assert paused.status_code == 200, paused.text


async def test_pausing_notifications_is_shown_to_the_people_who_see_the_person(
    world: World,
) -> None:
    until = datetime.now(UTC) + timedelta(hours=1)
    paused = await world.editor.client.patch(
        "/notifications/settings", json={"paused_until": until.isoformat()}
    )
    assert paused.status_code == 200, paused.text

    shown = (await presence(world.owner, world.acme))[str(world.editor.id)]
    assert datetime.fromisoformat(shown["notifications_paused_until"]) == until
    assert (
        datetime.fromisoformat((await my_status(world.editor))["notifications_paused_until"])
        == until
    )
    assert (await presence(world.owner, world.acme))[str(world.admin.id)][
        "notifications_paused_until"
    ] is None

    # A pause that ended is absent.
    past = datetime.now(UTC) - timedelta(minutes=1)
    await world.editor.client.patch("/notifications/settings", json={"paused_until": None})
    assert (await my_status(world.editor))["notifications_paused_until"] is None
    await world.admin.client.patch(
        "/notifications/settings", json={"paused_until": past.isoformat()}
    )
    assert (await presence(world.owner, world.acme))[str(world.admin.id)][
        "notifications_paused_until"
    ] is None


async def test_a_guest_sees_status_only_of_the_people_of_their_conversations(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    until = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    for actor in (world.editor, world.admin):
        await actor.client.put("/auth/me/status", json={"text": "Travelling", "emoji": "✈️"})
        await actor.client.patch("/notifications/settings", json={"paused_until": until})
    await guest.client.put("/auth/me/status", json={"text": "Reviewing", "emoji": "📝"})

    contacts = {
        contact["user_id"]: contact
        for contact in (await guest.client.get(f"/workspaces/{world.acme}/contacts")).json()
    }
    assert set(contacts) == {str(world.editor.id), str(guest.id)}
    assert contacts[str(world.editor.id)]["status"]["text"] == "Travelling"
    assert contacts[str(world.editor.id)]["notifications_paused_until"] is not None
    assert (await guest.client.get(f"/workspaces/{world.acme}/presence")).status_code == 403
    # The members of the workspace see the guest, as they do in the member list.
    listed = await presence(world.owner, world.acme)
    assert listed[str(guest.id)]["status"]["text"] == "Reviewing"
    # Nobody outside the workspace sees anything of it.
    assert str(guest.id) not in await presence(world.outsider, world.other)


async def test_a_guest_stops_seeing_the_people_of_a_channel_they_can_no_longer_read(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    url = f"/workspaces/{world.acme}/contacts"
    assert str(world.editor.id) in {c["user_id"] for c in (await guest.client.get(url)).json()}

    # Raised above the guest's clearance: the membership stays, the reading does not.
    raised = await world.admin.client.patch(
        f"/conversations/{channel['id']}", json={"level_rank": 20}
    )
    assert raised.status_code == 200, raised.text
    assert (await guest.client.get(f"/conversations/{channel['id']}")).status_code == 404
    # A colleague who joins afterwards is not shown either.
    await join(world.admin, channel)
    await world.admin.client.put("/auth/me/status", json={"text": "Travelling"})

    contacts = {c["user_id"] for c in (await guest.client.get(url)).json()}
    assert not contacts & {str(world.editor.id), str(world.admin.id)}
    for person in (world.editor, world.admin):
        direct = await guest.client.post(
            f"/workspaces/{world.acme}/direct-conversations", json={"user_ids": [str(person.id)]}
        )
        assert direct.status_code == 404, person.email


async def test_changing_status_too_often_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(throttle, "status_changes", RateLimiter(limit=3, window=60.0))
    client = world.editor.client
    for text in ("one", "two"):
        assert (await client.put("/auth/me/status", json={"text": text})).status_code == 200
    assert (await client.put("/auth/me/away", json={"away": True})).status_code == 200
    for refused in (
        await client.put("/auth/me/status", json={"text": "four"}),
        await client.put("/auth/me/away", json={"away": False}),
        await client.patch(
            "/notifications/settings",
            json={"paused_until": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
        ),
    ):
        assert (refused.status_code, refused.json()["code"]) == (429, "status.rate_limited")
        assert int(refused.headers["Retry-After"]) > 0
    # Other notification settings are not counted.
    other = await client.patch("/notifications/settings", json={"email_delay_minutes": 30})
    assert other.status_code == 200
    assert (await my_status(world.editor))["status"]["text"] == "two"


async def test_typing_is_sent_only_to_a_conversation_the_person_can_read(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    url = f"/conversations/{channel['id']}/typing"

    assert (await world.editor.client.post(url, json={})).status_code == 204
    assert (await world.admin.client.post(url, json={})).status_code == 204
    assert (await world.viewer.client.post(url, json={})).status_code == 404
    assert (await world.outsider.client.post(url, json={})).status_code == 404
