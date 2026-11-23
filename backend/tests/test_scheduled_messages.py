"""Scheduled messages: private to their author until sent, sent as them, or failed with a reason."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth import token_locks
from syna.auth.models import PersonalAccessToken
from syna.auth.token_locks import lock_tokens_for_change
from syna.config import get_settings
from syna.db import SessionLocal
from syna.limits import MAX_SCHEDULED_MESSAGES_PER_PERSON
from syna.messaging import scheduled
from syna.messaging.models import (
    Conversation,
    ConversationMember,
    ScheduledMessage,
    ScheduledState,
)
from syna.workspaces.models import WorkspaceMember

from .conftest import Actor, Api, World, wait_for_waiters, wait_until_blocked
from .messaging import add_member, create_channel, history, join, mention, open_direct


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


def later(minutes: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


async def schedule(actor: Actor, conversation: dict, body: str = "later", **fields) -> dict:
    response = await actor.client.post(
        f"/conversations/{conversation['id']}/scheduled-messages",
        json={"body": body, "send_at": later(), **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def run_due(db: AsyncSession, scheduled_id: str) -> None:
    await db.execute(
        update(ScheduledMessage)
        .where(ScheduledMessage.id == uuid.UUID(scheduled_id))
        .values(send_at=datetime.now(UTC) - timedelta(seconds=5))
    )
    await db.commit()
    await scheduled.send_due(uuid.UUID(scheduled_id))


async def test_a_scheduled_message_is_private_until_sent_then_posted_as_its_author(
    db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    item = await schedule(world.editor, channel, f"{mention(world.admin)} good morning")
    assert item["state"] == "pending"
    # Nobody else sees it: not in the history, not in their lists, not by id.
    assert (await history(world.admin, channel))["items"] == []
    assert (await world.admin.client.get(f"/scheduled-messages/{item['id']}")).status_code == 404
    listed = await world.admin.client.get(f"/conversations/{channel['id']}/scheduled-messages")
    assert listed.json() == []
    search = await world.admin.client.get(
        f"/workspaces/{world.acme}/messages/search", params={"q": "morning"}
    )
    assert search.json()["items"] == []
    mine = await world.editor.client.get(f"/workspaces/{world.acme}/scheduled-messages")
    assert [row["id"] for row in mine.json()] == [item["id"]]

    await run_due(db, item["id"])
    sent = (await world.editor.client.get(f"/scheduled-messages/{item['id']}")).json()
    assert sent["state"] == "sent"
    # The text is the message's from now on: editing or deleting it leaves no copy here.
    assert sent["body"] == ""
    stored = await db.scalar(
        select(ScheduledMessage.body).where(ScheduledMessage.id == uuid.UUID(item["id"]))
    )
    await db.commit()
    assert stored == ""
    [message] = (await history(world.admin, channel))["items"]
    assert (message["id"], message["author_id"]) == (sent["message_id"], str(world.editor.id))
    # The mention is notified when the message is posted, not before.
    kinds = [n["kind"] for n in (await world.admin.client.get("/notifications")).json()["items"]]
    assert kinds == ["mention"]


async def test_trash_after_selection_keeps_a_scheduled_send_pending(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await create_channel(world.editor, world.general, "delivery")
    item = await schedule(world.editor, channel, "Delivery when restored")
    item_id = uuid.UUID(item["id"])
    await _due(db, item["id"])
    task = {"task": scheduled.SEND_TASK}
    await db.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = :task"), task)
    await db.commit()

    selected, proceed = asyncio.Event(), asyncio.Event()
    send = scheduled.send

    async def pause_send(session: AsyncSession, row: ScheduledMessage) -> ScheduledMessage:
        selected.set()
        await proceed.wait()
        return await send(session, row)

    monkeypatch.setattr(scheduled, "send", pause_send)
    sending = asyncio.create_task(scheduled.send_due(item_id))
    endpoint = f"/trash/project/{world.general}"
    try:
        await asyncio.wait_for(selected.wait(), timeout=5)
        assert (await world.owner.client.post(endpoint, json={"name": "General"})).is_success
    finally:
        proceed.set()
        await asyncio.wait_for(sending, timeout=5)
    row = await db.get_one(ScheduledMessage, item_id, populate_existing=True)
    assert (row.state, row.failure) == (ScheduledState.PENDING, None)

    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    assert await db.scalar(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = :task"), task
    ) == {"scheduled_id": item["id"]}
    await scheduled.send_due(item_id)
    [message] = (await history(world.editor, channel))["items"]
    assert message["body"] == "Delivery when restored"


async def test_workspace_trash_waits_for_the_owners_scheduled_send(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await create_channel(world.owner, world.general, "delivery")
    item = await schedule(world.owner, channel)
    item_id = uuid.UUID(item["id"])
    await _due(db, item["id"])

    locked, proceed = asyncio.Event(), asyncio.Event()
    lock_tenancy = scheduled.permissions.lock_active_tenancy

    async def pause_with_tenancy_locked(*args, **kwargs):
        active = await lock_tenancy(*args, **kwargs)
        locked.set()
        await proceed.wait()
        return active

    monkeypatch.setattr(scheduled.permissions, "lock_active_tenancy", pause_with_tenancy_locked)
    async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
        sending = tasks.create_task(scheduled.send_due(item_id))
        await locked.wait()
        trashing = tasks.create_task(
            world.owner.client.post(
                f"/trash/workspace/{world.acme}",
                json={"name": "Acme", "confirm_last_company_workspace": True},
            )
        )
        await wait_for_waiters(1)
        assert not trashing.done()
        proceed.set()
        await sending
        trashed = await trashing

    assert trashed.is_success, trashed.text
    row = await db.get_one(ScheduledMessage, item_id)
    assert row.state is ScheduledState.SENT
    assert row.message_id is not None


async def test_send_now_leaves_the_failed_message_unchanged_when_trash_wins(
    api: Api, db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await create_channel(world.editor, world.general, "delivery")
    item = await schedule(world.editor, channel)
    assert (await world.editor.client.post(f"/conversations/{channel['id']}/archive")).is_success
    await run_due(db, item["id"])
    task = {"task": scheduled.SEND_TASK}
    await db.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = :task"), task)
    await db.commit()
    token, _ = await api.token(world.editor, include_conversations=True)

    selected, proceed = asyncio.Event(), asyncio.Event()
    get_mine = scheduled.get_mine

    async def pause_after_selection(*args, **kwargs):
        row = await get_mine(*args, **kwargs)
        assert (row.state, row.failure, row.token_id) == (ScheduledState.FAILED, "archived", None)
        selected.set()
        await proceed.wait()
        return row

    monkeypatch.setattr(scheduled, "get_mine", pause_after_selection)
    url = f"/scheduled-messages/{item['id']}/send"
    endpoint = f"/trash/project/{world.general}"
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        sending = tasks.create_task(token.post(url))
        await selected.wait()
        assert (await world.owner.client.post(endpoint, json={"name": "General"})).is_success
        proceed.set()
        assert (await sending).status_code == 404

    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    row = await db.get_one(ScheduledMessage, uuid.UUID(item["id"]))
    assert (row.state, row.failure, row.token_id) == (ScheduledState.FAILED, "archived", None)
    assert (
        await db.scalar(text("SELECT id FROM procrastinate_jobs WHERE task_name = :task"), task)
        is None
    )


async def test_edit_reschedule_send_now_and_cancel(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    item = await schedule(world.editor, channel)
    url = f"/scheduled-messages/{item['id']}"
    edited = await world.editor.client.patch(url, json={"body": "edited", "send_at": later(90)})
    assert (edited.json()["body"], edited.status_code) == ("edited", 200)
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    assert (await world.editor.client.patch(url, json={"send_at": past})).status_code == 422
    now = await world.editor.client.post(f"{url}/send")
    assert now.json()["state"] == "sent"
    assert (await world.editor.client.delete(url)).status_code == 409
    other = await schedule(world.editor, channel)
    assert (
        await world.editor.client.delete(f"/scheduled-messages/{other['id']}")
    ).status_code == 204
    assert (await world.editor.client.get(f"/scheduled-messages/{other['id']}")).status_code == 404


async def test_files_wait_with_the_scheduled_message(db: AsyncSession, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "files")
    upload = await world.editor.client.post(
        f"/conversations/{channel['id']}/attachments", files={"file": ("a.txt", b"hello")}
    )
    file_id = upload.json()["id"]
    item = await schedule(world.editor, channel, "", attachment_ids=[file_id])
    from syna.messaging import tasks

    await db.execute(
        update(scheduled.MessageAttachment)
        .where(scheduled.MessageAttachment.attachment_id == uuid.UUID(file_id))
        .values(created_at=datetime.now(UTC) - timedelta(days=2))
    )
    await db.commit()
    await tasks.purge_unposted_uploads.func()
    await run_due(db, item["id"])
    [message] = (await history(world.editor, channel))["items"]
    assert [file["id"] for file in message["attachments"]] == [file_id]


async def test_an_author_who_lost_access_gets_a_failure_and_nothing_is_posted(
    db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.admin, world.general, "board", is_private=True)
    assert (await add_member(world.admin, channel, world.editor)).status_code == 200
    item = await schedule(world.editor, channel, "the numbers are bad")
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204
    await run_due(db, item["id"])
    assert (await history(world.admin, channel))["items"] == []
    row = await db.scalar(
        select(ScheduledMessage).where(ScheduledMessage.id == uuid.UUID(item["id"]))
    )
    assert (row.state, row.failure) == ("failed", "no_access")
    # The author is told, without the name of the channel.
    [notification] = (await world.editor.client.get("/notifications")).json()["items"]
    assert notification["kind"] == "scheduled_message_failed"
    assert notification["place"] is None
    assert "board" not in str(notification)
    assert notification["path"].endswith("/c/scheduled")


async def test_tokens_reach_scheduled_messages_as_they_reach_their_conversations(
    api: Api, db: AsyncSession, world: World
) -> None:
    direct = await open_direct(world.editor, world.acme, world.viewer)
    waiting = await schedule(world.editor, direct, "a private word")
    channel = await create_channel(world.editor, world.general, "old", level_rank=10)
    item = await schedule(world.editor, channel)
    await world.editor.client.post(f"/conversations/{channel['id']}/archive")
    await run_due(db, item["id"])

    async def seen(client) -> tuple[list[str], list[str], int]:
        notified = (await client.get("/notifications")).json()["items"]
        listed = (await client.get(f"/workspaces/{world.acme}/scheduled-messages")).json()
        counted = (await client.get("/notifications/counts")).json()["total"]
        return [n["kind"] for n in notified], sorted(row["id"] for row in listed), counted

    assert await seen(world.editor.client) == (
        ["scheduled_message_failed"],
        sorted([waiting["id"], item["id"]]),
        1,
    )
    full, _ = await api.token(world.editor, include_conversations=True)
    assert (await seen(full))[0] == ["scheduled_message_failed"]
    # Without the option, nothing of a conversation: not what waits to be said in a channel.
    plain, _ = await api.token(world.editor)
    assert await seen(plain) == ([], [], 0)
    assert (await plain.get(f"/scheduled-messages/{item['id']}")).status_code == 404
    [failure] = (await world.editor.client.get("/notifications")).json()["items"]
    touched = await plain.patch(f"/notifications/{failure['id']}", json={"read": True})
    assert touched.status_code == 404
    assert (await plain.get(f"/scheduled-messages/{waiting['id']}")).status_code == 404
    # Capped below the channel's level: neither the channel nor the direct conversation.
    capped, _ = await api.token(world.editor, include_conversations=True, max_level_rank=0)
    assert await seen(capped) == ([], [], 0)
    assert (await capped.get(f"/scheduled-messages/{item['id']}")).status_code == 404


async def test_an_archived_conversation_fails_and_rescheduling_retries(
    db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "old")
    item = await schedule(world.editor, channel)
    await world.editor.client.post(f"/conversations/{channel['id']}/archive")
    await run_due(db, item["id"])
    failed = (await world.editor.client.get(f"/scheduled-messages/{item['id']}")).json()
    assert (failed["state"], failed["failure"]) == ("failed", "archived")
    await world.editor.client.post(f"/conversations/{channel['id']}/unarchive")
    again = await world.editor.client.patch(
        f"/scheduled-messages/{item['id']}", json={"send_at": later()}
    )
    assert again.json()["state"] == "pending"


async def test_there_is_a_limit_per_person(db: AsyncSession, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "many")
    for _ in range(MAX_SCHEDULED_MESSAGES_PER_PERSON):
        db.add(
            ScheduledMessage(
                workspace_id=uuid.UUID(world.acme),
                conversation_id=uuid.UUID(channel["id"]),
                author_id=world.editor.id,
                body="x",
                attachment_ids=[],
                send_at=datetime.now(UTC) + timedelta(days=1),
                state=ScheduledState.PENDING,
            )
        )
    await db.commit()
    response = await world.editor.client.post(
        f"/conversations/{channel['id']}/scheduled-messages",
        json={"body": "one more", "send_at": later()},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "scheduled_message.too_many"


async def test_a_message_scheduled_with_a_revoked_token_is_not_sent(
    api: Api, db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    client, created = await api.token(world.editor, include_conversations=True)
    response = await client.post(
        f"/conversations/{channel['id']}/scheduled-messages",
        json={"body": "from the script", "send_at": later()},
    )
    assert response.status_code == 201, response.text
    item = response.json()
    by_browser = await schedule(world.editor, channel, "from the browser")
    revoked = await world.editor.client.delete(f"/auth/tokens/{created['id']}")
    assert revoked.status_code == 204
    [audit] = await api.audit(world.owner, action="token.revoke")
    assert audit["metadata"]["unsent_scheduled_messages"] == 1

    await run_due(db, item["id"])
    await run_due(db, by_browser["id"])
    failed = (await world.editor.client.get(f"/scheduled-messages/{item['id']}")).json()
    assert (failed["state"], failed["failure"]) == ("failed", "no_access")
    sent = (await world.editor.client.get(f"/scheduled-messages/{by_browser['id']}")).json()
    assert sent["state"] == "sent"
    assert [m["body"] for m in (await history(world.editor, channel))["items"]] == [
        "from the browser"
    ]
    kinds = [n["kind"] for n in (await world.editor.client.get("/notifications")).json()["items"]]
    assert kinds == ["scheduled_message_failed"]
    # Sending it now from the browser is the person's own decision.
    now = await world.editor.client.post(f"/scheduled-messages/{item['id']}/send")
    assert now.json()["state"] == "sent", now.text


async def test_a_message_scheduled_with_an_expired_token_is_not_sent(
    api: Api, db: AsyncSession, world: World
) -> None:
    from syna.auth.models import PersonalAccessToken

    channel = await create_channel(world.editor, world.general, "launch")
    client, created = await api.token(world.editor, include_conversations=True)
    response = await client.post(
        f"/conversations/{channel['id']}/scheduled-messages",
        json={"body": "from the script", "send_at": later()},
    )
    assert response.status_code == 201, response.text
    await db.execute(
        update(PersonalAccessToken)
        .where(PersonalAccessToken.id == uuid.UUID(created["id"]))
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()
    await run_due(db, response.json()["id"])
    failed = (await world.editor.client.get(f"/scheduled-messages/{response.json()['id']}")).json()
    assert (failed["state"], failed["failure"]) == ("failed", "no_access")


async def _send_while_held(db: AsyncSession, holder: AsyncSession, scheduled_id: str) -> None:
    """Send the message while ``holder`` keeps the conversation locked, then let it commit."""
    await db.execute(
        update(ScheduledMessage)
        .where(ScheduledMessage.id == uuid.UUID(scheduled_id))
        .values(send_at=datetime.now(UTC) - timedelta(seconds=5))
    )
    await db.commit()
    sending = asyncio.create_task(scheduled.send_due(uuid.UUID(scheduled_id)))
    await wait_until_blocked(sending)
    assert not sending.done()
    await holder.commit()
    await sending


async def test_an_author_removed_while_the_send_waits_gets_nothing_posted(
    db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.admin, world.general, "board", is_private=True)
    assert (await add_member(world.admin, channel, world.editor)).status_code == 200
    item = await schedule(world.editor, channel, "the numbers are bad")

    async with SessionLocal() as holder:
        # As removing a member does: the conversation is locked, then the member goes.
        await holder.execute(
            select(Conversation.id)
            .where(Conversation.id == uuid.UUID(channel["id"]))
            .with_for_update(key_share=True)
        )
        await holder.execute(
            delete(ConversationMember).where(
                ConversationMember.conversation_id == uuid.UUID(channel["id"]),
                ConversationMember.user_id == world.editor.id,
            )
        )
        await _send_while_held(db, holder, item["id"])

    assert (await history(world.admin, channel))["items"] == []
    row = await db.scalar(
        select(ScheduledMessage).where(ScheduledMessage.id == uuid.UUID(item["id"]))
    )
    assert (row.state, row.failure) == ("failed", "no_access")


async def test_a_token_revoked_while_the_send_waits_posts_nothing(
    api: Api, db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    client, created = await api.token(world.editor, include_conversations=True)
    response = await client.post(
        f"/conversations/{channel['id']}/scheduled-messages",
        json={"body": "from the script", "send_at": later()},
    )
    assert response.status_code == 201, response.text

    async with SessionLocal() as holder:
        await holder.execute(
            select(Conversation.id)
            .where(Conversation.id == uuid.UUID(channel["id"]))
            .with_for_update(key_share=True)
        )

        async def revoke_then_release() -> None:
            async with SessionLocal() as revoker:
                await revoker.execute(
                    delete(PersonalAccessToken).where(
                        PersonalAccessToken.id == uuid.UUID(created["id"])
                    )
                )
                await revoker.commit()

        await db.execute(
            update(ScheduledMessage)
            .where(ScheduledMessage.id == uuid.UUID(response.json()["id"]))
            .values(send_at=datetime.now(UTC) - timedelta(seconds=5))
        )
        await db.commit()
        sending = asyncio.create_task(scheduled.send_due(uuid.UUID(response.json()["id"])))
        await wait_until_blocked(sending)
        assert not sending.done()
        await revoke_then_release()
        await holder.commit()
        await sending

    assert (await history(world.editor, channel))["items"] == []
    failed = (await world.editor.client.get(f"/scheduled-messages/{response.json()['id']}")).json()
    assert (failed["state"], failed["failure"]) == ("failed", "no_access")


async def _scheduled_with_a_token(api: Api, world: World, channel: dict) -> tuple[str, str]:
    """A message the editor's token scheduled in the channel: its id and the token's."""
    client, created = await api.token(world.editor, include_conversations=True)
    response = await client.post(
        f"/conversations/{channel['id']}/scheduled-messages",
        json={"body": "from the script", "send_at": later()},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"], created["id"]


async def _due(db: AsyncSession, scheduled_id: str) -> None:
    await db.execute(
        update(ScheduledMessage)
        .where(ScheduledMessage.id == uuid.UUID(scheduled_id))
        .values(send_at=datetime.now(UTC) - timedelta(seconds=5))
    )
    await db.commit()


async def test_a_token_expiring_while_the_send_waits_posts_nothing(
    api: Api, db: AsyncSession, world: World
) -> None:
    """Expiry is read from the clock once the send has its locks, not from the moment its
    transaction started."""
    channel = await create_channel(world.editor, world.general, "launch")
    scheduled_id, token_id = await _scheduled_with_a_token(api, world, channel)

    async with SessionLocal() as holder:
        await holder.execute(
            select(Conversation.id)
            .where(Conversation.id == uuid.UUID(channel["id"]))
            .with_for_update(key_share=True)
        )
        await _due(db, scheduled_id)
        sending = asyncio.create_task(scheduled.send_due(uuid.UUID(scheduled_id)))
        await wait_until_blocked(sending)
        assert not sending.done()
        async with SessionLocal() as other:
            await other.execute(
                update(PersonalAccessToken)
                .where(PersonalAccessToken.id == uuid.UUID(token_id))
                .values(expires_at=func.clock_timestamp())
            )
            await other.commit()
        await holder.commit()
        await sending

    assert (await history(world.editor, channel))["items"] == []
    failed = (await world.editor.client.get(f"/scheduled-messages/{scheduled_id}")).json()
    assert (failed["state"], failed["failure"]) == ("failed", "no_access")


@pytest.mark.parametrize("lock", ["advisory", "row"])
async def test_a_send_that_finds_a_busy_token_stays_pending_for_retry(
    api: Api, db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch, lock: str
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    scheduled_id, token_id = await _scheduled_with_a_token(api, world, channel)
    await _due(db, scheduled_id)
    stmt = select(PersonalAccessToken.id).where(PersonalAccessToken.id == uuid.UUID(token_id))
    lock_timeout = token_locks.lock_timeout
    monkeypatch.setattr(
        token_locks, "lock_timeout", lambda session, _: lock_timeout(session, "50ms")
    )
    async with SessionLocal.begin() as holder:
        if lock == "advisory":
            await lock_tokens_for_change(holder, stmt)
        else:
            await holder.execute(stmt.with_for_update())
        await scheduled.send_due(uuid.UUID(scheduled_id))
        pending = (await world.editor.client.get(f"/scheduled-messages/{scheduled_id}")).json()
        assert pending["state"] == "pending"
        assert (await history(world.editor, channel))["items"] == []

    await scheduled.send_due(uuid.UUID(scheduled_id))
    sent = (await world.editor.client.get(f"/scheduled-messages/{scheduled_id}")).json()
    assert sent["state"] == "sent"
    assert len((await history(world.editor, channel))["items"]) == 1


async def test_a_send_that_loses_a_deadlock_stays_pending_and_is_sent_again(
    api: Api, db: AsyncSession, world: World
) -> None:
    """Whatever ends a send in a deadlock, nothing is posted, the message stays pending and
    the next attempt decides. No change of a person's access crosses a send any more (a
    removal takes the membership first, as the send does), so the crossing is built by
    hand: a transaction that deletes the token, then takes the conversation, without the
    membership."""
    channel = await create_channel(world.editor, world.general, "core", is_private=True)
    scheduled_id, token_id = await _scheduled_with_a_token(api, world, channel)

    async with SessionLocal() as holder:
        await holder.execute(text("SET LOCAL deadlock_timeout = '10s'"))
        await holder.execute(
            delete(PersonalAccessToken).where(PersonalAccessToken.id == uuid.UUID(token_id))
        )
        await _due(db, scheduled_id)
        sending = asyncio.create_task(scheduled.send_due(uuid.UUID(scheduled_id)))
        await wait_until_blocked(sending)
        assert not sending.done()
        await holder.execute(
            select(Conversation.id)
            .where(Conversation.id == uuid.UUID(channel["id"]))
            .with_for_update(key_share=True)
        )
        await sending
        row = await db.scalar(
            select(ScheduledMessage.state).where(ScheduledMessage.id == uuid.UUID(scheduled_id))
        )
        assert row is ScheduledState.PENDING
        await holder.commit()

    assert (await history(world.editor, channel))["items"] == []
    await scheduled.send_due(uuid.UUID(scheduled_id))
    failed = (await world.editor.client.get(f"/scheduled-messages/{scheduled_id}")).json()
    assert (failed["state"], failed["failure"]) == ("failed", "no_access")


async def test_an_author_removed_from_the_workspace_while_the_send_starts_gets_nothing_posted(
    api: Api, db: AsyncSession, world: World
) -> None:
    """A token not bound to the workspace, in a public channel: removing the author neither
    revokes the token nor locks the channel. The send takes the author's membership first,
    so it waits for the removal, then finds no access."""
    channel = await create_channel(world.editor, world.general, "launch")
    scheduled_id, _ = await _scheduled_with_a_token(api, world, channel)

    async with SessionLocal() as holder:
        # As removing a member does: the membership is locked first, and goes.
        await holder.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                WorkspaceMember.user_id == world.editor.id,
            )
        )
        await _send_while_held(db, holder, scheduled_id)

    assert (await history(world.admin, channel))["items"] == []
    row = await db.scalar(
        select(ScheduledMessage).where(ScheduledMessage.id == uuid.UUID(scheduled_id))
    )
    assert (row.state, row.failure) == ("failed", "no_access")


@pytest.mark.parametrize("removal", ["workspace", "project"])
async def test_a_member_removal_asked_while_a_send_posts_waits_for_it(
    api: Api, db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch, removal: str
) -> None:
    """The send holds its locks and posts in a private channel; taking its author out of
    the workspace or of the channel's project, asked meanwhile, waits for the send, then
    goes through: the database ends neither, and nothing is posted after the removal."""
    project_id = world.general
    url = f"/workspaces/{world.acme}/members/{world.editor.id}"
    if removal == "project":
        project_id = (
            await api.create_project(world.owner, world.acme, "Labs", visibility="private")
        )["id"]
        added = await world.owner.client.post(
            f"/projects/{project_id}/members", json={"user_id": str(world.editor.id)}
        )
        assert added.status_code == 201, added.text
        url = f"/projects/{project_id}/members/{world.editor.id}"
    channel = await create_channel(world.editor, project_id, "core", is_private=True)
    scheduled_id, _ = await _scheduled_with_a_token(api, world, channel)
    post = scheduled.messages.post_message
    removing: list[asyncio.Task] = []

    async def removed_meanwhile(*args, **kwargs):
        removing.append(asyncio.create_task(world.owner.client.delete(url)))
        await wait_until_blocked(removing[0])
        assert not removing[0].done()
        return await post(*args, **kwargs)

    monkeypatch.setattr(scheduled.messages, "post_message", removed_meanwhile)
    await _due(db, scheduled_id)
    async with asyncio.timeout(20):
        await scheduled.send_due(uuid.UUID(scheduled_id))
        removed = await removing[0]

    assert removed.status_code == 204, removed.text
    row = await db.scalar(
        select(ScheduledMessage).where(ScheduledMessage.id == uuid.UUID(scheduled_id))
    )
    assert row.state is ScheduledState.SENT
