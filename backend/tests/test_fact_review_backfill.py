import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.memory import service
from syna.memory.models import FactEvidence, FactOrigin, MemoryItem, ReviewStatus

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


async def test_earlier_browser_verification_does_not_preserve_later_token_approval(
    api: Api, world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    _, writer = await api.token(world.editor)
    _, reviewer = await api.token(world.editor)
    fact = await extracted(
        db, "A legacy manual fact", project_id=uuid.UUID(world.general), level_rank=0
    )
    fact.origin = FactOrigin.MANUAL
    fact.source_type = "manual"
    fact.created_by_user_id = world.editor.id
    fact.review_status = ReviewStatus.APPROVED
    token_event(db, fact, world, uuid.UUID(writer["id"]), "create", origin="manual")
    await db.commit()

    url = f"/memory/items/{fact.id}"
    confirmed = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert confirmed.status_code == 200, confirmed.text
    rejected = await world.admin.client.post(f"{url}/review", json={"decision": "reject"})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["verified"]

    await db.refresh(fact)
    fact.review_status = ReviewStatus.APPROVED
    token_event(db, fact, world, uuid.UUID(reviewer["id"]), "approve", edited=[])
    await db.commit()

    await run_legacy_repairs()

    assert await status_of(world.viewer, fact.id) == 404
    repaired = await get(world.admin, fact.id)
    assert repaired["review_status"] == "pending"
    assert repaired["evidence_changed"]
    assert (repaired["verified"], repaired["verified_by_id"], repaired["verified_at"]) == (
        False,
        None,
        None,
    )


async def test_reopening_a_token_verified_fact_preserves_its_stale_evidence_pin(
    api: Api, world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    _, credential = await api.token(world.editor)
    original = await note(world.editor, world.general, "Source", level_rank=0)
    source_id = uuid.UUID(original["id"])
    source = await db.get_one(MemoryItem, source_id)
    derived = await extracted(db, "Fact from evidence", source)
    url = f"/memory/items/{derived.id}"
    approved = await world.admin.client.post(
        f"{url}/review",
        json={"decision": "approve", "review_revision": derived.review_revision},
    )
    assert approved.status_code == 200, approved.text

    await db.refresh(derived)
    derived.verified = True
    derived.verified_at = datetime.now(UTC)
    derived.verified_by_id = world.editor.id
    token_event(db, derived, world, uuid.UUID(credential["id"]), "verify")
    original_hash = source.content_hash
    await db.commit()

    edited = await world.editor.client.patch(
        f"/memory/items/{source_id}", json={"body": "Changed after token verification"}
    )
    assert edited.status_code == 200, edited.text
    pin = await db.scalar(select(FactEvidence).filter_by(fact_id=derived.id, source_id=source_id))
    assert pin is not None
    assert pin.content_hash == original_hash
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
    }
    await db.refresh(pin)
    assert pin.content_hash == original_hash
    await db.commit()

    reverted = await world.editor.client.patch(
        f"/memory/items/{source_id}", json={"body": original["excerpt"]}
    )
    assert reverted.status_code == 200, reverted.text
    waiting = await get(world.admin, derived.id)
    assert waiting["evidence_changed"]
    assert not waiting["evidence"][0]["changed"]
    approved = await world.admin.client.post(
        f"{url}/review",
        json={"decision": "approve", "review_revision": repaired["review_revision"]},
    )
    assert approved.status_code == 200, approved.text
    confirmed = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert confirmed.status_code == 200, confirmed.text
    assert not confirmed.json()["evidence_changed"]


async def test_downgrade_keeps_pending_review_and_evidence_hash_after_a_label_edit(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, credential = await api.token(world.editor)
    original = await note(world.editor, world.general, "Source", level_rank=0)
    source = await db.get_one(MemoryItem, uuid.UUID(original["id"]))
    derived = await extracted(db, "Fact from evidence", source)
    pin = await db.scalar(select(FactEvidence).filter_by(fact_id=derived.id, source_id=source.id))
    assert pin is not None
    assert pin.content_hash == source.content_hash
    pin_id, pinned_hash, fact_id = pin.id, pin.content_hash, derived.id
    await service.update_item(db, world.editor.principal, source.id, {"body": "New source text"})
    derived.verified = True
    derived.verified_at = datetime.now(UTC)
    derived.verified_by_id = world.editor.id
    token_event(db, derived, world, uuid.UUID(credential["id"]), "verify")
    await db.commit()

    await run_legacy_repairs()
    edited = await world.admin.client.patch(f"/memory/items/{fact_id}", json={"labels": ["legacy"]})
    assert edited.status_code == 200, edited.text
    assert edited.json()["review_status"] == "pending"

    await run_migration(FOLLOWUP, downgrade=True)
    try:
        result = await db.execute(
            text(
                """
                SELECT review_status, verified, verified_by_id, verified_at, evidence_changed,
                       labels, evidence.content_hash
                FROM memory_items fact JOIN memory_fact_evidence evidence
                  ON evidence.fact_id = fact.id
                WHERE evidence.id = :id
                """
            ),
            {"id": pin_id},
        )
        assert result.one() == ("pending", False, None, None, True, ["legacy"], pinned_hash)
    finally:
        await db.rollback()
        await run_migration(FOLLOWUP)


@pytest.mark.parametrize(
    ("action", "status", "verified", "outcome", "edited", "reopened"),
    [
        ("create", ReviewStatus.APPROVED, False, "success", [], True),
        ("update", ReviewStatus.APPROVED, False, "success", [], True),
        ("approve", ReviewStatus.APPROVED, False, "success", [], True),
        ("verify", ReviewStatus.REJECTED, True, "success", [], True),
        ("reject", ReviewStatus.APPROVED, False, "success", ["title"], True),
        ("reject", ReviewStatus.APPROVED, False, "success", [], False),
        ("approve", ReviewStatus.APPROVED, False, "failure", [], False),
        ("create", ReviewStatus.PENDING, False, "success", [], False),
        ("update", ReviewStatus.REJECTED, False, "success", [], False),
    ],
)
async def test_historical_review_requires_a_current_approval_or_verification_and_token_history(
    api: Api,
    world: World,
    db: AsyncSession,
    action: str,
    status: ReviewStatus,
    verified: bool,
    outcome: str,
    edited: list[str],
    reopened: bool,
) -> None:
    _, credential = await api.token(world.editor)
    token_id = uuid.UUID(credential["id"])
    fields = {"project_id": uuid.UUID(world.general), "level_rank": 0}
    fact = await extracted(db, "Token activity", **fields)
    unaffected = await extracted(db, "Browser verification", **fields)
    fact.review_status = status
    if verified:
        fact.verified = True
        fact.verified_at = datetime.now(UTC)
        fact.verified_by_id = world.editor.id
    db.add(
        AuditEvent(
            workspace_id=fact.workspace_id,
            action=f"memory_item.{action}",
            target_type="memory_item",
            target_id=str(fact.id),
            outcome=outcome,
            actor_user_id=world.editor.id,
            actor_token_id=token_id,
            details={"edited": edited},
        )
    )
    await db.commit()
    confirmed = await world.admin.client.put(
        f"/memory/items/{unaffected.id}/verified", json={"verified": True}
    )
    assert confirmed.status_code == 200, confirmed.text
    await db.refresh(unaffected)
    unaffected_before = (unaffected.updated_at, unaffected.change_seq, unaffected.verified_at)
    await db.commit()

    await run_legacy_repairs()

    await db.refresh(fact)
    assert fact.review_status is (ReviewStatus.PENDING if reopened else status)
    assert fact.verified is False
    assert fact.evidence_changed is reopened
    await db.refresh(unaffected)
    assert unaffected.review_status is ReviewStatus.APPROVED
    assert unaffected.verified
    assert not unaffected.evidence_changed
    assert (
        unaffected.updated_at,
        unaffected.change_seq,
        unaffected.verified_at,
    ) == unaffected_before
