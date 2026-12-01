"""Counts and drill-downs use the same rolling window and reader scope."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, insert, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.db import engine
from syna.memory.models import FactOrigin, MemoryItem, MemoryKind, ReviewStatus, TrashReason
from syna.pages.models import Page, PageKind, PageRevisionAgent
from syna.pages.service import AgentRevision
from syna.workspaces.models import Project, Workspace

from .conftest import Actor, Api, Streams, World
from .database_support import create_database, create_row
from .mcp_support import connect, ok
from .messaging import create_channel
from .migration_support import run_migration
from .test_guests import invite_guest
from .test_memory_api import fact, imported
from .test_page_memory import mirror_of
from .test_pages import create, revision_block, store_revision_blocks, write


async def verify(actor: Actor, body: str, **fields) -> dict:
    item = await fact(actor, body, **fields)
    response = await actor.client.put(
        f"/memory/items/{item['id']}/verified", json={"verified": True}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def activity(actor: Actor, project: str, kind: str | None = None, **params) -> dict:
    path = f"/projects/{project}/activity"
    response = await actor.client.get(f"{path}/{kind}" if kind else path, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


async def test_seven_day_window_uses_edit_and_verification_dates(world: World, db: AsyncSession):
    reader = world.viewer
    owner = world.owner
    project = world.general
    rules = await owner.client.get(f"/workspaces/{world.acme}/automation-rules")
    assert rules.status_code == 200
    assert (
        next(rule for rule in rules.json() if rule["default_key"] == "weekly_digest")["state"]
        == "disabled"
    )
    assert await activity(reader, project) == {
        "pages_updated": 0,
        "facts_verified": 0,
        "refresh_after_ms": None,
    }

    parent = await create(owner, project, "Old handbook", level_rank=0)
    edited = await create(owner, project, "Policy", parent_id=parent["id"])
    earlier = await create(owner, project, "Checklist", level_rank=0)
    await create(owner, world.other_general, "Elsewhere", level_rank=0)
    await create(owner, project, "Confidential", level_rank=30)
    old = datetime.now(UTC) - timedelta(days=8)
    recent = datetime.now(UTC) - timedelta(days=6)
    await db.execute(
        update(Page)
        .where(Page.id.in_([uuid.UUID(parent["id"]), uuid.UUID(edited["id"])]))
        .values(created_at=old, updated_at=old)
    )
    await db.execute(
        update(Page).where(Page.id == uuid.UUID(earlier["id"])).values(updated_at=recent)
    )
    await db.commit()
    await write(owner, edited, "First edit this week.")
    await write(owner, edited, "Second edit this week.")

    verified = await verify(owner, "Provide receipts.", project_id=project, level_rank=0)
    stale = await verify(owner, "Use the prior policy.", project_id=project, level_rank=0)
    await fact(owner, "Never verified.", project_id=project, level_rank=0)
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == uuid.UUID(verified["id"]))
        .values(verified_at=recent, updated_at=old, occurred_at=old)
    )
    await db.execute(
        update(MemoryItem).where(MemoryItem.id == uuid.UUID(stale["id"])).values(verified_at=old)
    )
    await db.commit()

    summary = await activity(reader, project)
    delay = (recent + timedelta(days=7) - datetime.now(UTC)).total_seconds() * 1000
    assert summary.pop("refresh_after_ms") == pytest.approx(delay, abs=1000)
    assert summary == {"pages_updated": 2, "facts_verified": 1}
    first = await activity(reader, project, "pages", limit=1)
    assert [item["id"] for item in first["items"]] == [edited["id"]]
    assert first["next_cursor"]
    second = await activity(reader, project, "pages", limit=1, cursor=first["next_cursor"])
    assert [item["id"] for item in second["items"]] == [earlier["id"]]
    assert second["next_cursor"] is None
    facts = (await activity(reader, project, "facts"))["items"]
    assert [item["id"] for item in facts] == [verified["id"]]
    assert facts[0]["excerpt"] == "Provide receipts."
    assert datetime.fromisoformat(facts[0]["activity_at"]) == recent


async def test_activity_obeys_levels_audiences_and_trash(world: World, db: AsyncSession):
    owner, editor, viewer = world.owner, world.editor, world.viewer
    project = world.general
    public = await create(owner, project, "Public page", level_rank=0)
    confidential = await create(owner, project, "Confidential page", level_rank=30)
    private = await create(editor, project, "Private draft", level_rank=0, private=True)
    trashed = await create(owner, project, "Trashed page", level_rank=0)
    assert (await owner.client.delete(f"/pages/{trashed['id']}")).status_code == 204
    open_fact = await verify(owner, "Public fact.", project_id=project, level_rank=0)
    secret_fact = await verify(owner, "Confidential fact.", project_id=project, level_rank=30)
    mirror = await mirror_of(db, private["id"])
    assert mirror is not None
    private_fact = await verify(editor, "Draft fact.", evidence_ids=[str(mirror.id)])
    trashed_fact = await verify(owner, "Trashed fact.", project_id=project, level_rank=0)
    assert (await owner.client.delete(f"/memory/items/{trashed_fact['id']}")).status_code == 204
    evidence = await imported(db, project, "Trashed evidence", level_rank=0)
    await verify(owner, "Fact based on trashed evidence.", evidence_ids=[str(evidence.id)])
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == evidence.id)
        .values(trashed_at=datetime.now(UTC), trash_reason=TrashReason.USER)
    )
    await db.commit()

    for reader, pages, facts in [
        (viewer, [public], [open_fact]),
        (editor, [public, private], [open_fact, private_fact]),
        (owner, [public, confidential], [open_fact, secret_fact]),
    ]:
        summary = await activity(reader, project)
        assert summary.pop("refresh_after_ms") > 0
        assert summary == {
            "pages_updated": len(pages),
            "facts_verified": len(facts),
        }
        for kind, visible in [("pages", pages), ("facts", facts)]:
            items = (await activity(reader, project, kind))["items"]
            assert {item["id"] for item in items} == {item["id"] for item in visible}


async def test_page_writer_is_the_agent_of_the_last_change_at_its_level(world: World, api: Api):
    owner, viewer = world.owner, world.viewer
    handbook = await create(owner, world.general, "Handbook", level_rank=20)
    notes = await create(owner, world.general, "Notes", level_rank=0)
    _, created = await api.token(owner)
    async with connect(created["token"]) as client:
        # An icon keeps no revision: the change is still the agent's.
        for page in (handbook, notes):
            await ok(client, "set_page_icon", id=page["id"], icon="📚")
        runbook = await ok(client, "create_page", project_id=world.general, title="Runbook")

    async def writers(actor: Actor):
        items = (await activity(actor, world.general, "pages"))["items"]
        return {item["id"]: item["writer"] for item in items}

    seen = await writers(owner)
    assert seen[handbook["id"]] == seen[notes["id"]]
    assert seen[notes["id"]]["agent"] == "mcp"
    assert seen[notes["id"]]["token_id"] == created["id"]
    assert seen[notes["id"]]["user_id"] == str(owner.id)
    assert "level_rank" not in seen[notes["id"]]
    assert seen[notes["id"]]["client_name"]
    # The history of a page keeps the same identity on the version the agent saved.
    runbook_id = runbook.data["page"]["id"]
    revisions = (await owner.client.get(f"/pages/{runbook_id}/revisions")).json()
    [saved] = [revision for revision in revisions if revision["agent"] == "mcp"]
    assert saved["agent_token_id"] == created["id"]
    assert saved["agent_client"] == seen[notes["id"]]["client_name"]
    assert seen[runbook_id] == seen[notes["id"]]

    # Lowered since: who reads it now but not then does not learn who wrote it.
    lowered = await owner.client.put(
        f"/pages/{handbook['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    seen = await writers(viewer)
    assert seen[handbook["id"]] is None
    assert seen[notes["id"]] is not None

    renamed = await owner.client.patch(f"/pages/{notes['id']}", json={"title": "New notes"})
    assert renamed.status_code == 200
    assert (await writers(owner))[notes["id"]] is None


async def test_template_pages_and_the_upgrade_keep_their_agent(
    world: World, api: Api, db: AsyncSession
):
    owner = world.owner
    _, created = await api.token(owner)
    async with connect(created["token"]) as client:
        made = await ok(
            client,
            "create_page_from_template",
            project_id=world.general,
            template_id="meeting-notes",
        )
    items = (await activity(owner, world.general, "pages"))["items"]
    [writer] = [item["writer"] for item in items if item["id"] == made.data["page"]["id"]]
    assert writer["token_id"] == created["id"]

    handbook = await create(owner, world.general, "Handbook", level_rank=0)
    label = "Written by an agent through MCP (Import agent)"
    await store_revision_blocks(
        db,
        owner,
        handbook,
        revision_block("policy", "Expenses"),
        agent_revision=AgentRevision(PageRevisionAgent.MCP, label),
    )
    # Pages an agent changed before the upgrade are known from their latest revision.
    await run_migration("4d5be817cf5f", downgrade=True)
    await run_migration("4d5be817cf5f")
    items = (await activity(owner, world.general, "pages"))["items"]
    writers = {item["id"]: item["writer"] for item in items}
    assert writers[handbook["id"]] == {
        "agent": "mcp",
        "token_id": None,
        "client_name": "Import agent",
        "user_id": str(owner.id),
    }


async def test_activity_pages_exclude_database_rows(world: World):
    owner, project = world.owner, world.general
    page = await create(owner, project, "Plan", level_rank=0)
    database = await create_database(owner, project, "Tasks")
    await create_row(owner, database, "Row one")
    await create_row(owner, database, "Row two")
    ids = {item["id"] for item in (await activity(owner, project, "pages"))["items"]}
    assert page["id"] in ids
    assert database["id"] in ids
    assert len(ids) == 2
    assert (await activity(owner, project))["pages_updated"] == 2


@pytest.mark.parametrize("kind", ["pages", "facts"])
async def test_activity_cursor_survives_items_moving_to_the_top(
    world: World, db: AsyncSession, kind: str
):
    project = world.general
    owner, reader = world.owner, world.viewer
    recent = datetime.now(UTC) - timedelta(days=1)
    model, field = (Page, "updated_at") if kind == "pages" else (MemoryItem, "verified_at")
    entries = [
        await create(owner, project, f"Entry {i}", level_rank=0)
        if kind == "pages"
        else await verify(owner, f"Entry {i}", project_id=project, level_rank=0)
        for i in range(4)
    ]
    ids = sorted((uuid.UUID(item["id"]) for item in entries), reverse=True)
    await db.execute(update(model).where(model.id.in_(ids)).values({field: recent}))
    await db.commit()

    first = await activity(reader, project, kind, limit=2)
    assert [item["id"] for item in first["items"]] == [str(item_id) for item_id in ids[:2]]

    # An unseen item moves ahead of the first page. The remaining item is still
    # reached without repeating the former boundary item, even with tied times.
    moved = str(ids[2])
    if kind == "pages":
        await write(owner, {"id": moved}, "Edited after opening the list.")
    else:
        response = await owner.client.put(
            f"/memory/items/{moved}/verified", json={"verified": True}
        )
        assert response.status_code == 200

    second = await activity(reader, project, kind, limit=2, cursor=first["next_cursor"])
    assert [item["id"] for item in second["items"]] == [str(ids[3])]
    assert second["next_cursor"] is None
    refreshed = await activity(reader, project, kind, limit=2)
    assert refreshed["items"][0]["id"] == moved
    invalid = await reader.client.get(
        f"/projects/{project}/activity/{kind}", params={"cursor": "invalid"}
    )
    assert invalid.status_code == 422


async def test_activity_queries_seek_the_project_time_indexes(world: World, db: AsyncSession):
    project = uuid.UUID(world.general)
    fields = {"project_id": project, "workspace_id": uuid.UUID(world.acme), "level_rank": 0}
    old = datetime.now(UTC) - timedelta(days=10)
    await db.execute(
        insert(Page),
        [dict(fields, kind=PageKind.DOC, title=f"Page {i}", updated_at=old) for i in range(3000)],
    )
    await db.execute(
        insert(MemoryItem),
        [
            dict(
                fields,
                kind=MemoryKind.FACT,
                origin=FactOrigin.MANUAL,
                review_status=ReviewStatus.APPROVED,
                source_type="manual",
                item_type="fact",
                content_hash="",
                verified=True,
                verified_at=old,
            )
            for _ in range(3000)
        ],
    )
    await db.execute(text("ANALYZE pages, memory_items"))
    await db.commit()
    statements = []

    def capture(_conn, _cursor, statement, parameters, _context, _executemany):
        if "pages.updated_at >" in statement or "memory_items.verified_at >" in statement:
            statements.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        summary = await activity(world.viewer, world.general)
        assert summary == {"pages_updated": 0, "facts_verified": 0, "refresh_after_ms": None}
        for kind in ("pages", "facts"):
            assert (await activity(world.viewer, world.general, kind))["items"] == []
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)

    def nodes(plan):
        yield plan
        for child in plan.get("Plans", []):
            yield from nodes(child)

    assert len(statements) == 3
    conn = await db.connection()
    for (statement, params), tables in zip(
        statements, [("pages", "memory_items"), ("pages",), ("memory_items",)], strict=True
    ):
        result = await conn.exec_driver_sql(f"EXPLAIN (ANALYZE, FORMAT JSON) {statement}", params)
        plan = list(nodes(result.scalar_one()[0]["Plan"]))
        # The writer of a page is read from its row: no history is scanned once per page.
        assert all(node.get("Relation Name") != "page_revisions" for node in plan), plan
        for table in tables:
            [scan] = [
                node for node in plan if node.get("Index Name") == f"ix_{table}_project_activity"
            ]
            timestamp = "updated_at" if table == "pages" else "verified_at"
            assert "project_id =" in scan["Index Cond"], plan
            assert f"{timestamp} >" in scan["Index Cond"], plan
            assert f"{timestamp} <=" in scan["Index Cond"], plan
            assert scan["Actual Rows"] == 0, plan
        if len(tables) == 1:
            assert scan["Scan Direction"] == "Backward", plan
            assert all("Sort" not in node["Node Type"] for node in plan), plan


async def test_activity_edits_do_not_send_stream_frames(
    world: World, db: AsyncSession, streams: Streams
):
    owner = world.owner
    reader_stream = await streams.connect(world.viewer)
    owner_stream = await streams.connect(owner)
    project = world.general

    page = await create(owner, project, "Shared page", level_rank=0)
    await write(owner, page, "Updated since last week.")
    fact = await verify(owner, "Shared fact.", project_id=project, level_rank=0)
    response = await owner.client.put(
        f"/memory/items/{fact['id']}/verified", json={"verified": False}
    )
    assert response.status_code == 200

    await realtime.publish_ephemeral(
        db, "test.end", {}, realtime.to_users([world.viewer.id, owner.id])
    )
    await db.commit()
    activity_signals = {"page.changed", "fact.changed", "project_activity.changed"}
    for stream in (reader_stream, owner_stream):
        assert activity_signals.isdisjoint(
            frame["type"] for frame in await stream.until("test.end")
        )


async def test_activity_unavailable_to_guests_and_inactive_tenancy(
    api: Api, world: World, db: AsyncSession
):
    channel = await create_channel(world.editor, world.general, "Partner", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "guest@example.com", channel)

    async def denied(
        actor: Actor, project: str, status: int = 404, code: str = "project.not_found"
    ):
        for suffix in ("", "/pages", "/facts"):
            response = await actor.client.get(f"/projects/{project}/activity{suffix}")
            assert response.status_code == status, response.text
            assert response.json()["code"] == code

    await denied(guest, world.general, 403, "permission.guest_not_allowed")
    await denied(world.viewer, world.secret)
    await denied(world.outsider, world.general)
    await activity(world.viewer, world.general)
    suspended = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"status": "suspended"}
    )
    assert suspended.status_code == 200, suspended.text
    await denied(world.viewer, world.general)

    now = datetime.now(UTC)
    await db.execute(
        update(Project).where(Project.id == uuid.UUID(world.secret)).values(trashed_at=now)
    )
    await db.execute(
        update(Workspace).where(Workspace.id == uuid.UUID(world.other)).values(trashed_at=now)
    )
    await db.commit()
    await denied(world.owner, world.secret)
    await denied(world.owner, world.other_general)
