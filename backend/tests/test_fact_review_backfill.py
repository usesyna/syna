import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.db import SessionLocal
from syna.memory import service
from syna.memory.content import content_hash
from syna.memory.models import FactEvidence, FactOrigin, MemoryItem, MemoryKind, ReviewStatus
from syna.workspaces.models import Project

from .conftest import Api, World
from .migration_support import run_migration
from .test_memory_api import extracted, get, note, queue_reviews, status_of

REVISION = "9767ee78e747"
FOLLOWUP = "be6e6f13dae8"


async def test_repair_reconstructs_legacy_fact_review_and_can_be_downgraded(
    api: Api, world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    token_client, token = await api.token(world.editor)
    token_id = uuid.UUID(token["id"])
    queue = {"project_id": uuid.UUID(world.general), "level_rank": 0}
    bypassed = await extracted(db, "Legacy token fact", **queue)
    pending = await extracted(db, "Pending edited fact", **queue)
    independently_approved = await extracted(db, "Independently approved", **queue)
    human_verified = await extracted(db, "Human verified", **queue)
    self_approved = await extracted(db, "Approved by its editor token", **queue)
    auto = await extracted(db, "Approved in auto", project_id=uuid.UUID(world.other_general))
    fact_ids = [
        item.id
        for item in (bypassed, pending, independently_approved, human_verified, self_approved, auto)
    ]
    at = datetime.now(UTC) - timedelta(days=1)

    def audit(item: MemoryItem, verb: str, offset: int, *, browser=False, **details) -> datetime:
        event_at = at + timedelta(seconds=offset)
        db.add(
            AuditEvent(
                workspace_id=item.workspace_id,
                action=f"memory_item.{verb}",
                target_type="memory_item",
                target_id=str(item.id),
                outcome="success",
                actor_user_id=world.admin.id if browser else world.editor.id,
                actor_token_id=None if browser else token_id,
                created_at=event_at,
                details=details,
            )
        )
        return event_at

    def legacy_creation(item: MemoryItem) -> None:
        item.origin = FactOrigin.MANUAL
        item.source_type = "manual"
        item.created_by_user_id = world.editor.id
        item.review_status = ReviewStatus.APPROVED
        audit(item, "create", 0, origin="manual", review_status="approved")

    def verified(item: MemoryItem, *, browser: bool = False, offset: int = 3) -> None:
        item.verified = True
        item.verified_at = audit(item, "verify", offset, browser=browser) - timedelta(
            microseconds=1
        )
        item.verified_by_id = world.admin.id if browser else world.editor.id

    legacy_creation(bypassed)
    verified(bypassed)
    audit(pending, "update", 1, changed=["title", "body"])
    audit(pending, "update", 2, browser=True, changed=["title"])
    audit(pending, "update", 3, browser=True, changed=["labels"])
    audit(independently_approved, "update", 1, changed=["body"])
    audit(independently_approved, "approve", 2, browser=True, edited=[])
    independently_approved.review_status = ReviewStatus.APPROVED
    independently_approved.fact_text_authors = {"title": {"user_id": str(world.owner.id)}}
    verified(independently_approved)
    legacy_creation(human_verified)
    audit(human_verified, "verify", 2)
    verified(human_verified, browser=True)
    audit(self_approved, "update", 1, changed=["body"])
    audit(self_approved, "approve", 2, edited=[])
    self_approved.review_status = ReviewStatus.APPROVED
    legacy_creation(auto)
    verified(auto)
    await db.commit()

    await run_migration(REVISION, downgrade=True)
    await run_migration(REVISION)

    bypassed, pending, independently_approved, human_verified, self_approved, auto = [
        await db.get(MemoryItem, item_id, populate_existing=True) for item_id in fact_ids
    ]
    assert bypassed.origin is FactOrigin.AUTO
    assert bypassed.created_by_token_id == token_id
    assert bypassed.review_status is ReviewStatus.PENDING
    assert (bypassed.verified, bypassed.verified_by_id, bypassed.verified_at) == (False, None, None)
    assert await status_of(world.viewer, bypassed.id) == 404
    authors = {
        "title": {"user_id": str(world.admin.id)},
        "body": {"user_id": str(world.editor.id), "token_id": str(token_id)},
    }
    assert pending.fact_text_authors == authors
    current = await get(world.editor, pending.id)
    review_url = f"/memory/items/{pending.id}/review"
    decision = {"decision": "approve", "review_revision": current["review_revision"]}
    denied = await token_client.post(review_url, json=decision)
    assert denied.status_code == 403
    assert denied.json()["code"] == "fact.self_review"
    assert independently_approved.review_status is ReviewStatus.APPROVED
    assert independently_approved.verified is False
    assert independently_approved.fact_text_authors["title"] == {"user_id": str(world.owner.id)}
    assert human_verified.review_status is ReviewStatus.APPROVED
    assert human_verified.verified
    assert human_verified.verified_by_id == world.admin.id
    assert self_approved.review_status is ReviewStatus.PENDING
    assert auto.review_status is ReviewStatus.APPROVED
    assert not auto.verified
    await db.commit()

    approved = await world.admin.client.post(review_url, json=decision)
    assert approved.status_code == 200, approved.text
    await run_migration(REVISION, downgrade=True)
    restored = await db.get(MemoryItem, fact_ids[0], populate_existing=True)
    assert restored.origin is FactOrigin.MANUAL
    assert restored.created_by_token_id is None
    assert restored.review_status is ReviewStatus.APPROVED
    assert restored.verified
    assert restored.verified_by_id == world.editor.id
    changed = await db.get(MemoryItem, fact_ids[1], populate_existing=True)
    assert changed.review_status is ReviewStatus.APPROVED
    assert changed.fact_text_authors == authors
    await db.commit()
    await run_migration(REVISION)


def token_event(
    db: AsyncSession, item: MemoryItem, world: World, token_id: uuid.UUID, verb: str, **details
) -> None:
    db.add(
        AuditEvent(
            workspace_id=item.workspace_id,
            action=f"memory_item.{verb}",
            target_type="memory_item",
            target_id=str(item.id),
            outcome="success",
            actor_user_id=world.editor.id,
            actor_token_id=token_id,
            created_at=datetime.now(UTC),
            details=details,
        )
    )


async def run_legacy_repairs() -> None:
    await run_migration(FOLLOWUP, downgrade=True)
    await run_migration(REVISION, downgrade=True)
    await run_migration(REVISION)
    await run_migration(FOLLOWUP)


async def test_repair_checks_text_authorship_at_approval_time(
    api: Api, world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    token_client, credential = await api.token(world.editor)
    token_id = uuid.UUID(credential["id"])
    item = await extracted(
        db, "Extracted fact", project_id=uuid.UUID(world.general), level_rank=0, title="Original"
    )
    item.title = "Token edit"
    token_event(db, item, world, token_id, "update", changed=["title"])
    item.review_status = ReviewStatus.APPROVED
    token_event(db, item, world, token_id, "approve", edited=[])
    await db.commit()

    url = f"/memory/items/{item.id}"
    edited = await world.admin.client.patch(url, json={"title": "Browser edit"})
    assert edited.status_code == 200, edited.text
    item = await db.get_one(MemoryItem, item.id, populate_existing=True)
    item.fact_text_authors = {}
    await db.commit()

    await run_legacy_repairs()

    assert await status_of(world.viewer, item.id) == 404
    repaired = await get(world.admin, item.id)
    assert repaired["review_status"] == "pending"
    current = await db.get_one(MemoryItem, item.id, populate_existing=True)
    assert current.fact_text_authors == {"title": {"user_id": str(world.admin.id)}}
    await db.commit()
    approved = await token_client.post(
        f"{url}/review",
        json={"decision": "approve", "review_revision": repaired["review_revision"]},
    )
    assert approved.status_code == 200, approved.text


async def test_repair_flags_evidence_overwritten_by_token_verification(
    api: Api, world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    _, credential = await api.token(world.editor)
    original, stable = [
        await note(world.editor, world.general, title, level_rank=0)
        for title in ("Changed source", "Stable source")
    ]
    source_id, stable_id = uuid.UUID(original["id"]), uuid.UUID(stable["id"])
    async with SessionLocal() as writer:
        # Establish the transaction timestamp before the evidence is pinned.
        await writer.scalar(select(func.now()))
        source = await db.get_one(MemoryItem, source_id)
        unchanged = await db.get_one(MemoryItem, stable_id)
        derived = await extracted(db, "Fact from evidence", source, unchanged)
        url = f"/memory/items/{derived.id}"
        approved = await world.admin.client.post(
            f"{url}/review",
            json={"decision": "approve", "review_revision": derived.review_revision},
        )
        assert approved.status_code == 200, approved.text
        await service.update_item(writer, world.editor.principal, source_id, {"body": "New text"})
        await writer.commit()

    derived = await db.get_one(MemoryItem, derived.id, populate_existing=True)
    source = await db.get_one(MemoryItem, source_id, populate_existing=True)
    overwritten_hash = source.content_hash
    stable_hash = unchanged.content_hash
    assert derived.evidence_changed
    pin = await db.scalar(select(FactEvidence).filter_by(fact_id=derived.id, source_id=source_id))
    assert pin is not None
    assert source.updated_at < pin.created_at
    assert pin.content_hash != overwritten_hash
    pin.content_hash = overwritten_hash
    derived.evidence_changed = False
    derived.verified = True
    derived.verified_at = datetime.now(UTC)
    derived.verified_by_id = world.editor.id
    token_event(db, derived, world, uuid.UUID(credential["id"]), "verify")
    await db.commit()

    await run_legacy_repairs()

    assert await status_of(world.viewer, derived.id) == 404
    repaired = await get(world.admin, derived.id)
    assert (repaired["review_status"], repaired["verified"], repaired["evidence_changed"]) == (
        "pending",
        False,
        True,
    )
    assert {entry["id"]: entry["changed"] for entry in repaired["evidence"]} == {
        str(source_id): True,
        str(stable_id): False,
    }
    stable_pin = await db.scalar(
        select(FactEvidence).filter_by(fact_id=derived.id, source_id=stable_id)
    )
    assert stable_pin is not None
    assert stable_pin.content_hash == stable_hash
    await db.commit()

    await run_migration(FOLLOWUP, downgrade=True)
    try:
        rolled_back = await get(world.viewer, derived.id)
        assert rolled_back["review_status"] == "approved"
        assert not rolled_back["evidence_changed"]
        await db.refresh(pin)
        assert pin.content_hash == overwritten_hash
        await db.commit()
    finally:
        await db.rollback()
        await run_migration(FOLLOWUP)

    edited = await world.editor.client.patch(
        f"/memory/items/{source_id}", json={"body": original["excerpt"]}
    )
    assert edited.status_code == 200, edited.text
    current = await get(world.admin, derived.id)
    assert current["evidence_changed"]
    approved = await world.admin.client.post(
        f"{url}/review", json={"decision": "approve", "review_revision": current["review_revision"]}
    )
    assert approved.status_code == 200, approved.text
    confirmed = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert confirmed.status_code == 200, confirmed.text
    assert not confirmed.json()["evidence_changed"]


async def test_repair_uses_the_audited_project_mode_at_each_token_write(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, credential = await api.token(world.editor)
    token_id = uuid.UUID(credential["id"])

    async def legacy_creation(project_id: str) -> MemoryItem:
        project = await db.get_one(Project, uuid.UUID(project_id))
        item = MemoryItem(
            kind=MemoryKind.FACT,
            workspace_id=project.workspace_id,
            project_id=project.id,
            level_rank=0,
            origin=FactOrigin.MANUAL,
            item_type="fact",
            source_type="manual",
            created_by_user_id=world.editor.id,
            review_status=ReviewStatus.APPROVED,
            body="Token fact",
            content_hash=content_hash(item_type="fact", title=None, body="Token fact"),
        )
        db.add(item)
        await db.flush()
        token_event(db, item, world, token_id, "create", origin="manual", review_status="approved")
        await db.commit()
        return item

    async def enable_auto(project_id: str) -> None:
        response = await world.owner.client.patch(
            f"/projects/{project_id}", json={"fact_review_mode": "auto"}
        )
        assert response.status_code == 200, response.text

    auto_created = await legacy_creation(world.general)
    await queue_reviews(world, world.general)
    await enable_auto(world.general)
    auto_edited = await extracted(
        db, "Auto fact", project_id=uuid.UUID(world.general), level_rank=0, title="Original"
    )
    auto_edited.title = "Token edit"
    token_event(db, auto_edited, world, token_id, "update", changed=["title"])
    await db.commit()
    await queue_reviews(world, world.general)

    await queue_reviews(world, world.other_general)
    queue_created = await legacy_creation(world.other_general)
    await enable_auto(world.other_general)

    await run_legacy_repairs()

    assert (await get(world.viewer, auto_created.id))["review_status"] == "approved"
    assert (await get(world.viewer, auto_edited.id))["review_status"] == "approved"
    assert (await get(world.owner, queue_created.id))["review_status"] == "pending"
