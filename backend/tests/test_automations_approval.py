"""Digests that wait for an editor's approval: prepared by the rule, published only once
their approver approves them before the deadline, never when rejected, expired or stale."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived
from syna.audit.models import AuditEvent
from syna.automations import actions, engine, publications
from syna.automations.models import (
    AutomationOutboundWrite,
    AutomationPageBlock,
    AutomationPublication,
    PublicationState,
    RunStatus,
)
from syna.db import SessionLocal
from syna.memory.models import (
    FactOrigin,
    MemoryItem,
    MemoryItemInputs,
    MemoryKind,
    ReviewStatus,
)
from syna.pages.models import Page
from syna.pages.realtime import rooms

from .automation_support import create_rule, install_model, only_defaults, run_due, runs_of
from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, option_id, update_row
from .messaging import create_channel
from .search_support import note
from .test_automations_channels import rule_messages
from .test_automations_living import citations, content, living_blocks
from .test_inbox import inbox
from .test_pages import create


async def channel_rule(world: World, channel: dict, approver: Actor, hours: int = 48) -> dict:
    return await create_rule(
        world.admin,
        world.acme,
        name="Customer update",
        trigger={"type": "manual"},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "title": "Friday update",
            "approval": {"approver_id": str(approver.id), "valid_hours": hours},
        },
    )


async def run(actor: Actor, rule: dict) -> None:
    assert (await actor.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()


async def drafts(rule: dict) -> list[AutomationPublication]:
    async with SessionLocal() as session:
        return list(
            await session.scalars(
                select(AutomationPublication)
                .where(AutomationPublication.rule_id == uuid.UUID(rule["id"]))
                .order_by(AutomationPublication.created_at)
            )
        )


async def audited(draft_id: uuid.UUID) -> list[tuple[str, str]]:
    async with SessionLocal() as session:
        return [
            (event.action, event.outcome)
            for event in await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.target_id == str(draft_id))
                .order_by(AuditEvent.created_at)
            )
        ]


async def test_a_channel_digest_is_posted_only_once_its_approver_approves_it(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    item = await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)

    assert await rule_messages(db, channel) == []
    [last] = await runs_of(rule["id"])
    assert last.status is RunStatus.SUCCEEDED
    assert last.skipped == {"awaiting_approval": 1}
    feed = await inbox(world.editor)
    [card] = feed["publications"]
    assert card["rule_name"] == "Customer update"
    assert card["title"] == "Friday update"
    assert card["target"] == "channel"
    assert card["destination"] == "customers"
    assert card["approver_id"] == str(world.editor.id)
    assert not card["withheld"]
    assert any("Roadmap" in statement["text"] for statement in card["statements"])
    assert str(item.id) in {i for s in card["statements"] for i in s["source_ids"]}
    counts = (await world.editor.client.get("/me/inbox/counts")).json()
    assert sum(row["approvals"] for row in counts) == 1
    approvals = await world.editor.client.get("/me/inbox", params={"kind": "approval"})
    assert [row["id"] for row in approvals.json()["publications"]] == [card["id"]]
    # Nobody else sees or decides it.
    assert not (await inbox(world.admin))["publications"]
    other = await world.admin.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert other.status_code == 404

    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json() == {"state": "published", "reason": None}
    [message] = await rule_messages(db, channel)
    assert "Friday update" in message.body
    assert f"[[memory:{item.id}]]" in message.body
    assert not (await inbox(world.editor))["publications"]
    again = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert again.status_code == 409
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.PUBLISHED
    assert draft.decided_by == world.editor.id
    assert await audited(draft.id) == [
        ("automation_publication.prepare", "success"),
        ("automation_publication.approve", "success"),
        ("automation_publication.publish", "success"),
    ]


async def test_a_rejected_draft_is_never_posted_and_a_new_run_replaces_a_waiting_one(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    await note(db, world.editor, world.general, "Launch", "Friday.", level_rank=0)
    await run(world.admin, rule)

    first, second = await drafts(rule)
    assert first.state is PublicationState.REPLACED
    assert second.state is PublicationState.PENDING
    [card] = (await inbox(world.editor))["publications"]
    assert card["id"] == str(second.id)
    # What the replaced draft told is not lost: the new one starts where it started.
    assert second.window_start == first.window_start
    told = " ".join(statement["text"] for statement in card["statements"])
    assert "Roadmap" in told
    assert "Launch" in told
    rejected = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/reject")
    assert rejected.status_code == 204, rejected.text
    assert await rule_messages(db, channel) == []
    assert not (await inbox(world.editor))["publications"]
    assert (
        await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    ).status_code == 409
    assert await audited(second.id) == [
        ("automation_publication.prepare", "success"),
        ("automation_publication.reject", "success"),
    ]
    assert await audited(first.id) == [
        ("automation_publication.prepare", "success"),
        ("automation_publication.replace", "success"),
    ]


async def test_a_replacing_draft_keeps_what_the_waiting_one_told_beyond_its_limit(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Customer update",
        trigger={"type": "manual"},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "max_items": 1,
            "approval": {"approver_id": str(world.editor.id)},
        },
    )
    first = await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    second = await note(db, world.editor, world.general, "Launch", "Friday.", level_rank=0)
    await run(world.admin, rule)

    replaced, waiting = await drafts(rule)
    assert replaced.state is PublicationState.REPLACED
    cited = {item for _, sources in waiting.statements for item in sources}
    assert {str(first.id), str(second.id)} <= cited


async def test_a_rule_keeps_one_waiting_draft_at_most(world: World, db: AsyncSession) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [draft] = await drafts(rule)
    async with SessionLocal() as session:
        copy = {
            column.key: getattr(draft, column.key)
            for column in AutomationPublication.__table__.columns
            if column.key not in ("id", "created_at")
        }
        session.add(AutomationPublication(**copy))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_an_expired_draft_can_no_longer_be_approved(world: World, db: AsyncSession) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor, hours=1)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [draft] = await drafts(rule)
    assert abs(draft.expires_at - draft.created_at - timedelta(hours=1)) < timedelta(minutes=1)
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationPublication)
            .where(AutomationPublication.id == draft.id)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()

    assert not (await inbox(world.editor))["publications"]
    response = await world.editor.client.post(f"/me/inbox/publications/{draft.id}/approve")
    assert response.status_code == 409
    assert response.json()["code"] == "inbox.publication_expired"
    assert await rule_messages(db, channel) == []
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.EXPIRED
    assert await audited(draft.id) == [
        ("automation_publication.prepare", "success"),
        ("automation_publication.expire", "success"),
    ]


async def test_a_deadline_passing_while_the_approver_is_checked_refuses_the_approval(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    require_editor = publications._require_editor

    async def slow(session, approver, draft):
        await require_editor(session, approver, draft)
        # The deadline passes while the approver's role is looked up.
        draft.expires_at = datetime.now(UTC)

    monkeypatch.setattr(publications, "_require_editor", slow)
    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "inbox.publication_expired"
    assert await rule_messages(db, channel) == []
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.EXPIRED
    assert draft.decided_at is not None
    assert draft.decided_at >= draft.expires_at


async def test_the_tick_closes_drafts_past_their_deadline(world: World, db: AsyncSession) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [draft] = await drafts(rule)
    async with SessionLocal() as session:
        assert await publications.expire_due(session) == 0
        await session.execute(
            update(AutomationPublication)
            .where(AutomationPublication.id == draft.id)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        assert await publications.expire_due(session) == 1
        await session.commit()
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.EXPIRED
    assert ("automation_publication.expire", "success") in await audited(draft.id)


async def test_changing_the_rule_withdraws_its_waiting_draft(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    changed = await world.admin.client.patch(
        f"/automation-rules/{rule['id']}",
        json={"action": {**rule["action"], "title": "Monday update"}},
    )
    assert changed.status_code == 200, changed.text

    assert not (await inbox(world.editor))["publications"]
    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.status_code == 409
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.WITHDRAWN
    assert ("automation_publication.withdraw", "success") in await audited(draft.id)


async def test_an_approver_who_no_longer_edits_the_destination_cannot_approve(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    assert (await world.owner.client.patch(member, json={"role": "viewer"})).status_code == 200

    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "inbox.publication_not_editor"
    assert await rule_messages(db, channel) == []
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.PENDING
    rejected = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/reject")
    assert rejected.status_code == 204, rejected.text


async def test_a_draft_of_a_disabled_rule_is_not_published(world: World, db: AsyncSession) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    disabled = await world.admin.client.patch(
        f"/automation-rules/{rule['id']}", json={"enabled": False}
    )
    assert disabled.status_code == 200, disabled.text

    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.json() == {"state": "failed", "reason": "rule_changed"}
    assert await rule_messages(db, channel) == []
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.FAILED
    assert ("automation_publication.publish", "failure") in await audited(draft.id)


async def test_a_draft_whose_triggering_item_no_longer_matches_is_not_published(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    await create_rule(
        world.admin,
        world.acme,
        name="Outages",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"text_contains": "OUTAGE"},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "approval": {"approver_id": str(world.editor.id)},
        },
    )
    item = await note(db, world.editor, world.general, "Status", "Outage in Milan.", level_rank=0)
    await run_due()
    [card] = (await inbox(world.editor))["publications"]
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem).where(MemoryItem.id == item.id).values(body="All clear in Milan.")
        )
        await session.commit()

    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.json() == {"state": "failed", "reason": "sources_changed"}, response.text
    assert await rule_messages(db, channel) == []


async def test_a_draft_whose_triggering_item_turns_out_an_echo_is_not_published(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .connection_fakes import install
    from .test_connections_api import create as create_connection

    install(monkeypatch)
    await only_defaults(world.acme)
    connection = await create_connection(world.admin, world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Outages",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"text_contains": "OUTAGE"},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "approval": {"approver_id": str(world.editor.id)},
        },
    )
    item = await note(db, world.editor, world.general, "Status", "Outage in Milan.", level_rank=0)
    await run_due()
    [card] = (await inbox(world.editor))["publications"]
    # It is what a rule wrote in its source, imported back: a run would not start for it.
    url = "https://tracker.example.com/notes/1"
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem)
            .where(MemoryItem.id == item.id)
            .values(connection_id=uuid.UUID(connection["id"]), url=url)
        )
        session.add(
            AutomationOutboundWrite(
                workspace_id=item.workspace_id,
                rule_id=uuid.UUID(rule["id"]),
                connection_id=uuid.UUID(connection["id"]),
                url=url,
            )
        )
        await session.commit()

    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.json() == {"state": "failed", "reason": "sources_changed"}, response.text
    assert await rule_messages(db, channel) == []


async def test_what_started_a_draft_keeps_meeting_the_rule_while_it_is_published(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Outages",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"labels": ["outage"]},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "approval": {"approver_id": str(world.editor.id)},
        },
    )
    item = await note(db, world.editor, world.general, "Status", "Down in Milan.", level_rank=0)
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem).where(MemoryItem.id == item.id).values(labels=["outage"])
        )
        await session.commit()
    await engine.run_rule(rule_id=uuid.UUID(rule["id"]), trigger="memory_item", item_id=item.id)
    [card] = (await inbox(world.editor))["publications"]
    publish = actions.publish_draft
    waited = []

    async def relabelled_meanwhile(*args, **kwargs):
        # Its label is taken off while the digest is posted.
        waited.append(
            await blocked("UPDATE memory_items SET labels = '{}' WHERE id = :id", id=item.id)
        )
        return await publish(*args, **kwargs)

    monkeypatch.setattr(actions, "publish_draft", relabelled_meanwhile)
    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")

    assert approved.json() == {"state": "published", "reason": None}, approved.text
    assert waited == [True]


async def test_the_page_that_started_a_draft_keeps_its_place_while_it_is_published(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    ops = (await api.create_project(world.owner, world.acme, "Ops"))["id"]
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    status = await create(world.admin, ops, "Status")
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Status",
        trigger={"type": "page", "page_id": status["id"]},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "approval": {"approver_id": str(world.editor.id)},
        },
    )
    await note(db, world.admin, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run_due()
    await engine.run_rule(
        rule_id=uuid.UUID(rule["id"]), trigger="page", page_id=uuid.UUID(status["id"])
    )
    [card] = (await inbox(world.editor))["publications"]
    publish = actions.publish_draft
    waited = []

    async def changed_meanwhile(*args, **kwargs):
        # The page is moved out of reach, and its mirror changed, while the digest is posted.
        waited.append(
            await blocked(
                "UPDATE projects SET name = name WHERE id = :id",
                id=uuid.UUID(ops),
            )
        )
        waited.append(
            await blocked(
                "UPDATE memory_items SET labels = '{}' WHERE kind = 'page' AND external_id = :id",
                id=status["id"],
            )
        )
        return await publish(*args, **kwargs)

    monkeypatch.setattr(actions, "publish_draft", changed_meanwhile)
    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")

    assert approved.json() == {"state": "published", "reason": None}, approved.text
    assert waited == [True, True]


async def test_a_rule_change_waits_for_the_publication_in_progress(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    writing, release = asyncio.Event(), asyncio.Event()
    publish = actions.publish_draft

    async def held(*args, **kwargs):
        writing.set()
        await release.wait()
        return await publish(*args, **kwargs)

    monkeypatch.setattr(actions, "publish_draft", held)
    approving = asyncio.create_task(
        world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    )
    await asyncio.wait_for(writing.wait(), 10)
    disabling = asyncio.create_task(
        world.admin.client.patch(f"/automation-rules/{rule['id']}", json={"enabled": False})
    )
    await asyncio.sleep(0.5)
    waited = not disabling.done()
    release.set()
    approved, disabled = await asyncio.wait_for(asyncio.gather(approving, disabling), 20)
    assert waited
    assert approved.json() == {"state": "published", "reason": None}, approved.text
    assert disabled.status_code == 200, disabled.text
    assert len(await rule_messages(db, channel)) == 1


async def test_a_page_moved_during_its_publication_moves_once_it_is_written(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    added = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.editor.id), "role": "viewer"},
    )
    assert added.status_code == 201, added.text
    page = await create(world.admin, world.general, "Customer page")
    # A rule of the whole workspace: no project of its own is held by its publication.
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Customer page",
        trigger={"type": "manual"},
        action={
            "type": "digest",
            "page_id": page["id"],
            "approval": {"approver_id": str(world.editor.id)},
        },
    )
    await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    writing, release = asyncio.Event(), asyncio.Event()
    publish = actions.publish_draft

    async def held(*args, **kwargs):
        writing.set()
        await release.wait()
        return await publish(*args, **kwargs)

    monkeypatch.setattr(actions, "publish_draft", held)
    approving = asyncio.create_task(
        world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    )
    await asyncio.wait_for(writing.wait(), 10)
    # To a project where the approver only reads it.
    moving = asyncio.create_task(
        world.owner.client.post(
            f"/pages/{page['id']}/move", json={"project_id": world.secret, "parent_id": None}
        )
    )
    await asyncio.sleep(0.5)
    waited = not moving.done()
    release.set()
    approved, moved = await asyncio.wait_for(asyncio.gather(approving, moving), 20)
    assert waited
    assert approved.json() == {"state": "published", "reason": None}, approved.text
    assert moved.status_code < 300, moved.text


async def test_an_approval_that_ends_before_its_outcome_is_finished_once(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [draft] = await drafts(rule)

    async def ended(*args, **kwargs):
        raise RuntimeError("the worker stopped")

    monkeypatch.setattr(publications, "finish", ended)
    async with SessionLocal() as session:
        with pytest.raises(RuntimeError):
            await publications.approve(session, world.editor.principal, draft.id)
    monkeypatch.undo()
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.APPROVED
    assert await rule_messages(db, channel) == []

    # Approving again finishes it; the job left with the approval then finds it done.
    again = await world.editor.client.post(f"/me/inbox/publications/{draft.id}/approve")
    assert again.json() == {"state": "published", "reason": None}, again.text
    await run_due()
    assert len(await rule_messages(db, channel)) == 1
    assert [action for action, _ in await audited(draft.id)].count(
        "automation_publication.publish"
    ) == 1


async def test_the_job_of_an_approval_publishes_it_when_its_request_ended(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page")
    rule = await page_rule(world, page, world.editor)
    visible = await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await run(world.admin, rule)
    [draft] = await drafts(rule)

    async def ended(*args, **kwargs):
        raise RuntimeError("the worker stopped")

    monkeypatch.setattr(publications, "finish", ended)
    async with SessionLocal() as session:
        with pytest.raises(RuntimeError):
            await publications.approve(session, world.editor.principal, draft.id)
    monkeypatch.undo()
    await run_due()

    [draft] = await drafts(rule)
    assert draft.state is PublicationState.PUBLISHED
    assert citations((await content(world.admin, page))["content"]) == {str(visible.id)}
    assert ("automation_publication.publish", "success") in await audited(draft.id)


async def test_a_draft_whose_source_was_raised_is_withheld_and_never_posted(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    item = await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    shown = (await inbox(world.editor))["revision"]
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem).where(MemoryItem.id == item.id).values(level_rank=20)
        )
        await session.commit()

    feed = await inbox(world.editor)
    [card] = feed["publications"]
    assert card["withheld"]
    assert card["statements"] == []
    # A page of the feed loaded before shows it no longer.
    assert feed["revision"] != shown
    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.json() == {"state": "failed", "reason": "sources_changed"}
    assert await rule_messages(db, channel) == []


async def test_a_draft_read_at_a_higher_level_than_its_source_has_now_stays_withheld(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    item = await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [draft] = await drafts(rule)
    # The source was read at a level the approver does not reach, and lowered since.
    read_then = [
        {**source, "level_rank": 20} if source["id"] == str(item.id) else source
        for source in draft.provenance
    ]
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationPublication)
            .where(AutomationPublication.id == draft.id)
            .values(provenance=read_then)
        )
        await session.commit()

    [card] = (await inbox(world.editor))["publications"]
    assert card["withheld"]
    assert card["statements"] == []
    response = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert response.json() == {"state": "failed", "reason": "sources_changed"}
    assert await rule_messages(db, channel) == []


async def test_a_channel_draft_keeps_the_level_its_sources_had_when_they_were_written_from(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    item = await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=10)
    write = actions._digest_statements

    async def lowered_meanwhile(*args, **kwargs):
        # Redacted and lowered while the digest is written from what it said before.
        async with SessionLocal() as session:
            await session.execute(
                update(MemoryItem).where(MemoryItem.id == item.id).values(level_rank=0)
            )
            await session.commit()
        return await write(*args, **kwargs)

    monkeypatch.setattr(actions, "_digest_statements", lowered_meanwhile)
    await run(world.admin, rule)

    [draft] = await drafts(rule)
    [read] = [source for source in draft.provenance if source["id"] == str(item.id)]
    assert read["level_rank"] == 10


async def test_a_page_digest_is_written_only_once_approved(world: World, db: AsyncSession) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page")
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Customer page",
        project_id=world.general,
        trigger={"type": "manual"},
        action={
            "type": "digest",
            "page_id": page["id"],
            "approval": {"approver_id": str(world.editor.id)},
        },
    )
    visible = await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await run(world.admin, rule)

    assert citations((await content(world.admin, page))["content"]) == set()
    [card] = (await inbox(world.editor))["publications"]
    assert card["target"] == "page"
    assert card["destination"] == "Customer page"
    assert card["title"] == "Customer page"
    assert card["project_slug"]
    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert approved.json() == {"state": "published", "reason": None}, approved.text
    assert citations((await content(world.admin, page))["content"]) == {str(visible.id)}


async def test_a_failed_store_of_an_approved_page_digest_leaves_nothing_to_write_later(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page")
    rule = await page_rule(world, page, world.editor)
    await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    receipt = publications._receipt
    failures = [RuntimeError("the store failed")]

    async def fails_once(*args, **kwargs):
        if failures:
            raise failures.pop()
        return await receipt(*args, **kwargs)

    monkeypatch.setattr(publications, "_receipt", fails_once)
    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert approved.json() == {"state": "failed", "reason": "failed"}, approved.text

    # A later save of the page writes nothing of it.
    await rooms.flush(uuid.UUID(page["id"]))
    stored = (await content(world.admin, page))["content"]
    assert citations(stored) == set()
    assert living_blocks(stored) == []
    [draft] = await drafts(rule)
    assert draft.state is PublicationState.FAILED
    assert [action for action, _ in await audited(draft.id)].count(
        "automation_publication.publish"
    ) == 1


async def page_rule(world: World, page: dict, approver: Actor, **action) -> dict:
    return await create_rule(
        world.admin,
        world.acme,
        name="Customer page",
        project_id=world.general,
        trigger={"type": "manual"},
        action={
            "type": "digest",
            "page_id": page["id"],
            "approval": {"approver_id": str(approver.id)},
            **action,
        },
    )


async def derived_fact(db: AsyncSession, world: World) -> tuple[MemoryItem, MemoryItem]:
    """A fact derived from a note that changed long ago: only the fact is in the digest."""
    upstream = await note(db, world.admin, world.general, "Contract", "Signed terms.")
    fact = await note(db, world.admin, world.general, "Renewal", "Renews in May.")
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem)
            .where(MemoryItem.id == upstream.id)
            .values(updated_at=datetime.now(UTC) - timedelta(days=30))
        )
        await session.execute(
            update(MemoryItem)
            .where(MemoryItem.id == fact.id)
            .values(
                kind=MemoryKind.FACT,
                origin=FactOrigin.MANUAL,
                review_status=ReviewStatus.APPROVED,
                item_type="fact",
            )
        )
        session.add(MemoryItemInputs(id=fact.id, input_ids=[upstream.id]))
        await session.commit()
    return upstream, fact


async def test_a_page_draft_keeps_what_its_digest_was_derived_from(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page")
    rule = await page_rule(world, page, world.editor)
    upstream, fact = await derived_fact(db, world)
    await run(world.admin, rule)

    [draft] = await drafts(rule)
    assert {fact.id, upstream.id} <= set(draft.input_ids)
    assert str(upstream.id) in {source["id"] for source in draft.provenance}
    assert not (await inbox(world.editor))["publications"][0]["withheld"]
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem).where(MemoryItem.id == upstream.id).values(level_rank=20)
        )
        await session.commit()
    [card] = (await inbox(world.editor))["publications"]
    assert card["withheld"]
    assert card["statements"] == []


async def test_a_page_draft_keeps_what_its_text_came_from_when_a_source_is_rebuilt_meanwhile(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page")
    rule = await page_rule(world, page, world.editor)
    upstream, fact = await derived_fact(db, world)
    other = await note(db, world.admin, world.general, "Invoice", "Paid in full.")
    write = actions._digest_statements

    async def rebuilt_meanwhile(*args, **kwargs):
        # The fact is derived again, from another source, while the digest is written.
        async with SessionLocal() as session:
            await session.execute(
                update(MemoryItem)
                .where(MemoryItem.id == other.id)
                .values(updated_at=datetime.now(UTC) - timedelta(days=30))
            )
            await session.execute(
                update(MemoryItemInputs)
                .where(MemoryItemInputs.id == fact.id)
                .values(input_ids=[other.id])
            )
            await session.commit()
        return await write(*args, **kwargs)

    monkeypatch.setattr(actions, "_digest_statements", rebuilt_meanwhile)
    await run(world.admin, rule)

    [draft] = await drafts(rule)
    assert upstream.id in draft.input_ids
    assert str(upstream.id) in {source["id"] for source in draft.provenance}


@pytest.mark.parametrize("target", ["page", "channel"])
async def test_a_draft_pairs_the_text_it_read_with_its_inputs_when_rebuilt_between_reads(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    await only_defaults(world.acme)
    if target == "page":
        page = await create(world.admin, world.general, "Customer page")
        rule = await page_rule(world, page, world.editor)
    else:
        channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
        rule = await channel_rule(world, channel, world.editor)
    upstream, fact = await derived_fact(db, world)
    other = await note(db, world.admin, world.general, "Invoice", "Paid in full.")
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem)
            .where(MemoryItem.id == other.id)
            .values(updated_at=datetime.now(UTC) - timedelta(days=30))
        )
        await session.commit()
    read_inputs = derived.all_inputs
    rebuilt = False

    async def rebuilt_between(session, ids):
        # The fact is rebuilt, its text and its inputs together, once its text was read.
        nonlocal rebuilt
        if fact.id in ids and not rebuilt:
            rebuilt = True
            async with SessionLocal() as other_session:
                await other_session.execute(
                    update(MemoryItem).where(MemoryItem.id == fact.id).values(title="Renewal off")
                )
                await other_session.execute(
                    update(MemoryItemInputs)
                    .where(MemoryItemInputs.id == fact.id)
                    .values(input_ids=[other.id])
                )
                await other_session.commit()
        return await read_inputs(session, ids)

    monkeypatch.setattr(derived, "all_inputs", rebuilt_between)
    await run(world.admin, rule)

    assert rebuilt
    [draft] = await drafts(rule)
    told = [text for text, sources in draft.statements if str(fact.id) in sources]
    assert told
    assert all("Renewal off" not in text for text in told)
    assert upstream.id in draft.input_ids
    assert other.id not in draft.input_ids
    assert str(other.id) not in {source["id"] for source in draft.provenance}


async def test_a_replacing_page_draft_keeps_what_the_waiting_one_told_beyond_its_limit(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page")
    rule = await page_rule(world, page, world.editor, max_items=1)
    first = await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await run(world.admin, rule)
    second = await note(db, world.admin, world.general, "Launch", "Friday.")
    await run(world.admin, rule)

    _, waiting = await drafts(rule)
    cited = {item for _, sources in waiting.statements for item in sources}
    assert {str(first.id), str(second.id)} <= cited


@pytest.mark.parametrize("target", ["page", "channel"])
async def test_a_replacing_draft_tells_what_the_waiting_one_told_that_its_model_left_out(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    await only_defaults(world.acme)
    if target == "page":
        page = await create(world.admin, world.general, "Customer page")
        rule = await page_rule(world, page, world.editor)
    else:
        channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
        rule = await channel_rule(world, channel, world.editor)
    first = await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.", level_rank=0)
    # Without a model, the waiting draft lists what changed.
    await run(world.admin, rule)
    second = await note(db, world.admin, world.general, "Launch", "Friday.", level_rank=0)
    model = install_model(monkeypatch)
    model.replies.append(
        json.dumps({"statements": [{"text": "Launch on Friday.", "source_ids": [str(second.id)]}]})
    )
    await run(world.admin, rule)

    replaced, waiting = await drafts(rule)
    assert replaced.state is PublicationState.REPLACED
    assert ["Launch on Friday.", [str(second.id)]] in waiting.statements
    assert ["Roadmap (note)", [str(first.id)]] in waiting.statements


async def test_a_replacing_draft_does_not_tell_what_the_waiting_one_only_derived_from(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page")
    rule = await page_rule(world, page, world.editor, max_items=1)
    upstream, fact = await derived_fact(db, world)
    async with SessionLocal() as session:
        # The note the fact derives from changed too, before it.
        await session.execute(
            update(MemoryItem)
            .where(MemoryItem.id == upstream.id)
            .values(updated_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await session.commit()
    await run(world.admin, rule)
    await run(world.admin, rule)

    first, waiting = await drafts(rule)
    assert first.state is PublicationState.REPLACED
    assert waiting.read_ids == [fact.id]
    assert upstream.id in waiting.input_ids
    cited = {item for _, sources in waiting.statements for item in sources}
    assert cited == {str(fact.id)}


@pytest.mark.parametrize("target", ["page", "channel"])
async def test_a_draft_is_not_published_once_what_it_read_leaves_the_rules_project(
    api: Api, world: World, db: AsyncSession, target: str
) -> None:
    await only_defaults(world.acme)
    sales = (await api.create_project(world.owner, world.acme, "Sales"))["id"]
    if target == "page":
        page = await create(world.admin, world.general, "Customer page")
        rule = await page_rule(world, page, world.editor)
    else:
        channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
        rule = await create_rule(
            world.admin,
            world.acme,
            name="Customer update",
            project_id=world.general,
            trigger={"type": "manual"},
            action={
                "type": "digest",
                "target": "channel",
                "conversation_id": channel["id"],
                "approval": {"approver_id": str(world.editor.id)},
            },
        )
    item = await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.", level_rank=0)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    # Still read by everyone where it goes, but no longer in the rule's project.
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem).where(MemoryItem.id == item.id).values(project_id=uuid.UUID(sales))
        )
        await session.commit()

    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert approved.json() == {"state": "failed", "reason": "sources_changed"}, approved.text
    if target == "channel":
        assert await rule_messages(db, channel) == []


async def test_a_draft_whose_destination_is_out_of_reach_names_nothing_but_can_be_rejected(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Acquisition plan")
    rule = await page_rule(world, page, world.editor)
    await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await run(world.admin, rule)
    async with SessionLocal() as session:
        await session.execute(
            update(Page).where(Page.id == uuid.UUID(page["id"])).values(level_rank=20)
        )
        await session.commit()

    [card] = (await inbox(world.editor))["publications"]
    for field in ("rule_id", "rule_name", "title", "destination_id", "destination"):
        assert card[field] is None, field
    assert card["withheld"]
    assert card["statements"] == []
    assert "Acquisition" not in str(card)
    rejected = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/reject")
    assert rejected.status_code == 204, rejected.text


async def test_the_audit_of_a_draft_is_listed_only_to_who_reads_its_channel(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.owner, world.general, "board", level_rank=30)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Board update",
        trigger={"type": "manual"},
        action={
            "type": "digest",
            "target": "channel",
            "conversation_id": channel["id"],
            "approval": {"approver_id": str(world.owner.id)},
        },
    )
    await note(db, world.owner, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.owner, rule)
    [draft] = await drafts(rule)

    def about(events: list[dict]) -> list[str]:
        return [event["action"] for event in events if event["target_id"] == str(draft.id)]

    assert about(await api.audit(world.owner, world.acme)) == ["automation_publication.prepare"]
    # The admin does not read the channel (clearance 20, channel at 30).
    assert about(await api.audit(world.admin, world.acme)) == []


async def test_the_audit_of_a_draft_is_not_listed_to_who_does_not_read_its_sources_as_read(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    channel = await create_channel(world.admin, world.general, "customers", level_rank=10)
    rule = await channel_rule(world, channel, world.editor)
    item = await note(db, world.editor, world.general, "Roadmap", "Q3 plan.", level_rank=0)
    await run(world.admin, rule)
    [draft] = await drafts(rule)

    def about(events: list[dict]) -> list[str]:
        return [event["action"] for event in events if event["target_id"] == str(draft.id)]

    assert about(await api.audit(world.admin, world.acme)) == ["automation_publication.prepare"]
    # Read at a level the admin does not reach (clearance 20), lowered since.
    read_then = [
        {**source, "level_rank": 30} if source["id"] == str(item.id) else source
        for source in draft.provenance
    ]
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationPublication)
            .where(AutomationPublication.id == draft.id)
            .values(provenance=read_then)
        )
        await session.commit()

    assert about(await api.audit(world.admin, world.acme)) == []
    assert about(await api.audit(world.owner, world.acme)) == ["automation_publication.prepare"]


async def test_a_refused_first_approval_leaves_the_page_as_it_was(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Customer page", level_rank=10)
    rule = await page_rule(world, page, world.editor)
    await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.", level_rank=10)
    await run(world.admin, rule)
    before = (await content(world.admin, page))["content"]
    # Its readers no longer all read the source.
    lowered = await world.admin.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    [card] = (await inbox(world.editor))["publications"]

    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert approved.json() == {"state": "failed", "reason": "sources_changed"}
    assert (await content(world.admin, page))["content"] == before
    assert living_blocks((await content(world.admin, page))["content"]) == []
    async with SessionLocal() as session:
        assert not list(
            await session.scalars(
                select(AutomationPageBlock).where(
                    AutomationPageBlock.rule_id == uuid.UUID(rule["id"])
                )
            )
        )


async def test_a_rows_digest_is_not_published_once_its_filter_property_is_gone(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    deals = await create_database(world.admin, world.general, "Deals")
    stage = await add_property(world.admin, deals, "Stage", "select", options=[{"name": "Open"}])
    await create_row(world.admin, deals, "Acme", values={stage["id"]: option_id(stage, "Open")})
    page = await create(world.admin, world.general, "Pipeline")
    rows = {
        "database_id": deals["id"],
        "filters": [
            {"property": stage["id"], "operator": "equals", "value": option_id(stage, "Open")}
        ],
    }
    rule = await page_rule(world, page, world.editor, rows=rows)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    before = (await content(world.admin, page))["content"]
    removed = await world.admin.client.delete(f"/databases/{deals['id']}/properties/{stage['id']}")
    assert removed.is_success, removed.text

    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert approved.json() == {"state": "failed", "reason": "rule_changed"}, approved.text
    assert (await content(world.admin, page))["content"] == before


async def test_a_rows_digest_is_not_published_once_a_row_it_tells_of_leaves_its_filter(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    deals = await create_database(world.admin, world.general, "Deals")
    stage = await add_property(
        world.admin, deals, "Stage", "select", options=[{"name": "Open"}, {"name": "Closed"}]
    )
    row = await create_row(
        world.admin, deals, "Acme", values={stage["id"]: option_id(stage, "Open")}
    )
    page = await create(world.admin, world.general, "Pipeline")
    rows = {
        "database_id": deals["id"],
        "filters": [
            {"property": stage["id"], "operator": "equals", "value": option_id(stage, "Open")}
        ],
    }
    rule = await page_rule(world, page, world.editor, rows=rows)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    before = (await content(world.admin, page))["content"]
    await update_row(world.admin, row, {stage["id"]: option_id(stage, "Closed")})

    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")
    assert approved.json() == {"state": "failed", "reason": "sources_changed"}, approved.text
    assert (await content(world.admin, page))["content"] == before


async def blocked(statement: str, **params: object) -> bool:
    """Whether the change waits for a lock held elsewhere."""
    async with SessionLocal() as session:
        await session.execute(text("SET LOCAL lock_timeout = '300ms'"))
        try:
            await session.execute(text(statement), params)
        except DBAPIError:
            return True
        finally:
            await session.rollback()
        return False


async def test_the_rows_a_digest_tells_of_keep_their_values_while_it_is_published(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    deals = await create_database(world.admin, world.general, "Deals")
    stage = await add_property(
        world.admin, deals, "Stage", "select", options=[{"name": "Open"}, {"name": "Closed"}]
    )
    row = await create_row(
        world.admin, deals, "Acme", values={stage["id"]: option_id(stage, "Open")}
    )
    page = await create(world.admin, world.general, "Pipeline")
    rows = {
        "database_id": deals["id"],
        "filters": [
            {"property": stage["id"], "operator": "equals", "value": option_id(stage, "Open")}
        ],
    }
    rule = await page_rule(world, page, world.editor, rows=rows)
    await run(world.admin, rule)
    [card] = (await inbox(world.editor))["publications"]
    publish = actions.publish_draft
    waited = []

    async def closing_meanwhile(*args, **kwargs):
        # The deal is closed while the digest is written.
        waited.append(
            await blocked(
                "UPDATE database_rows SET version = version + 1 WHERE id = :id",
                id=uuid.UUID(row["id"]),
            )
        )
        return await publish(*args, **kwargs)

    monkeypatch.setattr(actions, "publish_draft", closing_meanwhile)
    approved = await world.editor.client.post(f"/me/inbox/publications/{card['id']}/approve")

    assert approved.json() == {"state": "published", "reason": None}, approved.text
    assert waited == [True]


async def test_an_approver_is_a_member_who_reaches_the_destination(world: World) -> None:
    channel = await create_channel(world.admin, world.general, "board", level_rank=20)
    lobby = await create_channel(world.admin, world.general, "lobby", level_rank=0)
    page = await create(world.admin, world.general, "Weekly")
    base = {"name": "Digest", "trigger": {"type": "manual"}}
    cases = [
        (
            {
                "type": "digest",
                "target": "channel",
                "conversation_id": lobby["id"],
                "approval": {"approver_id": str(world.viewer.id)},
            },
            "approver_access",
        ),
        ({"type": "digest", "approval": {"approver_id": str(world.editor.id)}}, None),
        (
            {
                "type": "digest",
                "page_id": page["id"],
                "approval": {"approver_id": str(world.outsider.id)},
            },
            "unknown_approver",
        ),
        (
            {
                "type": "digest",
                "page_id": page["id"],
                "approval": {"approver_id": str(world.viewer.id)},
            },
            "approver_access",
        ),
        (
            {
                "type": "digest",
                "target": "channel",
                "conversation_id": channel["id"],
                "approval": {"approver_id": str(world.editor.id)},
            },
            "approver_access",
        ),
    ]
    for action, code in cases:
        response = await world.admin.client.post(
            f"/workspaces/{world.acme}/automation-rules", json={**base, "action": action}
        )
        assert response.status_code == 422, response.text
        expected = f"automation_rule.{code}" if code else "request.invalid"
        assert response.json()["code"] == expected, response.text
