"""The memory service as other domains call it: imports, facts, page mirrors, purge."""

import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs
from syna.config import get_settings
from syna.memory import access, service, tasks
from syna.memory.access import ReferenceState
from syna.memory.content import Author, Provenance, SourceItem
from syna.memory.errors import ItemNotFound, RuleViolation
from syna.memory.models import (
    FactEvidence,
    FactOrigin,
    MemoryItem,
    MemoryKind,
    ReviewStatus,
    TrashReason,
)
from syna.memory.service import UpsertOutcome

from .conftest import World

T0 = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)


def test_memory_service_can_be_imported_first() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import syna.memory.service"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


class Connection:
    """Stands for the connector engine: one connection importing into a project."""

    def __init__(self, db: AsyncSession, project_id: str, level_rank: int = 10) -> None:
        self.db = db
        self.id = uuid.uuid4()
        self.project_id = uuid.UUID(project_id)
        self.level_rank = level_rank

    async def upsert(self, external_id: str, **fields) -> service.UpsertResult:
        seen_at = fields.pop("seen_at", None)
        level_rank = fields.pop("level_rank", self.level_rank)
        item = SourceItem(
            external_id=external_id, type=fields.pop("type", "issue"), **{"title": "T", **fields}
        )
        result = await service.upsert_source_item(
            self.db,
            connection_id=self.id,
            project_id=self.project_id,
            level_rank=level_rank,
            source_type="github",
            item=item,
            seen_at=seen_at,
        )
        await self.db.commit()
        return result

    async def items(self, *, trashed: bool | None = False) -> dict[str, MemoryItem]:
        stmt = select(MemoryItem).where(MemoryItem.connection_id == self.id)
        if trashed is not None:
            is_trashed = MemoryItem.trashed_at.is_not(None)
            stmt = stmt.where(is_trashed if trashed else ~is_trashed)
        rows = await self.db.scalars(stmt.execution_options(populate_existing=True))
        return {item.external_id: item for item in rows}


@pytest.fixture
def github(db: AsyncSession, world: World) -> Connection:
    return Connection(db, world.general)


@pytest.fixture
async def emitted() -> AsyncIterator[list[events.Event]]:
    """Memory events seen by an in-process subscriber."""
    seen: list[events.Event] = []

    async def collect(session: AsyncSession, event: events.Event) -> None:
        if event.action.startswith("memory_"):
            seen.append(event)

    events.subscribe(collect)
    yield seen
    events.unsubscribe(collect)


def actions(emitted: list[events.Event]) -> list[str]:
    return [event.action.removeprefix("memory_item.") for event in emitted]


async def extracted_fact(
    db: AsyncSession, *evidence: MemoryItem, body: str = "A fact"
) -> MemoryItem:
    fact = await service.create_fact(
        db, None, body=body, evidence_ids=[item.id for item in evidence], origin=FactOrigin.AUTO
    )
    await db.commit()
    return fact


async def reload(db: AsyncSession, item: MemoryItem) -> MemoryItem | None:
    return await db.scalar(
        select(MemoryItem).where(MemoryItem.id == item.id).execution_options(populate_existing=True)
    )


# --- Upserts ----------------------------------------------------------------


async def test_upsert_is_idempotent_and_detects_unchanged_content(
    github: Connection, emitted: list[events.Event]
) -> None:
    first = await github.upsert("issue-1", title="Login fails", body="Steps", updated_at=T0)
    again = await github.upsert("issue-1", title="Login fails", body="Steps", updated_at=T0)
    changed = await github.upsert(
        "issue-1", title="Login fails", body="Steps and a fix", updated_at=T0 + timedelta(hours=1)
    )

    assert [first.outcome, again.outcome, changed.outcome] == [
        UpsertOutcome.CREATED,
        UpsertOutcome.UNCHANGED,
        UpsertOutcome.UPDATED,
    ]
    assert first.item.id == again.item.id == changed.item.id
    [stored] = (await github.items()).values()
    assert (stored.body, stored.kind, stored.source_type) == (
        "Steps and a fix",
        MemoryKind.SOURCE,
        "github",
    )
    # An unchanged upsert is not a change: nothing to index, nothing to audit.
    assert actions(emitted) == ["create", "update"]


async def test_upsert_stores_what_the_source_says(github: Connection) -> None:
    await github.upsert(
        "pr-7",
        type="pull_request",
        title="Fix login",
        body="Body",
        url="https://example.com/pr/7",
        author=Author(name="Ada", external_id="u1"),
        created_at=T0,
        updated_at=T0 + timedelta(days=1),
        labels=("bug", "auth"),
        metadata={"state": "open", "reviewers": ["bob"]},
    )

    stored = (await github.items())["pr-7"]
    assert (stored.item_type, stored.url) == ("pull_request", "https://example.com/pr/7")
    assert (stored.author_name, stored.author_external_id) == ("Ada", "u1")
    assert (stored.labels, stored.meta) == (
        ["bug", "auth"],
        {"state": "open", "reviewers": ["bob"]},
    )
    assert (stored.occurred_at, stored.source_updated_at) == (T0, T0 + timedelta(days=1))
    assert (stored.level_rank, str(stored.project_id)) == (10, str(github.project_id))


async def test_update_older_than_the_stored_one_is_ignored(
    github: Connection, emitted: list[events.Event]
) -> None:
    await github.upsert("issue-1", body="new", updated_at=T0 + timedelta(hours=2))

    late = await github.upsert("issue-1", body="old", updated_at=T0)

    assert late.outcome is UpsertOutcome.STALE
    stored = (await github.items())["issue-1"]
    assert (stored.body, stored.source_updated_at) == ("new", T0 + timedelta(hours=2))
    assert actions(emitted) == ["create"]
    # Without a timestamp the order cannot be known: the last write wins.
    assert (await github.upsert("issue-1", body="untimed")).outcome is UpsertOutcome.UPDATED


async def test_import_never_moves_an_item_or_changes_its_level(
    db: AsyncSession, world: World, github: Connection
) -> None:
    await github.upsert("issue-1", body="v1", level_rank=20)

    # The connection now declares a lower level and another project.
    github.project_id = uuid.UUID(world.secret)
    result = await github.upsert("issue-1", body="v2", level_rank=0)

    assert result.outcome is UpsertOutcome.UPDATED
    stored = (await github.items())["issue-1"]
    assert (stored.level_rank, str(stored.project_id), stored.body) == (20, world.general, "v2")


async def test_same_external_id_in_two_connections_is_two_items(
    db: AsyncSession, world: World
) -> None:
    one, two = Connection(db, world.general), Connection(db, world.general)

    first = await one.upsert("42", body="one")
    second = await two.upsert("42", body="two")

    assert second.outcome is UpsertOutcome.CREATED
    assert first.item.id != second.item.id


async def test_upsert_survives_losing_a_race_on_the_same_external_id(
    db: AsyncSession, github: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    await github.upsert("issue-1", body="first")
    find = service._find_source
    calls = 0

    async def blind_at_first(session, match):
        # The other transaction committed between the lookup and the insert.
        nonlocal calls
        calls += 1
        return None if calls == 1 else await find(session, match)

    monkeypatch.setattr(service, "_find_source", blind_at_first)

    result = await github.upsert("issue-1", body="second")

    assert result.outcome is UpsertOutcome.UPDATED
    assert [item.body for item in (await github.items()).values()] == ["second"]


async def test_invalid_audience_is_refused_by_the_database(
    db: AsyncSession, world: World, github: Connection
) -> None:
    with pytest.raises(IntegrityError):
        await github.upsert("issue-1", level_rank=15)
    await db.rollback()
    github.project_id = uuid.uuid4()
    with pytest.raises(ItemNotFound):
        await github.upsert("issue-1")


async def test_item_project_and_workspace_cannot_disagree(
    db: AsyncSession, world: World, github: Connection
) -> None:
    item_id = (await github.upsert("issue-1")).item.id

    for values in (
        {"workspace_id": uuid.UUID(world.other)},
        {"project_id": uuid.UUID(world.other_general)},
        {"project_id": uuid.UUID(world.secret), "level_rank": 15},
    ):
        with pytest.raises(IntegrityError):
            await db.execute(update(MemoryItem).where(MemoryItem.id == item_id).values(**values))
        await db.rollback()


# --- Parents ----------------------------------------------------------------


async def test_parent_that_arrives_later_adopts_its_children(github: Connection) -> None:
    await github.upsert("comment-1", type="comment", parent_external_id="issue-1")
    await github.upsert("comment-2", type="comment", parent_external_id="issue-1")
    orphans = await github.items()
    assert [orphans[key].parent_id for key in ("comment-1", "comment-2")] == [None, None]

    issue = (await github.upsert("issue-1")).item
    late = (await github.upsert("comment-3", type="comment", parent_external_id="issue-1")).item

    items = await github.items()
    assert {items[key].parent_id for key in ("comment-1", "comment-2")} == {issue.id}
    assert late.parent_id == issue.id


async def test_parent_that_never_arrives_leaves_the_child_alone(github: Connection) -> None:
    await github.upsert("comment-1", type="comment", parent_external_id="missing")
    again = await github.upsert("comment-1", type="comment", parent_external_id="missing")

    stored = (await github.items())["comment-1"]
    assert again.outcome is UpsertOutcome.UNCHANGED
    assert (stored.parent_id, stored.parent_external_id) == (None, "missing")


async def test_parent_is_resolved_inside_the_connection_only(
    db: AsyncSession, world: World, github: Connection
) -> None:
    other = Connection(db, world.general)
    await other.upsert("issue-1")

    child = (await github.upsert("comment-1", parent_external_id="issue-1")).item

    assert child.parent_id is None


async def test_moving_a_reply_to_another_parent(github: Connection) -> None:
    one = (await github.upsert("issue-1")).item
    two = (await github.upsert("issue-2")).item
    await github.upsert("comment-1", parent_external_id="issue-1")

    await github.upsert("comment-1", parent_external_id="issue-2")

    assert (await github.items())["comment-1"].parent_id == two.id != one.id


# --- Deletions and sweep ----------------------------------------------------


async def test_deleting_by_external_id_takes_the_descendants(
    db: AsyncSession, github: Connection, emitted: list[events.Event]
) -> None:
    await github.upsert("issue-1")
    await github.upsert("comment-1", parent_external_id="issue-1")
    await github.upsert("reply-1", parent_external_id="comment-1")
    await github.upsert("issue-2")
    emitted.clear()

    removed = await service.delete_source_item(db, connection_id=github.id, external_id="issue-1")
    await db.commit()

    assert removed == 3
    assert set(await github.items()) == {"issue-2"}
    trashed = await github.items(trashed=True)
    assert set(trashed) == {"issue-1", "comment-1", "reply-1"}
    assert {item.trash_reason for item in trashed.values()} == {TrashReason.SOURCE}
    assert actions(emitted) == ["trash", "trash", "trash"]
    assert await service.delete_source_item(db, connection_id=github.id, external_id="x") == 0


async def test_deleting_a_parent_never_stored_takes_its_children(
    db: AsyncSession, github: Connection
) -> None:
    await github.upsert("message-1", parent_external_id="channel-1")
    await github.upsert("reply-1", parent_external_id="message-1")
    await github.upsert("message-2", parent_external_id="channel-2")

    removed = await service.delete_source_item(db, connection_id=github.id, external_id="channel-1")
    await db.commit()

    assert removed == 2
    assert set(await github.items()) == {"message-2"}


async def test_deleting_with_purge_removes_the_rows(db: AsyncSession, github: Connection) -> None:
    await github.upsert("issue-1")
    await github.upsert("comment-1", parent_external_id="issue-1")

    removed = await service.delete_source_item(
        db, connection_id=github.id, external_id="issue-1", purge=True
    )
    await db.commit()

    assert removed == 2
    assert await github.items(trashed=None) == {}


async def test_item_deleted_in_the_source_returns_when_emitted_again(
    db: AsyncSession, github: Connection, emitted: list[events.Event]
) -> None:
    await github.upsert("issue-1", body="same")
    await github.upsert("comment-1", parent_external_id="issue-1")
    await service.delete_source_item(db, connection_id=github.id, external_id="issue-1")
    await db.commit()
    emitted.clear()

    result = await github.upsert("issue-1", body="same")

    assert result.outcome is UpsertOutcome.UNCHANGED
    # The reply went to the trash with the issue and comes back with it.
    assert set(await github.items()) == {"issue-1", "comment-1"}
    assert actions(emitted) == ["restore", "restore"]


async def test_late_update_does_not_resurrect_a_deleted_item(
    db: AsyncSession, github: Connection
) -> None:
    await github.upsert("issue-1", body="new", updated_at=T0 + timedelta(hours=1))
    await service.delete_source_item(db, connection_id=github.id, external_id="issue-1")
    await db.commit()

    late = await github.upsert("issue-1", body="old", updated_at=T0)

    assert late.outcome is UpsertOutcome.STALE
    assert await github.items() == {}


async def test_item_trashed_by_a_person_stays_in_the_trash_when_imported_again(
    db: AsyncSession, world: World, github: Connection, emitted: list[events.Event]
) -> None:
    item = (await github.upsert("issue-1", body="v1")).item
    await service.trash_item(db, world.editor.principal, item.id)
    await db.commit()
    emitted.clear()

    result = await github.upsert("issue-1", body="v2")

    assert result.outcome is UpsertOutcome.UPDATED
    assert await github.items() == {}
    assert (await github.items(trashed=True))["issue-1"].body == "v2"
    assert actions(emitted) == []


async def test_sweep_removes_what_a_full_sync_did_not_emit(
    db: AsyncSession, world: World, github: Connection
) -> None:
    before = T0
    run_started = T0 + timedelta(minutes=10)
    during = T0 + timedelta(minutes=11)
    await github.upsert("gone", seen_at=before)
    await github.upsert("kept", seen_at=before)
    await github.upsert("unchanged", body="same", seen_at=before)
    await github.upsert("reply-of-gone", parent_external_id="gone", seen_at=before)
    other = Connection(db, world.general)
    await other.upsert("untouched", seen_at=before)

    # The run emits three of them; a webhook creates one more while it runs.
    await github.upsert("kept", body="changed", seen_at=during)
    await github.upsert("unchanged", body="same", seen_at=during)
    await github.upsert("reply-of-gone", parent_external_id="gone", seen_at=during)
    await github.upsert("from-webhook", seen_at=during)
    removed = await service.sweep_connection(db, connection_id=github.id, seen_before=run_started)
    await db.commit()

    assert removed == 1
    assert set(await github.items()) == {"kept", "unchanged", "reply-of-gone", "from-webhook"}
    assert set(await github.items(trashed=True)) == {"gone"}
    assert set(await other.items()) == {"untouched"}
    # Sweeping again finds nothing more.
    assert await service.sweep_connection(db, connection_id=github.id, seen_before=run_started) == 0


async def test_seeing_an_item_again_is_not_an_update_of_the_row(github: Connection) -> None:
    created = (await github.upsert("issue-1", body="same", seen_at=T0)).item
    updated_at = created.updated_at

    await github.upsert("issue-1", body="same", seen_at=T0 + timedelta(hours=1))

    stored = (await github.items())["issue-1"]
    assert stored.last_seen_at == T0 + timedelta(hours=1)
    assert stored.updated_at == updated_at


# --- Facts ------------------------------------------------------------------


async def set_review_mode(world: World, project_id: str, mode: str) -> None:
    response = await world.owner.client.patch(
        f"/projects/{project_id}", json={"fact_review_mode": mode}
    )
    assert response.status_code == 200, response.text


async def test_fact_lives_with_its_evidence_at_the_highest_level(
    db: AsyncSession, world: World, github: Connection
) -> None:
    low = (await github.upsert("low", level_rank=0)).item
    high = (await github.upsert("high", level_rank=20)).item

    fact = await extracted_fact(db, low, high)

    assert (str(fact.project_id), str(fact.workspace_id)) == (world.general, world.acme)
    assert fact.level_rank == 20
    assert (fact.kind, fact.origin, fact.source_type) == (
        MemoryKind.FACT,
        FactOrigin.AUTO,
        "automation",
    )
    links = (await db.scalars(select(FactEvidence).where(FactEvidence.fact_id == fact.id))).all()
    assert {(link.source_id, link.content_hash) for link in links} == {
        (low.id, low.content_hash),
        (high.id, high.content_hash),
    }


async def test_fact_level_can_be_raised_but_not_set_below_its_evidence(
    db: AsyncSession, github: Connection
) -> None:
    source = (await github.upsert("issue-1", level_rank=20)).item

    with pytest.raises(RuleViolation, match="below its evidence"):
        await service.create_fact(
            db, None, body="F", evidence_ids=[source.id], level_rank=10, origin=FactOrigin.AUTO
        )
    higher = await service.create_fact(
        db, None, body="F", evidence_ids=[source.id], level_rank=30, origin=FactOrigin.AUTO
    )

    assert higher.level_rank == 30


async def test_evidence_from_different_projects_is_refused(
    db: AsyncSession, world: World, github: Connection
) -> None:
    here = (await github.upsert("issue-1")).item
    there = (await Connection(db, world.secret).upsert("issue-2")).item

    with pytest.raises(RuleViolation, match="one project"):
        await extracted_fact(db, here, there)
    with pytest.raises(RuleViolation, match="project of its evidence"):
        await service.create_fact(
            db,
            None,
            body="F",
            evidence_ids=[here.id],
            project_id=uuid.UUID(world.secret),
            origin=FactOrigin.AUTO,
        )
    with pytest.raises(RuleViolation, match="needs a project"):
        await service.create_fact(db, None, body="F", origin=FactOrigin.AUTO)


async def test_database_refuses_evidence_of_another_project(
    db: AsyncSession, world: World, github: Connection
) -> None:
    here = (await github.upsert("issue-1")).item
    there = (await Connection(db, world.secret).upsert("issue-2")).item
    fact = await extracted_fact(db, here)

    db.add(
        FactEvidence(
            project_id=fact.project_id, fact_id=fact.id, source_id=there.id, content_hash="x"
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


async def test_evidence_must_exist_and_cannot_be_a_fact_or_in_the_trash(
    db: AsyncSession, world: World, github: Connection
) -> None:
    source = (await github.upsert("issue-1")).item
    fact = await extracted_fact(db, source)

    with pytest.raises(RuleViolation, match="evidence of another fact"):
        await extracted_fact(db, fact)
    with pytest.raises(ItemNotFound):
        await service.create_fact(
            db, None, body="F", evidence_ids=[uuid.uuid4()], origin=FactOrigin.AUTO
        )
    await service.trash_item(db, world.owner.principal, source.id)
    with pytest.raises(ItemNotFound):
        await extracted_fact(db, source)


async def test_review_mode_of_the_project_decides_for_automatic_facts(
    db: AsyncSession, world: World, github: Connection
) -> None:
    source = (await github.upsert("issue-1")).item

    in_auto = await extracted_fact(db, source)
    await set_review_mode(world, world.general, "queue")
    in_queue = await extracted_fact(db, source)

    assert in_auto.review_status is ReviewStatus.APPROVED
    assert in_queue.review_status is ReviewStatus.PENDING
    assert not in_auto.verified


async def test_agent_written_fact_follows_the_review_mode_and_records_the_client(
    db: AsyncSession, world: World
) -> None:
    await set_review_mode(world, world.general, "queue")
    token_id = uuid.uuid4()
    agent = world.editor.principal.__class__(user_id=world.editor.id, token_id=token_id)

    fact = await service.create_fact(
        db,
        agent,
        body="The deploy runs on Fridays",
        project_id=uuid.UUID(world.general),
        origin=FactOrigin.AUTO,
        source_type="mcp",
        client_name="desktop-agent",
    )

    assert (fact.review_status, fact.origin, fact.source_type) == (
        ReviewStatus.PENDING,
        FactOrigin.AUTO,
        "mcp",
    )
    assert (fact.created_by_user_id, fact.created_by_token_id, fact.client_name) == (
        world.editor.id,
        token_id,
        "desktop-agent",
    )
    # It takes the default level of the project, and is not signed as written by hand.
    assert (fact.level_rank, fact.author_user_id) == (10, None)


async def test_manual_fact_by_an_editor_is_approved_even_in_a_queue(
    db: AsyncSession, world: World
) -> None:
    await set_review_mode(world, world.general, "queue")

    fact = await service.create_fact(
        db, world.editor.principal, body="We ship on Fridays", project_id=uuid.UUID(world.general)
    )

    assert (fact.review_status, fact.origin) == (ReviewStatus.APPROVED, FactOrigin.MANUAL)
    assert (fact.author_user_id, fact.author_name) == (world.editor.id, "Editor")
    with pytest.raises(ValueError, match="principal"):
        await service.create_fact(db, None, body="F", project_id=uuid.UUID(world.general))


async def test_changed_evidence_flags_its_facts_until_it_changes_back(
    db: AsyncSession, github: Connection
) -> None:
    source = (await github.upsert("issue-1", body="original")).item
    other = (await github.upsert("issue-2", body="other")).item
    fact = await extracted_fact(db, source, other)
    unrelated = await extracted_fact(db, other)

    await github.upsert("issue-1", body="edited")
    assert (await reload(db, fact)).evidence_changed is True
    assert (await reload(db, unrelated)).evidence_changed is False

    await github.upsert("issue-1", body="original")
    assert (await reload(db, fact)).evidence_changed is False


# --- Levels (system side) ---------------------------------------------------


async def test_raising_evidence_raises_the_facts_below_it(
    db: AsyncSession, world: World, github: Connection, emitted: list[events.Event]
) -> None:
    source = (await github.upsert("issue-1", level_rank=10)).item
    fact = await extracted_fact(db, source)
    higher = await service.create_fact(
        db, None, body="F", evidence_ids=[source.id], level_rank=30, origin=FactOrigin.AUTO
    )
    await db.commit()
    emitted.clear()

    change = await service.raise_level(db, world.admin.principal, source.id, 20)
    await db.commit()

    assert (change.audience.from_level_rank, change.audience.to_level_rank) == (10, 20)
    assert (await reload(db, fact)).level_rank == 20
    assert (await reload(db, higher)).level_rank == 30
    assert [(event.target_id, event.metadata.get("cause")) for event in emitted] == [
        (str(source.id), None),
        (str(fact.id), "evidence_raised"),
    ]
    assert actions(emitted) == ["raise_level", "raise_level"]


async def test_lowering_evidence_leaves_its_facts_where_they_are(
    db: AsyncSession, world: World, github: Connection
) -> None:
    source = (await github.upsert("issue-1", level_rank=20)).item
    fact = await extracted_fact(db, source)

    await service.lower_level(db, world.admin.principal, source.id, 0)
    await db.commit()

    assert (await reload(db, source)).level_rank == 0
    assert (await reload(db, fact)).level_rank == 20


# --- Purge ------------------------------------------------------------------


async def test_purging_a_source_removes_auto_facts_and_flags_the_others(
    db: AsyncSession, world: World, github: Connection, emitted: list[events.Event]
) -> None:
    source = (await github.upsert("issue-1")).item
    comment = (await github.upsert("comment-1", parent_external_id="issue-1")).item
    kept = (await github.upsert("issue-2")).item
    auto = await extracted_fact(db, source)
    from_comment = await extracted_fact(db, comment, kept)
    verified = await extracted_fact(db, source)
    await service.set_verified(db, world.editor.principal, verified.id, True)
    manual = await service.create_fact(
        db, world.editor.principal, body="By hand", evidence_ids=[source.id, kept.id]
    )
    untouched = await extracted_fact(db, kept)
    await db.commit()
    emitted.clear()

    removed = await service.purge_item(db, source.id)
    await db.commit()

    # The source, its reply and the two unverified auto facts derived from them.
    assert removed == 4
    remaining = set(await db.scalars(select(MemoryItem.id)))
    assert remaining == {kept.id, verified.id, manual.id, untouched.id}
    assert {auto.id, from_comment.id}.isdisjoint(remaining)
    assert (await reload(db, verified)).evidence_lost is True
    assert (await reload(db, manual)).evidence_lost is True
    assert (await reload(db, untouched)).evidence_lost is False
    links = (await db.execute(select(FactEvidence.fact_id, FactEvidence.source_id))).all()
    assert {tuple(link) for link in links} == {(manual.id, kept.id), (untouched.id, kept.id)}
    purged = {event.target_id: event.metadata["reason"] for event in emitted}
    assert purged == {
        str(source.id): "manual",
        str(comment.id): "manual",
        str(auto.id): "evidence_purged",
        str(from_comment.id): "evidence_purged",
    }
    assert set(actions(emitted)) == {"purge"}
    # The audit event says what was purged, never its content.
    assert all("title" not in event.metadata for event in emitted)


async def test_expired_trash_is_purged_and_recent_trash_is_kept(
    db: AsyncSession, world: World, github: Connection
) -> None:
    old = (await github.upsert("old")).item
    await github.upsert("reply", parent_external_id="old")
    recent = (await github.upsert("recent")).item
    live = (await github.upsert("live")).item
    fact = await extracted_fact(db, old)
    await service.trash_item(db, world.editor.principal, old.id)
    await service.trash_item(db, world.editor.principal, recent.id)
    await db.commit()
    retention = timedelta(days=get_settings().trash_retention_days)
    assert retention == timedelta(days=30)
    trashed_at = (await reload(db, old)).trashed_at

    assert await service.purge_expired(db, now=trashed_at + retention - timedelta(hours=1)) == 0
    recent_row = await reload(db, recent)
    recent_row.trashed_at = trashed_at + timedelta(days=1)
    await db.commit()

    purged = await service.purge_expired(db, now=trashed_at + retention + timedelta(minutes=1))
    await db.commit()

    # The item, its reply and the auto fact that went to the trash with it.
    assert purged == 3
    assert set(await db.scalars(select(MemoryItem.id))) == {recent.id, live.id}
    assert await reload(db, fact) is None


async def test_the_trash_is_purged_on_a_schedule(
    db: AsyncSession, github: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "PURGE_BATCH", 2)
    for external_id in ("one", "two", "three", "kept"):
        await github.upsert(external_id)
    for external_id in ("one", "two", "three"):
        await service.delete_source_item(db, connection_id=github.id, external_id=external_id)
    retention = timedelta(days=get_settings().trash_retention_days, minutes=1)
    await db.execute(update(MemoryItem).values(trashed_at=MemoryItem.trashed_at - retention))
    await db.commit()

    # In batches, each committed, until nothing expired is left.
    await tasks.purge_trash.func()

    assert set(await github.items(trashed=None)) == {"kept"}
    jobs.load_tasks()
    assert ("memory.purge_trash", "") in jobs.app.periodic_registry.periodic_tasks


async def test_removing_a_connection_can_purge_what_it_imported(
    db: AsyncSession, world: World, github: Connection
) -> None:
    await github.upsert("issue-1")
    await github.upsert("issue-2")
    other = Connection(db, world.general)
    await other.upsert("issue-1")

    assert await service.purge_connection_items(db, github.id) == 2
    await db.commit()

    assert await github.items(trashed=None) == {}
    assert set(await other.items()) == {"issue-1"}


async def test_trash_takes_auto_facts_and_restore_brings_them_back(
    db: AsyncSession, world: World, github: Connection
) -> None:
    source = (await github.upsert("issue-1")).item
    auto = await extracted_fact(db, source)
    manual = await service.create_fact(
        db, world.editor.principal, body="By hand", evidence_ids=[source.id]
    )
    earlier = await extracted_fact(db, source, body="Trashed on its own before")
    await service.trash_item(db, world.editor.principal, earlier.id)
    await db.commit()

    await service.trash_item(db, world.editor.principal, source.id)
    await db.commit()
    assert (await reload(db, auto)).trashed_at is not None
    assert (await reload(db, manual)).trashed_at is None

    await service.restore_item(db, world.editor.principal, source.id)
    await db.commit()
    assert (await reload(db, source)).trashed_at is None
    assert (await reload(db, auto)).trashed_at is None
    # What was already in the trash did not go there with the source.
    assert (await reload(db, earlier)).trashed_at is not None


# --- Page mirrors -----------------------------------------------------------


async def test_page_is_mirrored_updated_and_removed(
    db: AsyncSession, world: World, emitted: list[events.Event]
) -> None:
    page_id = uuid.uuid4()
    general = uuid.UUID(world.general)

    mirror = await service.mirror_page(
        db,
        page_id=page_id,
        project_id=general,
        level_rank=10,
        title="Runbook",
        body="Restart the worker",
        author_user_id=world.editor.id,
    )
    same = await service.mirror_page(
        db,
        page_id=page_id,
        project_id=general,
        level_rank=10,
        title="Runbook",
        body="Restart the worker",
    )
    await service.mirror_page(
        db,
        page_id=page_id,
        project_id=general,
        level_rank=10,
        title="Runbook",
        body="Restart twice",
    )
    await db.commit()

    assert same.id == mirror.id
    assert (mirror.kind, mirror.source_type, mirror.external_id) == (
        MemoryKind.PAGE,
        "page",
        str(page_id),
    )
    assert (mirror.body, mirror.author_user_id) == ("Restart twice", world.editor.id)
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 1
    assert actions(emitted) == ["create", "update"]

    # The page goes to the trash and comes back.
    assert await service.remove_page_mirror(db, page_id) is True
    assert mirror.trashed_at is not None
    await service.mirror_page(
        db,
        page_id=page_id,
        project_id=general,
        level_rank=10,
        title="Runbook",
        body="Restart twice",
    )
    assert mirror.trashed_at is None

    assert await service.remove_page_mirror(db, page_id, purge=True) is True
    await db.commit()
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 0
    assert await service.remove_page_mirror(db, page_id) is False


async def test_page_mirror_follows_the_level_and_project_of_the_page(
    db: AsyncSession, world: World
) -> None:
    page_id = uuid.uuid4()
    general, secret = uuid.UUID(world.general), uuid.UUID(world.secret)
    mirror = await service.mirror_page(
        db, page_id=page_id, project_id=general, level_rank=10, title="P", body="B"
    )
    auto = await extracted_fact(db, mirror)
    manual = await service.create_fact(
        db, world.editor.principal, body="By hand", evidence_ids=[mirror.id]
    )
    await db.commit()

    # Raising the page raises what was derived from it.
    await service.mirror_page(
        db, page_id=page_id, project_id=general, level_rank=20, title="P", body="B"
    )
    await db.commit()
    assert (await reload(db, auto)).level_rank == 20
    assert (await reload(db, manual)).level_rank == 20

    # Moving the page takes the mirror along; facts never follow into another project.
    await service.mirror_page(
        db, page_id=page_id, project_id=secret, level_rank=20, title="P", body="B"
    )
    await db.commit()
    assert (await reload(db, mirror)).project_id == secret
    assert await reload(db, auto) is None
    kept = await reload(db, manual)
    assert (kept.project_id, kept.evidence_lost) == (general, True)

    with pytest.raises(RuleViolation, match="across workspaces"):
        await service.mirror_page(
            db,
            page_id=page_id,
            project_id=uuid.UUID(world.other_general),
            level_rank=10,
            title="P",
            body="B",
        )


async def test_page_mirror_is_changed_only_through_its_page(db: AsyncSession, world: World) -> None:
    mirror = await service.mirror_page(
        db,
        page_id=uuid.uuid4(),
        project_id=uuid.UUID(world.general),
        level_rank=10,
        title="P",
        body="B",
    )
    await db.commit()
    owner = world.owner.principal

    for change in (
        service.update_item(db, owner, mirror.id, {"title": "X"}),
        service.trash_item(db, owner, mirror.id),
        service.raise_level(db, owner, mirror.id, 20),
        service.lower_level(db, owner, mirror.id, 0),
    ):
        with pytest.raises(RuleViolation, match="mirrors a page"):
            await change


# --- References and summaries -----------------------------------------------


async def test_references_resolve_to_available_restricted_or_removed(
    db: AsyncSession, world: World, github: Connection
) -> None:
    public = (await github.upsert("public", level_rank=0)).item
    confidential = (await github.upsert("confidential", level_rank=30)).item
    private = (await Connection(db, world.secret).upsert("private", level_rank=0)).item
    trashed = (await github.upsert("trashed", level_rank=0)).item
    hidden_trashed = (await github.upsert("hidden-trashed", level_rank=30)).item
    await set_review_mode(world, world.general, "queue")
    pending = await extracted_fact(db, public)
    for item in (trashed, hidden_trashed):
        await service.trash_item(db, world.owner.principal, item.id)
    await db.commit()
    purged = uuid.uuid4()
    ids = [item.id for item in (public, confidential, private, trashed, hidden_trashed, pending)]

    references = await access.resolve_references(db, world.editor.principal, [*ids, purged])

    assert {key: ref.state for key, ref in references.items()} == {
        public.id: ReferenceState.AVAILABLE,
        confidential.id: ReferenceState.RESTRICTED,
        private.id: ReferenceState.RESTRICTED,
        trashed.id: ReferenceState.REMOVED,
        # Not even "it was deleted" is said about what the caller could not read.
        hidden_trashed.id: ReferenceState.RESTRICTED,
        pending.id: ReferenceState.RESTRICTED,
        # Nor whether an id exists at all.
        purged: ReferenceState.RESTRICTED,
    }
    assert [ref.item for ref in references.values() if ref.item is not None] == [public]
    assert await access.resolve_references(db, world.outsider.principal, [public.id]) == {
        public.id: access.RESTRICTED
    }


async def test_summary_is_stored_on_the_item(
    db: AsyncSession, github: Connection, emitted: list[events.Event]
) -> None:
    item = (await github.upsert("issue-1")).item
    emitted.clear()

    await service.set_summary(db, item.id, "Short version")
    await service.set_summary(db, item.id, "Short version")
    await db.commit()

    assert (await reload(db, item)).summary == "Short version"
    assert [(event.action, event.metadata["changed"]) for event in emitted] == [
        ("memory_item.update", ["summary"])
    ]
    with pytest.raises(ItemNotFound):
        await service.set_summary(db, uuid.uuid4(), "x")


async def test_provenance_of_an_import_is_recorded(db: AsyncSession, world: World) -> None:
    result = await service.upsert_source_item(
        db,
        connection_id=uuid.uuid4(),
        project_id=uuid.UUID(world.general),
        level_rank=10,
        source_type="webhook",
        item=SourceItem(external_id="evt-1", type="message", body="hello"),
        provenance=Provenance(user_id=world.admin.id, client_name="webhook"),
    )

    assert (result.item.created_by_user_id, result.item.client_name) == (world.admin.id, "webhook")
    with pytest.raises(ValueError, match="external id"):
        await service.upsert_source_item(
            db,
            connection_id=uuid.uuid4(),
            project_id=uuid.UUID(world.general),
            level_rank=10,
            source_type="webhook",
            item=SourceItem(type="message", body="hello"),
        )
