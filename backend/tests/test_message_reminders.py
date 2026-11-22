"""Reminders are personal, become visible when due, and follow the target's live grants."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.messaging import reminders
from syna.messaging.models import Message, MessageReminder
from syna.notifications.models import Notification
from syna.workspaces.models import Project, Workspace

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, join, mention, post
from .test_guests import invite_guest
from .test_inbox import inbox
from .test_notifications import centre, kinds, total

REMINDER = "message_reminder"


async def set_reminder(actor: Actor, message: dict, seconds: int = 3600):
    due = datetime.now(UTC) + timedelta(seconds=seconds)
    return await actor.client.put(
        f"/messages/{message['id']}/reminder", json={"due_at": due.isoformat()}
    )


async def deliver(db: AsyncSession, actor: Actor, message: dict) -> None:
    reminder_id = await db.scalar(
        update(MessageReminder)
        .where(MessageReminder.user_id == actor.id, MessageReminder.message_id == message["id"])
        .values(due_at=func.now() - timedelta(seconds=1))
        .returning(MessageReminder.id)
    )
    assert reminder_id is not None
    await db.commit()
    await reminders.deliver(db, reminder_id)
    await db.commit()
    await reminders.deliver(db, reminder_id)
    await db.commit()


async def test_a_private_reminder_opens_the_exact_reply_without_an_inbox_entry(world, db):
    author, reader = world.editor, world.viewer
    channel = await create_channel(author, world.general, "launch", level_rank=0)
    root = await post(author, channel, "Release plan")
    reply = await post(author, channel, "Exact reply", thread_root_id=root["id"])
    later = await post(author, channel, "Later reply", thread_root_id=root["id"])
    assert (await inbox(reader))["notices"] == []
    assert await kinds(reader) == []

    assert (await set_reminder(reader, reply, seconds=-1)).status_code == 422
    assert (await set_reminder(reader, reply)).status_code == 200
    reminder_id = await db.scalar(select(MessageReminder.id))
    assert (await set_reminder(reader, reply, seconds=7200)).status_code == 200
    assert list(await db.scalars(select(MessageReminder.id))) == [reminder_id]
    await reminders.deliver(db, reminder_id)
    await db.commit()
    assert await total(reader) == 0

    await deliver(db, reader, reply)
    [notice] = (await centre(reader))["items"]
    assert notice["kind"] == REMINDER
    assert notice["actor_id"] is None
    assert notice["excerpt"] == "Exact reply"
    assert notice["path"].endswith(f"/c/{channel['id']}/t/{root['id']}?message={reply['id']}")
    thread = f"/messages/{root['id']}/thread"
    latest = await reader.client.get(thread, params={"limit": 1})
    assert [item["id"] for item in latest.json()["replies"]] == [later["id"]]
    anchored = await reader.client.get(thread, params={"limit": 1, "around": reply["id"]})
    assert [item["id"] for item in anchored.json()["replies"]] == [reply["id"]]
    assert anchored.json()["has_newer"]
    assert (await reader.client.get(thread, params={"around": root["id"]})).status_code == 404
    opened = await reader.client.post(
        "/messaging/notifications/read", json={"thread_root_id": root["id"]}
    )
    assert opened.json()["updated"] == 0
    assert await total(reader) == 1
    assert [item["id"] for item in (await inbox(reader))["notices"]] == [notice["id"]]
    assert await kinds(author) == []
    assert (
        await author.client.patch(f"/notifications/{notice['id']}", json={"read": True})
    ).status_code == 404

    # Opening a reminder or dismissing it does not prevent reminding again about the same reply.
    assert (
        await reader.client.patch(f"/notifications/{notice['id']}", json={"read": True})
    ).status_code == 200
    assert (await set_reminder(reader, reply)).status_code == 200
    await deliver(db, reader, reply)
    [new] = (await centre(reader))["items"]
    assert new["id"] != notice["id"]
    assert new["read_at"] is None


async def test_a_reminder_coexists_with_a_mention_and_ignores_conversation_mute(world, db):
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    await join(world.viewer, channel)
    message = await post(world.editor, channel, f"{mention(world.viewer)} look here")
    assert await kinds(world.viewer) == ["mention"]
    assert (await set_reminder(world.viewer, message)).status_code == 200
    await deliver(db, world.viewer, message)
    assert await kinds(world.viewer) == [REMINDER, "mention"]
    muted = await world.viewer.client.patch(
        f"/conversations/{channel['id']}/preferences", json={"muted": True}
    )
    assert muted.status_code == 200, muted.text
    assert REMINDER in await kinds(world.viewer)


@pytest.mark.parametrize("loss", ["audience", "clearance", "project", "workspace", "account"])
async def test_a_due_reminder_is_discarded_if_access_was_lost(world: World, db, loss):
    reader = world.viewer
    channel = await create_channel(
        world.admin, world.general, "launch", level_rank=0, is_private=loss == "audience"
    )
    if loss == "audience":
        assert (await add_member(world.admin, channel, reader)).status_code == 200
    message = await post(world.admin, channel, "Confidential plan")
    assert (await set_reminder(reader, message)).status_code == 200

    if loss == "audience":
        assert (
            await reader.client.post(f"/conversations/{channel['id']}/leave")
        ).status_code == 204
    elif loss == "clearance":
        assert (
            await world.admin.client.patch(
                f"/conversations/{channel['id']}", json={"level_rank": 20}
            )
        ).status_code == 200
    elif loss == "project":
        await db.execute(
            update(Project).where(Project.id == world.general).values(trashed_at=func.now())
        )
    elif loss == "workspace":
        await db.execute(
            update(Workspace).where(Workspace.id == world.acme).values(trashed_at=func.now())
        )
    else:
        await db.execute(update(User).where(User.id == reader.id).values(is_active=False))
    await db.commit()

    await deliver(db, reader, message)
    assert await db.scalar(select(func.count()).select_from(MessageReminder)) == 0
    assert await db.scalar(select(Notification.id).where(Notification.kind == REMINDER)) is None
    if loss == "account":
        await db.execute(update(User).where(User.id == reader.id).values(is_active=True))
        await db.commit()
    else:
        assert (await set_reminder(reader, message)).status_code == 404
    assert REMINDER not in await kinds(reader)
    assert all(notice["kind"] != REMINDER for notice in (await inbox(reader))["notices"])


async def test_a_guest_can_be_reminded_only_of_their_own_readable_messages(api: Api, world, db):
    channel = await create_channel(world.owner, world.general, "guest-channel", level_rank=0)
    hidden = await create_channel(world.owner, world.general, "members-channel", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "guest@example.com", channel)
    allowed = await post(world.owner, channel, "Visible to the guest")
    denied = await post(world.owner, hidden, "Only for members")
    assert (await set_reminder(guest, denied)).status_code == 404
    assert (await set_reminder(guest, allowed)).status_code == 200
    await deliver(db, guest, allowed)
    assert REMINDER in await kinds(guest)
    assert REMINDER not in await kinds(world.owner)
    assert (await guest.client.post(f"/conversations/{channel['id']}/leave")).status_code == 204
    assert REMINDER not in await kinds(guest)
    assert await total(guest) == 0


async def test_derived_content_and_private_page_references_are_checked_after_delivery(world, db):
    reader = world.viewer
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    page = await world.editor.client.post(
        f"/projects/{world.general}/pages",
        json={"title": "Private roadmap", "level_rank": 0, "private": True},
    )
    assert page.status_code == 201, page.text
    message = await post(world.editor, channel, f"Read [[page:{page.json()['id']}]] later")
    assert (await set_reminder(reader, message)).status_code == 200
    await deliver(db, reader, message)
    [notice] = (await centre(reader))["items"]
    assert notice["excerpt"] == "Read  later"

    await db.execute(
        update(Message)
        .where(Message.id == message["id"])
        .values(integration={"input_ids": [str(uuid.uuid4())]})
    )
    await db.commit()
    assert await kinds(reader) == []
    assert await total(reader) == 0
    assert (await inbox(reader))["notices"] == []
    assert (await set_reminder(reader, message)).status_code == 404
