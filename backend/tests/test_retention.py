"""How long messages are kept: what goes, what stays, when, and what stops it."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.db import SessionLocal
from syna.memory.models import MemoryItem
from syna.messaging import messages as messaging
from syna.messaging import tasks as messaging_tasks
from syna.messaging.expunge import expunge
from syna.messaging.models import Conversation, Message, Notification, SavedMessage
from syna.pages.models import ContentDependency, Page
from syna.realtime.models import RealtimeEvent
from syna.retention import run, tasks
from syna.retention.models import MessageRetention
from syna.storage.models import Attachment

from .conftest import Actor, World
from .database_support import create_database
from .messaging import add_member, create_channel, history, mention, open_direct, post
from .search_support import run_jobs
from .test_pages import create as create_page

DAYS = 90
RULE = {"days": DAYS}


async def age(db: AsyncSession, *messages: dict, days: int = DAYS + 1) -> None:
    await db.execute(
        update(Message)
        .where(Message.id.in_([uuid.UUID(message["id"]) for message in messages]))
        .values(created_at=datetime.now(UTC) - timedelta(days=days))
    )
    await db.commit()


async def let_a_day_pass(db: AsyncSession) -> None:
    await db.execute(
        update(MessageRetention).values(starts_at=MessageRetention.starts_at - timedelta(hours=24))
    )
    await db.commit()


async def put(actor: Actor, path: str, body: dict, expect: int = 200) -> dict:
    response = await actor.client.put(path, json=body)
    assert response.status_code == expect, response.text
    return response.json()


async def turn_on(world: World, db: AsyncSession, *, wait: bool = False, **rule) -> dict:
    path = f"/workspaces/{world.acme}/retention"
    preview = await world.owner.client.post(f"{path}/preview", json=RULE | rule)
    assert preview.status_code == 200, preview.text
    out = await put(world.owner, path, RULE | rule | {"confirm": preview.json()["confirmation"]})
    if not wait:
        await let_a_day_pass(db)
    return out


async def settings(actor: Actor, workspace_id: str, **values) -> None:
    response = await actor.client.patch(f"/workspaces/{workspace_id}/settings", json=values)
    assert response.status_code == 200, response.text


async def bodies(actor: Actor, conversation: dict) -> list[str | None]:
    return [item["body"] for item in (await history(actor, conversation))["items"]]


async def schedule(actor: Actor, conversation: dict, body: str, **fields) -> dict:
    at = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    response = await actor.client.post(
        f"/conversations/{conversation['id']}/scheduled-messages",
        json={"body": body, "send_at": at, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def waiting(actor: Actor, conversation: dict) -> list[dict]:
    response = await actor.client.get(f"/conversations/{conversation['id']}/scheduled-messages")
    assert response.status_code == 200, response.text
    return response.json()


async def nightly() -> None:
    await tasks.nightly.func()
    await run_jobs()


@pytest.fixture
async def room(world: World) -> dict:
    return await create_channel(world.owner, world.general, "room", level_rank=0)


async def test_nothing_goes_without_a_rule(world: World, db: AsyncSession, room: dict) -> None:
    old = await post(world.editor, room, "old")
    await age(db, old, days=5000)
    shown = await world.owner.client.get(f"/workspaces/{world.acme}/retention")
    assert (shown.json()["days"], shown.json()["starts_at"]) == (None, None)
    async with SessionLocal() as session:
        assert await run.workspaces(session) == []
    assert await run.run(uuid.UUID(world.acme)) == 0
    assert await bodies(world.viewer, room) == ["old"]


async def test_old_messages_go_with_their_copies_and_the_audit_has_only_counts(
    world: World, db: AsyncSession, room: dict
) -> None:
    upload = await world.editor.client.post(
        f"/conversations/{room['id']}/attachments",
        files={"file": ("plan.txt", b"the secret plan", "text/plain")},
    )
    assert upload.status_code == 201, upload.text
    old = await post(
        world.editor,
        room,
        f"the secret plan {mention(world.owner)}",
        attachment_ids=[upload.json()["id"]],
    )
    await run_jobs()
    await age(db, old)
    await messaging_tasks.sync_memory.func(conversation_id=room["id"])
    assert await db.scalar(
        select(func.count()).where(
            MemoryItem.connection_id == uuid.UUID(room["id"]), MemoryItem.body.contains("secret")
        )
    )
    await post(world.editor, room, "new")
    await turn_on(world, db)
    await nightly()
    assert await bodies(world.viewer, room) == ["new"]
    assert await db.scalar(select(func.count()).select_from(Notification)) == 0
    assert not await db.scalar(
        select(func.count()).where(
            MemoryItem.connection_id == uuid.UUID(room["id"]), MemoryItem.body.contains("secret")
        )
    )
    file_id = uuid.UUID(upload.json()["id"])
    assert await db.scalar(select(Attachment.id).where(Attachment.id == file_id)) is None
    found = await world.owner.client.get(
        f"/workspaces/{world.acme}/messages/search", params={"q": "secret"}
    )
    assert "secret plan" not in found.text
    [entry] = await db.scalars(select(AuditEvent).where(AuditEvent.action == "retention.delete"))
    assert entry.details == {"messages": 1, "files": 1, "days": DAYS}
    assert (entry.target_id, entry.actor_user_id) == (room["id"], None)


async def test_the_first_run_waits_a_day_and_can_be_stopped(
    world: World, db: AsyncSession, room: dict
) -> None:
    old = await post(world.editor, room, "old")
    await age(db, old)
    out = await turn_on(world, db, wait=True)
    starts = datetime.fromisoformat(out["starts_at"])
    assert timedelta(hours=23) < starts - datetime.now(UTC) <= timedelta(hours=24)
    await nightly()
    assert await bodies(world.viewer, room) == ["old"]
    # Everybody in the conversation sees it coming.
    seen = await world.viewer.client.get(f"/conversations/{room['id']}/retention")
    assert (seen.json()["days"], seen.json()["starts_at"]) == (DAYS, out["starts_at"])
    # Stopping needs no typing.
    await put(world.owner, f"/workspaces/{world.acme}/retention", {"days": None})
    await let_a_day_pass(db)
    await nightly()
    assert await bodies(world.viewer, room) == ["old"]


async def test_pinned_saved_and_used_messages_are_kept_or_not_as_chosen(
    world: World, db: AsyncSession, room: dict
) -> None:
    tasks_db = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    pinned, saved, used, plain = [
        await post(world.editor, room, body) for body in ("pinned", "saved", "used", "plain")
    ]
    editor = world.editor.client
    assert (await editor.put(f"/messages/{pinned['id']}/pin")).status_code == 200
    assert (await editor.put(f"/messages/{saved['id']}/saved")).status_code < 300
    row = await editor.post(f"/messages/{used['id']}/rows", json={"database_id": tasks_db["id"]})
    assert row.status_code == 201, row.text
    await age(db, pinned, saved, used, plain)
    await turn_on(world, db)
    await nightly()
    assert await bodies(world.viewer, room) == ["pinned", "saved", "used"]

    path = f"/workspaces/{world.acme}/retention"
    # Keeping less is confirmed again, and waits again.
    less = RULE | {"keep_saved": False, "keep_used": False}
    assert (await put(world.owner, path, less, expect=409))["code"] == "retention.confirm"
    await turn_on(world, db, keep_saved=False, keep_used=False, wait=True)
    await nightly()
    assert await bodies(world.viewer, room) == ["pinned", "saved", "used"]
    await let_a_day_pass(db)
    await nightly()
    assert await bodies(world.viewer, room) == ["pinned"]
    assert await db.scalar(select(func.count()).select_from(SavedMessage)) == 0
    # The row is the work of who made it.
    rows = await editor.get(f"/database-rows/{row.json()['row_ids'][0]}")
    assert rows.status_code == 200, rows.text


async def test_the_preview_never_tells_what_others_saved_or_used(
    world: World, db: AsyncSession, room: dict
) -> None:
    """The count is the most that can go: nothing in it changes with what others keep."""
    old = [await post(world.editor, room, body) for body in ("saved", "used", "pinned", "plain")]
    await age(db, *old)
    saved, used, pinned, _ = old
    await world.viewer.client.put(f"/messages/{saved['id']}/saved")
    page = await create_page(world.editor, world.general, "Private notes")
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(page["id"]))
        .values(source_ids=[uuid.UUID(used["id"])])
    )
    await db.commit()
    await world.editor.client.put(f"/messages/{pinned['id']}/pin")
    base = f"/workspaces/{world.acme}/retention/preview"
    own = f"/conversations/{room['id']}/retention/preview"
    for keep in (True, False):
        rule = RULE | {"keep_saved": keep, "keep_used": keep}
        for path, body in ((base, rule), (own, {"rule": rule})):
            answer = await world.owner.client.post(path, json=body)
            assert answer.json()["messages"] == 3, answer.text
    everything = RULE | {"keep_pinned": False}
    assert (await world.owner.client.post(base, json=everything)).json()["messages"] == 4


async def test_what_a_page_was_written_from_is_kept_with_it(
    world: World, db: AsyncSession, room: dict
) -> None:
    said, other = [await post(world.editor, room, body) for body in ("said", "other")]
    await age(db, said, days=200)
    await age(db, other)
    await messaging_tasks.sync_memory.func(conversation_id=room["id"])
    source = await db.scalar(select(MemoryItem.id).where(MemoryItem.body.contains("said")))
    page = await create_page(world.editor, world.general, "Answer", level_rank=0)
    db.add(
        ContentDependency(
            workspace_id=uuid.UUID(world.acme),
            target_kind="page",
            target_id=uuid.UUID(page["id"]),
            source_ids=[source],
        )
    )
    await db.commit()
    await turn_on(world, db)
    await nightly()
    assert await bodies(world.viewer, room) == ["said"]
    assert (await world.viewer.client.get(f"/pages/{page['id']}")).status_code == 200


async def test_a_reply_that_goes_leaves_the_rest_of_its_day_alone(
    world: World, db: AsyncSession, room: dict
) -> None:
    other = await post(world.editor, room, "kept for the page")
    root = await post(world.editor, room, "a question")
    reply = await post(world.editor, room, "an answer", thread_root_id=root["id"])

    async def sync() -> dict[str, MemoryItem]:
        await messaging_tasks.sync_memory.func(conversation_id=room["id"])
        db.expire_all()
        items = await db.scalars(
            select(MemoryItem).where(MemoryItem.connection_id == uuid.UUID(room["id"]))
        )
        return {item.external_id.partition(":")[0]: item for item in items}

    before = await sync()
    assert "a question" not in before["day"].body
    page = await create_page(world.editor, world.general, "Answer", level_rank=0)
    db.add(
        ContentDependency(
            workspace_id=uuid.UUID(world.acme),
            target_kind="page",
            target_id=uuid.UUID(page["id"]),
            source_ids=[before["day"].id],
        )
    )
    await db.commit()
    async with SessionLocal() as session:
        conversation = await session.get(Conversation, uuid.UUID(room["id"]), with_for_update=True)
        await expunge(session, conversation, [uuid.UUID(reply["id"])], droppable=true())
        await session.commit()
    # What the page was written from is there, and so is the page.
    assert (await world.viewer.client.get(f"/pages/{page['id']}")).status_code == 200
    after = await sync()
    assert after.keys() == {"day"}
    assert after["day"].id == before["day"].id
    assert "a question" in after["day"].body
    assert "kept for the page" in after["day"].body
    # A message of the day that goes takes its text out of it at once.
    async with SessionLocal() as session:
        conversation = await session.get(Conversation, uuid.UUID(room["id"]), with_for_update=True)
        await expunge(session, conversation, [uuid.UUID(other["id"])], droppable=true())
        await session.commit()
    assert "kept for the page" not in " ".join(await db.scalars(select(MemoryItem.body)))
    assert "a question" in (await sync())["day"].body


async def test_what_was_just_answered_leaves_the_day_it_is_still_in(
    world: World, db: AsyncSession, room: dict
) -> None:
    root = await post(world.editor, room, "secretissimo")
    await messaging_tasks.sync_memory.func(conversation_id=room["id"])
    # The memory did not follow the first reply yet.
    reply = await post(world.editor, room, "an answer", thread_root_id=root["id"])
    async with SessionLocal() as session:
        conversation = await session.get(Conversation, uuid.UUID(room["id"]), with_for_update=True)
        ids = [uuid.UUID(id) for id in (root["id"], reply["id"])]
        await expunge(session, conversation, ids, droppable=true())
        await session.commit()
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 0


async def test_a_hold_stops_every_deletion(world: World, db: AsyncSession, room: dict) -> None:
    old = await post(world.editor, room, "old")
    page = (
        await world.editor.client.post(
            f"/projects/{world.general}/pages", json={"title": "Draft", "level_rank": 0}
        )
    ).json()
    await world.editor.client.delete(f"/pages/{page['id']}")
    await age(db, old)
    await turn_on(world, db)
    await settings(world.owner, world.acme, legal_hold=True)
    await nightly()
    assert await run.run(uuid.UUID(world.acme)) == 0
    assert await bodies(world.viewer, room) == ["old"]
    seen = await world.owner.client.get(f"/conversations/{room['id']}/retention")
    assert seen.json()["held"] is True

    for refused in (
        await world.editor.client.delete(f"/messages/{old['id']}"),
        await world.owner.client.post(f"/pages/{page['id']}/purge"),
    ):
        assert (refused.status_code, refused.json()["code"]) == (409, "workspace.keeps_everything")

    from syna.pages.service import purge_expired_trash

    later = datetime.now(UTC) + timedelta(days=400)
    async with SessionLocal() as session:
        assert await purge_expired_trash(session, now=later) == 0
    await settings(world.owner, world.acme, legal_hold=False)
    async with SessionLocal() as session:
        assert await purge_expired_trash(session, now=later) == 1
    await nightly()
    assert await bodies(world.viewer, room) == []


async def test_only_the_admins_learn_of_a_hold(world: World, db: AsyncSession, room: dict) -> None:
    message = await post(world.editor, room, "old")
    await turn_on(world, db)
    await settings(world.owner, world.acme, legal_hold=True)
    path = f"/conversations/{room['id']}/retention"
    shown = (await world.owner.client.get(path)).json()
    assert (shown["held"], shown["days"]) == (True, DAYS)
    for member in (world.editor, world.viewer):
        shown = (await member.client.get(path)).json()
        assert (shown["held"], shown["days"], shown["starts_at"]) == (None, None, None)
    refused = await world.editor.client.delete(f"/messages/{message['id']}")
    assert (refused.status_code, refused.json()["code"]) == (409, "workspace.keeps_everything")
    assert "hold" not in refused.json()["detail"]
    await settings(world.owner, world.acme, legal_hold=False)
    shown = (await world.viewer.client.get(path)).json()
    assert (shown["held"], shown["days"]) == (None, DAYS)


async def test_a_hold_turned_on_between_two_batches_stops_the_run(
    world: World, db: AsyncSession, room: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages = [await post(world.editor, room, str(number)) for number in range(5)]
    for position, message in enumerate(messages):
        await age(db, message, days=DAYS + 10 - position)
    await turn_on(world, db)
    monkeypatch.setattr(run, "BATCH", 2)

    async def hold_now(_seconds: float) -> None:
        await settings(world.owner, world.acme, legal_hold=True)

    monkeypatch.setattr(run.asyncio, "sleep", hold_now)
    assert await run.run(uuid.UUID(world.acme)) == 2
    assert await bodies(world.viewer, room) == ["2", "3", "4"]


async def test_what_is_pinned_or_saved_while_a_batch_starts_is_kept(
    world: World, db: AsyncSession, room: dict
) -> None:
    await turn_on(world, db)
    pinned, saved, gone = [await post(world.editor, room, text) for text in ("pin", "save", "go")]
    await age(db, pinned, saved, gone)
    async with SessionLocal() as other:
        await other.execute(
            update(Message)
            .where(Message.id == uuid.UUID(pinned["id"]))
            .values(pinned_at=datetime.now(UTC))
        )
        other.add(SavedMessage(user_id=world.viewer.id, message_id=uuid.UUID(saved["id"])))
        await other.flush()
        # The batch waits for the two rows; what it chose before is not true any more.
        batch = asyncio.create_task(run.run(uuid.UUID(world.acme)))
        await asyncio.sleep(0.5)
        assert not batch.done()
        await other.commit()
    assert await asyncio.wait_for(batch, 20) == 1
    assert await bodies(world.viewer, room) == ["pin", "save"]


@pytest.mark.parametrize("reply_expires", [True, False])
async def test_a_batch_waits_for_a_deletion_and_never_the_other_way_round(
    world: World, db: AsyncSession, room: dict, reply_expires: bool
) -> None:
    await turn_on(world, db)
    root = await post(world.editor, room, "question")
    reply = await post(world.editor, room, "answer", thread_root_id=root["id"])
    await age(db, root, *([reply] if reply_expires else []))
    async with SessionLocal() as deleting:
        message = await deleting.get_one(Message, uuid.UUID(reply["id"]))
        await messaging.share_conversation(deleting, message.conversation_id)
        await deleting.refresh(message, with_for_update=True)
        batch = asyncio.create_task(run.run(uuid.UUID(world.acme)))
        await asyncio.sleep(0.5)
        conversation = await deleting.get_one(Conversation, uuid.UUID(room["id"]))
        await messaging.remove_content(deleting, conversation, message)
        await deleting.commit()
    await asyncio.wait_for(batch, 20)
    assert not [body for body in await db.scalars(select(Message.body)) if body]


@pytest.mark.parametrize("edits", [True, False])
async def test_who_waits_for_a_batch_holds_none_of_its_messages(
    world: World, room: dict, edits: bool
) -> None:
    root = await post(world.editor, room, "question")
    reply = await post(world.editor, room, "answer", thread_root_id=root["id"])
    path, client = f"/messages/{reply['id']}", world.editor.client
    async with SessionLocal() as batch:
        await batch.get(Conversation, uuid.UUID(room["id"]), with_for_update=True)
        asked = asyncio.create_task(
            client.patch(path, json={"body": "changed"}) if edits else client.delete(path)
        )
        await asyncio.sleep(0.5)
        assert not asked.done()
        await batch.execute(select(Message.id).with_for_update(nowait=True))
        await batch.commit()
    assert (await asked).is_success


async def test_saving_what_was_just_deleted_is_not_found(
    world: World, db: AsyncSession, room: dict
) -> None:
    await turn_on(world, db)
    old = await post(world.editor, room, "old")
    await age(db, old)
    async with SessionLocal() as deleting:
        await deleting.execute(delete(Message).where(Message.id == uuid.UUID(old["id"])))
        asked = [
            asyncio.create_task(world.viewer.client.put(f"/messages/{old['id']}/{what}"))
            for what in ("saved", "pin")
        ]
        await asyncio.sleep(0.5)
        await deleting.commit()
    assert [(await answer).status_code for answer in asked] == [404, 404]


@pytest.mark.parametrize("by_hand", [False, True])
async def test_a_deleted_text_leaves_the_events_of_what_forwards_it(
    world: World, db: AsyncSession, room: dict, by_hand: bool
) -> None:
    other = await create_channel(world.owner, world.general, "other", level_rank=0)
    old = await post(world.editor, room, "secretissimo")
    forward = await world.editor.client.post(
        f"/messages/{old['id']}/forward", json={"conversation_id": other["id"], "body": "look"}
    )
    assert forward.status_code == 201, forward.text

    async def stored() -> list[str]:
        events = await db.scalars(select(RealtimeEvent).order_by(RealtimeEvent.seq))
        return [event.type for event in events if "secretissimo" in str(event.payload)]

    assert await stored()
    if by_hand:
        await world.editor.client.delete(f"/messages/{old['id']}")
    else:
        await age(db, old)
        await turn_on(world, db)
        await nightly()
    assert await stored() == []
    # Who has it open reads it again without the quote.
    subject = f"message:{forward.json()['id']}"
    [told] = await db.scalars(select(RealtimeEvent).where(RealtimeEvent.subject == subject))
    assert told.type == "message.updated"
    assert told.payload["message"]["forwarded"]["body"] is None
    assert await bodies(world.viewer, other) == ["look"]


async def test_a_conversation_has_a_rule_of_its_own(
    world: World, db: AsyncSession, room: dict
) -> None:
    other = await create_channel(world.owner, world.general, "other", level_rank=0)
    for conversation in (room, other):
        await age(db, await post(world.editor, conversation, "old"))
    path = f"/conversations/{room['id']}/retention"
    await turn_on(world, db)
    out = await put(world.owner, path, {"rule": {"days": None}})
    assert (out["own"], out["days"]) == (True, None)
    await nightly()
    assert await bodies(world.viewer, room) == ["old"]
    assert await bodies(world.viewer, other) == []
    shown = (await world.owner.client.get(f"/workspaces/{world.acme}/retention")).json()
    assert [item["name"] for item in shown["exceptions"]] == ["room"]

    # Following the workspace again deletes more: it is confirmed, and waits.
    assert (await put(world.owner, path, {"rule": None}, expect=409))["code"] == "retention.confirm"
    preview = (await world.owner.client.post(f"{path}/preview", json={"rule": None})).json()
    assert preview["messages"] == 1
    await put(world.owner, path, {"rule": None, "confirm": preview["confirmation"]})
    await nightly()
    assert await bodies(world.viewer, room) == ["old"]
    await let_a_day_pass(db)
    await nightly()
    assert await bodies(world.viewer, room) == []


async def test_direct_and_group_conversations_follow_the_workspace(
    world: World, db: AsyncSession
) -> None:
    direct = await open_direct(world.owner, world.acme, world.editor)
    group = await open_direct(world.owner, world.acme, world.editor, world.viewer)
    await age(db, await post(world.editor, direct, "theirs"), days=40)
    for conversation in (direct, group):
        path = f"/conversations/{conversation['id']}/retention"
        for rule in ({"days": 30}, {"days": None}):
            refused = await put(world.owner, path, {"rule": rule, "confirm": "Acme"}, expect=409)
            assert refused["code"] == "retention.as_workspace"
            preview = await world.owner.client.post(f"{path}/preview", json={"rule": rule})
            assert (preview.status_code, preview.json()["code"]) == (409, "retention.as_workspace")
        shown = (await world.owner.client.get(path)).json()
        assert (shown["own"], shown["days"]) == (False, None)
    await turn_on(world, db, days=30)
    assert (await world.editor.client.get(path)).json()["days"] == 30
    await nightly()
    assert await bodies(world.editor, direct) == []


async def test_a_rule_of_a_private_channel_is_seen_by_every_admin_without_its_name(
    world: World, db: AsyncSession, room: dict
) -> None:
    hidden = await create_channel(
        world.owner, world.general, "layoffs", level_rank=0, is_private=True
    )
    await add_member(world.owner, hidden, world.viewer)
    other = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "admin"}
    )
    assert other.status_code == 200, other.text
    base, path = f"/workspaces/{world.acme}/retention", f"/conversations/{hidden['id']}/retention"
    await turn_on(world, db)
    await put(world.owner, path, {"rule": {"days": None}})
    await put(world.owner, f"/conversations/{room['id']}/retention", {"rule": {"days": None}})

    mine = (await world.owner.client.get(base)).json()["exceptions"]
    assert {item["name"] for item in mine} == {"layoffs", "room"}
    answer = await world.editor.client.get(base)
    theirs = {item["name"]: item for item in answer.json()["exceptions"]}
    assert set(theirs) == {"room", None}
    assert (theirs[None]["conversation_id"], theirs[None]["days"]) == (None, None)
    log = await world.editor.client.get(f"/workspaces/{world.acme}/audit")
    changes = [
        item
        for item in log.json()["items"]
        if item["action"] == "retention.change" and item["metadata"].get("private_channel")
    ]
    assert [item["target_id"] for item in changes] == [world.acme]
    for text in (answer.text, log.text):
        assert "layoffs" not in text
        assert hidden["id"] not in text

    # Who is in it reads what changed, and who did it.
    items = (await history(world.viewer, hidden, system=True))["items"]
    told = [item["system"] for item in items if item["system"]][-1]
    assert (told["event"], told["actor_id"], told["to"]) == (
        "conversation.retention_changed",
        str(world.owner.id),
        None,
    )
    typed = (await world.owner.client.post(f"{path}/preview", json={"rule": None})).json()
    await put(world.owner, path, {"rule": None, "confirm": typed["confirmation"]})
    items = (await history(world.viewer, hidden, system=True))["items"]
    assert [item["system"]["to"] for item in items if item["system"]][-1] == DAYS
    # Saying the same again tells nobody.
    await put(world.owner, path, {"rule": None})
    assert len((await history(world.viewer, hidden, system=True))["items"]) == len(items)


async def test_only_admins_choose_and_the_preview_names_only_what_they_read(
    world: World, db: AsyncSession, room: dict
) -> None:
    hidden = await create_channel(
        world.editor, world.general, "layoffs", level_rank=0, is_private=True
    )
    direct = await open_direct(world.editor, world.acme, world.viewer)
    for conversation in (room, hidden, direct):
        await age(db, await post(world.editor, conversation, "old"))
    base = f"/workspaces/{world.acme}/retention"
    for client in (world.editor.client, world.viewer.client):
        assert (await client.get(base)).status_code == 403
        assert (await client.put(base, json=RULE)).status_code == 403
        assert (await client.post(f"{base}/preview", json=RULE)).status_code == 403
    own = f"/conversations/{hidden['id']}/retention"
    assert (await world.owner.client.get(own)).status_code == 404
    assert (await world.owner.client.put(own, json={"rule": RULE})).status_code == 404
    refused = await world.editor.client.put(own, json={"rule": RULE})
    assert (refused.status_code, refused.json()["code"]) == (403, "retention.admins_only")

    preview = await world.owner.client.post(f"{base}/preview", json=RULE)
    assert "layoffs" not in preview.text
    assert hidden["id"] not in preview.text
    assert [item["id"] for item in preview.json()["conversations"]] == [room["id"]]
    assert preview.json()["messages"] == 1
    assert (await put(world.owner, base, RULE, expect=409))["code"] == "retention.confirm"
    wrong = RULE | {"confirm": "yes"}
    assert (await put(world.owner, base, wrong, expect=409))["code"] == "retention.confirm"
    assert (await world.owner.client.put(base, json={"days": 7})).status_code == 422

    await turn_on(world, db)
    await nightly()
    # The rule is the one of the workspace: it holds where the admin is not, too.
    for conversation in (hidden, direct):
        assert await bodies(world.editor, conversation) == []
    # Nothing about a private conversation reaches the log an admin reads.
    events = (await world.owner.client.get(f"/workspaces/{world.acme}/audit")).text
    assert room["id"] in events
    assert hidden["id"] not in events
    assert direct["id"] not in events
    assert (await add_member(world.editor, hidden, world.owner)).status_code < 300


async def test_an_old_question_stays_as_a_placeholder_until_its_last_reply_goes(
    world: World, db: AsyncSession, room: dict
) -> None:
    root = await post(world.editor, room, "question")
    reply = await post(world.viewer, room, "answer", thread_root_id=root["id"])
    await age(db, root)
    await turn_on(world, db)
    await nightly()
    [placeholder] = (await history(world.viewer, room))["items"]
    assert (placeholder["body"], placeholder["reply_count"]) == (None, 1)
    await age(db, reply)
    await nightly()
    assert (await history(world.viewer, room))["items"] == []
    assert (
        await db.scalar(
            select(func.count()).where(Message.id.in_([uuid.UUID(m["id"]) for m in (root, reply)]))
        )
        == 0
    )


async def test_a_reply_that_waits_to_be_sent_survives_its_thread(
    world: World, db: AsyncSession, room: dict
) -> None:
    await turn_on(world, db)
    old = await post(world.owner, room, "question")
    later = await schedule(world.editor, room, "my long answer", thread_root_id=old["id"])
    await age(db, old)
    await nightly()
    assert await bodies(world.viewer, room) == []
    assert "question" not in set(await db.scalars(select(Message.body)))
    [kept] = await waiting(world.editor, room)
    assert (kept["id"], kept["body"], kept["thread_root_id"]) == (
        later["id"],
        "my long answer",
        old["id"],
    )
    # Once nothing waits, what was left of the thread goes too.
    await world.editor.client.delete(f"/scheduled-messages/{later['id']}")
    await nightly()
    assert await db.scalar(select(func.count()).select_from(Message)) == 0


async def test_other_workspaces_are_left_alone(world: World, db: AsyncSession, room: dict) -> None:
    second = await world.owner.client.post("/workspaces", json={"name": "Second"})
    assert second.status_code == 201, second.text
    projects = await world.owner.client.get(f"/workspaces/{second.json()['id']}/projects")
    there = await create_channel(world.owner, projects.json()[0]["id"], "there")
    for conversation in (room, there):
        await age(db, await post(world.owner, conversation, "old"))
    await turn_on(world, db)
    await nightly()
    assert await bodies(world.owner, room) == []
    assert await bodies(world.owner, there) == ["old"]
