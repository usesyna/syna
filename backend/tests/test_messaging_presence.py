"""Presence of the people of a workspace, custom status and typing indicators."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.messaging.models import UserStatus
from syna.realtime.models import RealtimeConnection

from .conftest import Actor, World
from .messaging import create_channel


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
        "/messaging/status", json={"text": " In a meeting ", "emoji": "📅", "expires_at": until}
    )

    assert status.json()["text"] == "In a meeting"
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


async def test_a_status_expires_or_is_cleared(world: World, db: AsyncSession) -> None:
    client = world.editor.client
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    assert (await client.get("/messaging/status")).json() is None
    assert (await client.put("/messaging/status", json={"text": "x" * 101})).status_code == 422
    assert (await client.put("/messaging/status", json={"emoji": "two words"})).status_code == 422
    expired = await client.put("/messaging/status", json={"text": "late", "expires_at": past})
    assert expired.status_code == 422
    assert (await client.put("/messaging/status", json={"text": "Lunch"})).json() == {
        "text": "Lunch",
        "emoji": "",
        "expires_at": None,
    }
    assert (await client.put("/messaging/status", json={"emoji": "🌴"})).json()["text"] == ""
    assert (await client.get("/messaging/status")).json()["emoji"] == "🌴"

    await db.execute(update(UserStatus).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    await db.commit()
    assert (await client.get("/messaging/status")).json() is None
    assert (await presence(world.owner, world.acme))[str(world.editor.id)]["status"] is None

    await client.put("/messaging/status", json={"text": "Back"})
    assert (await client.put("/messaging/status", json={})).json() is None  # empty clears
    await client.put("/messaging/status", json={"text": "Back again"})
    assert (await client.delete("/messaging/status")).status_code == 204
    assert (await client.get("/messaging/status")).json() is None


async def test_typing_is_sent_only_to_a_conversation_the_person_can_read(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    url = f"/conversations/{channel['id']}/typing"

    assert (await world.editor.client.post(url, json={})).status_code == 204
    assert (await world.admin.client.post(url, json={})).status_code == 204
    assert (await world.viewer.client.post(url, json={})).status_code == 404
    assert (await world.outsider.client.post(url, json={})).status_code == 404
