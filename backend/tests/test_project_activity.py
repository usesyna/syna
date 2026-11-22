"""Counts and drill-downs use the same rolling window and reader scope."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem, TrashReason
from syna.pages.models import Page
from syna.workspaces.models import Project, Workspace

from .conftest import Actor, Api, World
from .messaging import create_channel
from .test_guests import invite_guest
from .test_memory_api import fact, imported
from .test_page_memory import mirror_of
from .test_pages import create, write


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
    assert await activity(reader, project) == {"pages_updated": 0, "facts_verified": 0}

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

    assert await activity(reader, project) == {"pages_updated": 2, "facts_verified": 1}
    first = await activity(reader, project, "pages", limit=1)
    assert [item["id"] for item in first["items"]] == [edited["id"]]
    assert first["next_offset"] == 1
    second = await activity(reader, project, "pages", limit=1, offset=first["next_offset"])
    assert [item["id"] for item in second["items"]] == [earlier["id"]]
    assert second["next_offset"] is None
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
        assert await activity(reader, project) == {
            "pages_updated": len(pages),
            "facts_verified": len(facts),
        }
        for kind, visible in [("pages", pages), ("facts", facts)]:
            items = (await activity(reader, project, kind))["items"]
            assert {item["id"] for item in items} == {item["id"] for item in visible}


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
