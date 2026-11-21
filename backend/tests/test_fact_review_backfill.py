import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.memory.models import FactOrigin, MemoryItem, ReviewStatus

from .conftest import Api, World
from .migration_support import run_migration
from .test_memory_api import extracted, get, queue_reviews, status_of

REVISION = "9767ee78e747"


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
