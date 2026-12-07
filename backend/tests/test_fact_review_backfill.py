import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.backup import alembic_config
from syna.db import engine
from syna.memory import service
from syna.memory.models import FactEvidence, FactOrigin, MemoryItem, ReviewStatus

from .conftest import Api, World
from .migration_support import historical_downgrade
from .test_memory_api import extracted, get, note, queue_reviews, status_of

LEGACY_REVISION = "be6e6f13dae8"
BASE = "1a8e679fd821"
# Select both repair paths at their merge, leaving the other features installed.
REPAIR_DOWNGRADE = f"64caded51bf3@{BASE}"
REPAIR_CUTOFF = text("SELECT cutoff FROM fact_review_repair")
PROTECTED_REVIEWS = "Cannot downgrade a5b1cf20e6d9 while protected fact reviews exist"


async def test_repair_reconstructs_legacy_fact_reviews(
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
    post_cutoff = await extracted(db, "Fact with a post-cutoff audit event", **queue)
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
    post_cutoff.review_status = ReviewStatus.APPROVED
    later = audit(post_cutoff, "update", int(timedelta(days=2).total_seconds()), changed=["body"])
    await db.commit()

    await run_consolidated_repair()

    assert later > await db.scalar(REPAIR_CUTOFF)
    await db.refresh(post_cutoff)
    assert post_cutoff.review_status is ReviewStatus.APPROVED
    assert not post_cutoff.evidence_needs_confirmation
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
    assert independently_approved.review_status is ReviewStatus.PENDING
    assert independently_approved.verified is False
    assert independently_approved.fact_text_authors["title"] == {"user_id": str(world.owner.id)}
    assert human_verified.review_status is ReviewStatus.PENDING
    assert not human_verified.verified
    assert human_verified.verified_by_id is None
    assert self_approved.review_status is ReviewStatus.PENDING
    assert auto.review_status is ReviewStatus.PENDING
    assert not auto.verified
    await db.commit()

    approved = await world.admin.client.post(review_url, json=decision)
    assert approved.status_code == 200, approved.text
    verified_response = await world.admin.client.put(
        f"/memory/items/{fact_ids[1]}/verified", json={"verified": True}
    )
    assert verified_response.status_code == 200, verified_response.text
    repaired = await get(world.admin, fact_ids[0])
    assert repaired["review_status"] == "pending"
    assert repaired["evidence_changed"]
    assert await db.scalar(
        select(MemoryItem.evidence_needs_confirmation).where(MemoryItem.id == fact_ids[0])
    )
    await db.rollback()
    reviewed = await get(world.admin, fact_ids[1])
    assert (reviewed["review_status"], reviewed["verified"], reviewed["verified_at"]) == (
        "approved",
        True,
        verified_response.json()["verified_at"],
    )


@pytest.mark.parametrize("has_cutoff", [False, True], ids=["without-cutoff", "with-cutoff"])
async def test_downgrade_refuses_to_discard_a_fact_review(
    api: Api, world: World, db: AsyncSession, has_cutoff: bool
) -> None:
    cutoff = await db.scalar(REPAIR_CUTOFF)
    await db.rollback()
    await queue_reviews(world, world.general)
    author, _ = await api.token(world.editor)
    created = await author.post(
        "/memory/items",
        json={"kind": "fact", "project_id": world.general, "level_rank": 0, "body": "New fact"},
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["review_status"] == "pending"
    url = f"/memory/items/{item['id']}"
    approved = await world.admin.client.post(
        f"{url}/review", json={"decision": "approve", "review_revision": item["review_revision"]}
    )
    assert approved.status_code == 200, approved.text
    verified = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert verified.status_code == 200, verified.text
    creation = await db.scalar(
        select(AuditEvent).filter_by(action="memory_item.create", target_id=item["id"])
    )
    assert creation.actor_token_id is not None
    assert creation.created_at >= cutoff
    await db.rollback()

    config = alembic_config()
    if not has_cutoff:
        # The earlier build at this same head did not create a repair marker.
        async with engine.begin() as conn:
            await conn.execute(text("ALTER TABLE fact_review_repair RENAME TO saved_repair"))
    try:
        with pytest.raises(DBAPIError, match=PROTECTED_REVIEWS):
            await asyncio.to_thread(historical_downgrade, config, REPAIR_DOWNGRADE)
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT version_num FROM alembic_version")) == (
                ScriptDirectory.from_config(config).get_current_head()
            )
    finally:
        if not has_cutoff:
            async with engine.begin() as conn:
                await conn.execute(text("ALTER TABLE saved_repair RENAME TO fact_review_repair"))
        await asyncio.to_thread(command.upgrade, config, "head")

    assert await db.scalar(REPAIR_CUTOFF) == cutoff
    current = await get(world.viewer, item["id"])
    fields = ("review_status", "verified", "verified_by_id", "verified_at", "evidence_changed")
    assert {field: current[field] for field in fields} == {
        field: verified.json()[field] for field in fields
    }


async def test_downgrade_removes_review_repair_objects(db: AsyncSession) -> None:
    config = alembic_config()
    try:
        await asyncio.to_thread(historical_downgrade, config, REPAIR_DOWNGRADE)
        assert await db.scalar(text("SELECT to_regclass('fact_review_repair')")) is None
        assert not await db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'memory_items' "
                "AND column_name = 'evidence_needs_confirmation')"
            )
        )
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_downgrade_refuses_to_discard_fact_text_authorship(
    api: Api, world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    token, credential = await api.token(world.editor)
    pending = await extracted(
        db, "Original fact", project_id=uuid.UUID(world.general), level_rank=0
    )
    fact_id = pending.id
    url = f"/memory/items/{fact_id}"
    edited = await token.patch(url, json={"body": "Token edit"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["review_status"] == "pending"

    config = alembic_config()
    try:
        with pytest.raises(
            DBAPIError, match="Cannot downgrade 1a8e679fd821 while fact text authorship"
        ):
            await asyncio.to_thread(historical_downgrade, config, f"{BASE}@30310051e284")
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == (
            ScriptDirectory.from_config(config).get_current_head()
        )
        await db.refresh(pending)
        assert pending.fact_text_authors == {
            "body": {"user_id": str(world.editor.id), "token_id": credential["id"]}
        }
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    denied = await token.post(
        f"{url}/review",
        json={"decision": "approve", "review_revision": edited.json()["review_revision"]},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "fact.self_review"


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


async def downgrade_legacy_fixture(config: Config) -> None:
    # These fixtures stage legacy reviews on the current schema. Treat their audit
    # events as predating the repair before moving to the legacy schema.
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE fact_review_repair SET cutoff = 'infinity'"))
    await asyncio.to_thread(historical_downgrade, config, REPAIR_DOWNGRADE)


async def run_consolidated_repair() -> None:
    config = alembic_config()
    try:
        await downgrade_legacy_fixture(config)
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def install_legacy_schema(db: AsyncSession, *, published: bool) -> None:
    """The two layouts that were recorded under the same Alembic revision."""
    await db.execute(text("CREATE SEQUENCE recent_changes_seq AS bigint"))
    await db.execute(
        text(
            """
            CREATE TABLE recent_changes_feed (
                singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
                generation text NOT NULL DEFAULT replace(gen_random_uuid()::text, '-', '')
            )
            """
        )
    )
    await db.execute(text("INSERT INTO recent_changes_feed DEFAULT VALUES"))
    recovery_tables = ["fact_review_backfill"]
    if not published:
        recovery_tables.append("fact_review_followup_backfill")
    for table in recovery_tables:
        await db.execute(
            text(
                f"""
                CREATE TABLE {table} (
                    item_id uuid PRIMARY KEY REFERENCES memory_items (id) ON DELETE CASCADE,
                    previous jsonb NOT NULL,
                    repaired_at timestamptz NOT NULL
                )
                """
            )
        )
    if published:
        await db.execute(
            text(
                "ALTER TABLE memory_items ADD COLUMN "
                "evidence_needs_confirmation boolean NOT NULL DEFAULT false"
            )
        )
    function = "publish_recent_change" if published else "stamp_recent_change"
    await db.execute(
        text(
            f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN RETURN NULL; END $$"
        )
    )
    for table in ("memory_items", "pages", "whiteboards"):
        await db.execute(
            text(
                f"ALTER TABLE {table} ADD COLUMN change_seq bigint, "
                "ADD COLUMN created_change_seq bigint"
            )
        )
        await db.execute(text(f"CREATE INDEX ix_{table}_change_seq ON {table} (change_seq)"))
        if published:
            await db.execute(text(f"ALTER TABLE {table} ADD COLUMN change_at timestamptz"))
        commands = [("stamp_recent_change", "INSERT")]
        if published:
            commands.append(("stamp_recent_change_update", "UPDATE OF updated_at"))
        else:
            commands = [("stamp_recent_change", "INSERT OR UPDATE OF updated_at")]
        for trigger, event in commands:
            await db.execute(
                text(
                    f"CREATE CONSTRAINT TRIGGER {trigger} AFTER {event} ON {table} "
                    f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {function}()"
                )
            )


@pytest.mark.parametrize("published", [False, True], ids=["recovery-table", "baf217f0"])
async def test_upgrade_reconciles_both_layouts_of_the_previous_revision(
    api: Api, world: World, db: AsyncSession, published: bool
) -> None:
    _, credential = await api.token(world.editor)
    source_data = await note(world.editor, world.general, "Evidence", level_rank=0)
    source = await db.get_one(MemoryItem, uuid.UUID(source_data["id"]))
    fact = await extracted(db, "Fact from evidence", source)
    fact_id, pin_hash = fact.id, source.content_hash
    url = f"/memory/items/{fact_id}"
    verified = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert verified.status_code == 200, verified.text
    await db.refresh(fact)
    fact.verified = False
    fact.verified_by_id = None
    fact.verified_at = None
    token_event(db, fact, world, uuid.UUID(credential["id"]), "unverify")
    await db.commit()
    verified = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified"]
    assert await status_of(world.viewer, fact_id) == 200

    config = alembic_config()
    await downgrade_legacy_fixture(config)
    try:
        await asyncio.to_thread(command.upgrade, config, LEGACY_REVISION)
        await install_legacy_schema(db, published=published)
        if not published:
            await db.execute(
                text(
                    """
                    INSERT INTO fact_review_followup_backfill (item_id, previous, repaired_at)
                    SELECT fact_id, jsonb_build_object(
                        'evidence_hashes', jsonb_build_object(id, content_hash)
                    ), now()
                    FROM memory_fact_evidence WHERE fact_id = :id
                    """
                ),
                {"id": fact_id},
            )
            await db.execute(
                text("UPDATE memory_fact_evidence SET content_hash = '' WHERE fact_id = :id"),
                {"id": fact_id},
            )
        else:
            await db.execute(
                text(
                    """
                    UPDATE memory_items
                    SET change_seq = nextval('recent_changes_seq'),
                        created_change_seq = currval('recent_changes_seq'),
                        change_at = clock_timestamp()
                    WHERE id = (SELECT source_id FROM memory_fact_evidence WHERE fact_id = :id)
                    """
                ),
                {"id": fact_id},
            )
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    assert await db.scalar(text("SELECT version_num FROM alembic_version")) == (
        ScriptDirectory.from_config(config).get_current_head()
    )
    await db.refresh(fact)
    assert fact.change_at is not None
    assert fact.evidence_needs_confirmation
    assert await status_of(world.viewer, fact_id) == 404
    reopened = await get(world.admin, fact_id)
    assert (reopened["review_status"], reopened["verified"], reopened["evidence_changed"]) == (
        "pending",
        False,
        True,
    )
    assert (reopened["verified_by_id"], reopened["verified_at"]) == (None, None)
    assert [link["changed"] for link in reopened["evidence"]] == [False]
    assert (
        await db.scalar(select(FactEvidence.content_hash).where(FactEvidence.fact_id == fact_id))
        == pin_hash
    )
    if published:
        await db.refresh(source)
        assert source.created_change_at == source.change_at
        assert source.change_seq < fact.change_seq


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

    await run_consolidated_repair()

    assert await status_of(world.viewer, item.id) == 404
    repaired = await get(world.admin, item.id)
    assert repaired["review_status"] == "pending"
    current = await db.get_one(MemoryItem, item.id, populate_existing=True)
    assert current.fact_text_authors == {"title": {"user_id": str(world.admin.id)}}
    # Its evidence confirmed again: what may no longer hold waits for a person, whoever wrote it.
    current.evidence_changed = current.evidence_needs_confirmation = False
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

    await run_consolidated_repair()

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

    await run_consolidated_repair()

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
    shown = await world.admin.client.get(f"{url}/summary")
    confirmed = await world.admin.client.put(
        f"{url}/verified", json={"verified": True, "summary_revision": shown.json()["revision"]}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert not confirmed.json()["evidence_changed"]


async def test_downgrade_refuses_when_a_repaired_fact_needs_evidence_confirmation(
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

    await run_consolidated_repair()
    edited = await world.admin.client.patch(f"/memory/items/{fact_id}", json={"labels": ["legacy"]})
    assert edited.status_code == 200, edited.text
    assert edited.json()["review_status"] == "pending"

    config = alembic_config()
    try:
        with pytest.raises(DBAPIError, match=PROTECTED_REVIEWS):
            await asyncio.to_thread(historical_downgrade, config, REPAIR_DOWNGRADE)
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
        await asyncio.to_thread(command.upgrade, config, "head")

    published = await note(world.editor, world.general, "Published after restoring head")
    writer_xid = await db.scalar(
        select(MemoryItem.change_xid).where(MemoryItem.id == uuid.UUID(published["id"]))
    )
    assert writer_xid is not None
    await db.rollback()


async def test_upgrade_restores_evidence_changed_when_confirmation_is_pending(
    world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    data = await note(world.editor, world.general, "Source", level_rank=0)
    source = await db.get_one(MemoryItem, uuid.UUID(data["id"]))
    fact = await extracted(db, "Fact from evidence", source)
    fact_id = fact.id
    cutoff = await db.scalar(REPAIR_CUTOFF)
    await db.rollback()

    config = alembic_config()
    try:
        await asyncio.to_thread(historical_downgrade, config, REPAIR_DOWNGRADE)
        # Simulate a database left by an earlier rollback. The old backend cleared
        # evidence_changed once the source matched the original evidence pin.
        await db.execute(
            text(
                "CREATE TABLE fact_review_repair "
                "(singleton boolean PRIMARY KEY, cutoff timestamptz NOT NULL)"
            )
        )
        await db.execute(
            text("INSERT INTO fact_review_repair VALUES (true, :cutoff)"), {"cutoff": cutoff}
        )
        await db.execute(
            text(
                "ALTER TABLE memory_items ADD COLUMN "
                "evidence_needs_confirmation boolean NOT NULL DEFAULT false"
            )
        )
        await db.execute(
            text("UPDATE memory_items SET evidence_needs_confirmation = true WHERE id = :id"),
            {"id": fact_id},
        )
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    assert await db.scalar(REPAIR_CUTOFF) == cutoff
    review = await get(world.admin, fact_id)
    assert (review["review_status"], review["evidence_changed"]) == ("pending", True)
    [evidence] = review["evidence"]
    assert evidence["changed"] is False


@pytest.mark.parametrize(
    ("action", "status", "verified", "outcome", "edited", "reopened"),
    [
        ("create", ReviewStatus.APPROVED, False, "success", [], True),
        ("update", ReviewStatus.APPROVED, False, "success", [], True),
        ("approve", ReviewStatus.APPROVED, False, "success", [], True),
        ("verify", ReviewStatus.REJECTED, True, "success", [], True),
        ("reject", ReviewStatus.APPROVED, False, "success", ["title"], True),
        ("reject", ReviewStatus.APPROVED, False, "success", [], True),
        ("approve", ReviewStatus.APPROVED, False, "failure", [], False),
        ("create", ReviewStatus.PENDING, False, "success", [], True),
        ("update", ReviewStatus.REJECTED, False, "success", [], True),
    ],
)
async def test_historical_review_reopens_facts_with_successful_token_mutations(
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
    unaffected_before = (unaffected.updated_at, unaffected.verified_at)
    await db.commit()

    await run_consolidated_repair()

    await db.refresh(fact)
    assert fact.review_status is (ReviewStatus.PENDING if reopened else status)
    assert fact.verified is False
    assert fact.evidence_changed is reopened
    assert fact.evidence_needs_confirmation is reopened
    await db.refresh(unaffected)
    assert unaffected.review_status is ReviewStatus.APPROVED
    assert unaffected.verified
    assert not unaffected.evidence_changed
    assert (unaffected.updated_at, unaffected.verified_at) == unaffected_before
