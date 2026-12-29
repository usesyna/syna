"""The sync engine: cursors and checkpoints, sweeps, restrictions, failures and real connectors."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import (
    AuthenticationError,
    CheckResult,
    ConnectorError,
    ItemDelete,
    ItemUpsert,
    RateLimitedError,
    TransientError,
    WebhookRequest,
)
from syna_connector_sdk.testing import MockSource

from syna.audit.models import AuditEvent
from syna.connections import engine, registry, service, tasks
from syna.connections.errors import ConnectionFailure
from syna.connections.models import (
    ConnectionRun,
    ConnectionScope,
    ConnectionState,
    DeliveryStatus,
    RestrictedItem,
    RestrictionState,
    RunStatus,
    WebhookDelivery,
)
from syna.errors import ApiError
from syna.memory import service as memory_service
from syna.memory.models import MemoryItem, TrashReason

from .conftest import World
from .connection_fakes import (
    TOKEN,
    WEBHOOK_SECRET,
    Crash,
    HooksConnector,
    Scenario,
    expire_lease,
    install,
    item,
    items_of,
    load,
)


async def connect(
    db: AsyncSession,
    world: World,
    *,
    connector: str = "fake",
    level_rank: int = 10,
    config: dict | None = None,
    secrets: dict | None = None,
    transport=None,
) -> uuid.UUID:
    """An active shared connection of Acme's General project, created by the admin."""
    connection = await service.create_connection(
        db,
        world.admin.principal,
        uuid.UUID(world.acme),
        connector_key=connector,
        name=connector.title(),
        scope=ConnectionScope.SHARED,
        level_rank=level_rank,
        config=config,
        secrets=secrets or {"token": TOKEN, "webhook_secret": WEBHOOK_SECRET},
    )
    await db.commit()
    await service.activate(db, world.admin.principal, connection.id, transport=transport)
    await db.commit()
    return connection.id


async def sync(connection_id: uuid.UUID, **options) -> ConnectionRun:
    run_id = await engine.run_sync(connection_id, force=True, **options)
    assert run_id is not None
    async with engine.SessionLocal() as session:
        return await session.get(ConnectionRun, run_id)


def totals(run: ConnectionRun) -> tuple:
    return (run.seen, run.created, run.updated, run.deleted, run.skipped, run.failed)


# --- Cursors and checkpoints ------------------------------------------------


async def test_a_sync_resumes_from_the_last_checkpoint(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1), item(2)], [item(3)]]))
    connection_id = await connect(db, world)

    first = await sync(connection_id)

    assert first.status is RunStatus.SUCCEEDED
    assert totals(first) == (3, 3, 0, 0, 0, 0)
    assert first.message == "Items: 3 new."
    assert first.full is True
    assert (await load(db, connection_id)).cursor == {"page": 2}

    scenario.pages.append([item(4), item(1, title="Renamed"), "2"])
    second = await sync(connection_id)

    assert scenario.cursors == [{}, {"page": 2}]
    assert totals(second) == (3, 1, 1, 1, 0, 0)
    assert second.full is False
    stored = await items_of(db, connection_id)
    assert stored["1"].title == "Renamed"
    assert stored["2"].trash_reason is TrashReason.SOURCE
    connection = await load(db, connection_id)
    assert connection.cursor == {"page": 3}
    assert connection.next_sync_at > datetime.now(UTC) + timedelta(minutes=59)
    assert connection.lease_token is None


async def test_a_crash_between_checkpoints_loses_and_duplicates_nothing(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(
        monkeypatch,
        Scenario(pages=[[item(1), item(2)], [item(3), item(4)], [item(5)]]),
    )
    scenario.crash_at[1] = Crash()
    connection_id = await connect(db, world)

    with pytest.raises(Crash):
        await engine.run_sync(connection_id, force=True)

    # The page in progress was not committed; the cursor is the one of the last checkpoint.
    assert set(await items_of(db, connection_id)) == {"1", "2"}
    assert (await load(db, connection_id)).cursor == {"page": 1}
    # Another run waits for the lease of the dead one to expire.
    assert await engine.run_sync(connection_id, force=True) is None
    await expire_lease(db, connection_id)

    resumed = await sync(connection_id)

    assert scenario.cursors[-1] == {"page": 1}
    assert totals(resumed) == (3, 3, 0, 0, 0, 0)
    assert set(await items_of(db, connection_id)) == {"1", "2", "3", "4", "5"}
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 5
    statuses = await db.scalars(select(ConnectionRun.status).order_by(ConnectionRun.created_at))
    assert list(statuses) == [RunStatus.INTERRUPTED, RunStatus.SUCCEEDED]


async def test_a_full_sync_sweeps_what_the_source_no_longer_has(
    db: AsyncSession, world: World, monkeypatch, api
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1), item(2), item(3)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages = [[item(1), item(3)]]

    incremental = await sync(connection_id)
    assert set(await items_of(db, connection_id)) == {"1", "2", "3"}
    assert incremental.deleted == 0

    response = await world.admin.client.post(
        f"/connections/{connection_id}/sync", json={"full": True}
    )
    assert response.status_code == 200
    full = await sync(connection_id)

    assert full.full is True
    assert full.deleted == 1
    stored = await items_of(db, connection_id)
    assert stored["2"].trashed_at is not None
    assert stored["1"].trashed_at is None
    assert (await load(db, connection_id)).full_sync_started_at is None


async def test_an_interrupted_full_sync_sweeps_only_when_it_completes(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)], [item(2)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages = [[item(1)], [item(3)]]
    scenario.fail_at[1] = TransientError("Down for a moment.")
    await load(db, connection_id)
    connection = await load(db, connection_id)
    connection.cursor = {}
    await db.commit()

    failed = await sync(connection_id)
    assert failed.status is RunStatus.FAILED
    assert (await items_of(db, connection_id))["2"].trashed_at is None

    resumed = await sync(connection_id)
    assert resumed.status is RunStatus.SUCCEEDED
    assert resumed.deleted == 1
    assert (await items_of(db, connection_id))["2"].trashed_at is not None


async def test_two_runs_of_a_connection_never_overlap(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]], release=asyncio.Event()))
    connection_id = await connect(db, world)

    first = asyncio.create_task(engine.run_sync(connection_id, force=True))
    await asyncio.wait_for(scenario.started.wait(), 5)

    assert await engine.run_sync(connection_id, force=True) is None
    response = await world.admin.client.post(f"/connections/{connection_id}/sync", json={})
    assert response.status_code == 409
    scenario.release.set()
    assert await first is not None
    assert len(scenario.cursors) == 1


async def _held(world: World, monkeypatch, db: AsyncSession) -> tuple:
    """A sync of two pages, held before its second page; returns what drives it."""
    scenario = install(monkeypatch, Scenario(pages=[[item(1)], [item(2)]]))
    connection_id = await connect(db, world)
    resume = asyncio.Event()
    scenario.hold_at[1] = resume
    running = asyncio.create_task(engine.run_sync(connection_id, force=True))
    await asyncio.wait_for(scenario.holding.wait(), 5)
    return scenario, connection_id, resume, running


async def test_a_new_target_stops_the_running_sync_before_its_next_write(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario, connection_id, resume, running = await _held(world, monkeypatch, db)

    response = await world.admin.client.patch(
        f"/connections/{connection_id}", json={"level_rank": 20}
    )
    assert response.status_code == 200
    resume.set()
    run_id = await running

    async with engine.SessionLocal() as session:
        stopped = await session.get(ConnectionRun, run_id)
    assert stopped.status is RunStatus.INTERRUPTED
    assert stopped.message.startswith("Stopped because the settings of the connection changed")
    stored = await items_of(db, connection_id)
    assert {key: entry.level_rank for key, entry in stored.items()} == {"1": 10}
    connection = await load(db, connection_id)
    assert connection.cursor == {"page": 1}
    # Due at once: the next sync goes on with the new target.
    assert connection.next_sync_at <= datetime.now(UTC)
    async with engine.SessionLocal() as session:
        assert connection_id in await engine.due_connections(session)

    await sync(connection_id)
    assert scenario.cursors[-1] == {"page": 1}
    stored = await items_of(db, connection_id)
    assert {key: entry.level_rank for key, entry in stored.items()} == {"1": 10, "2": 20}


async def test_new_settings_are_not_overwritten_by_the_checkpoint_of_a_running_sync(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario, connection_id, resume, running = await _held(world, monkeypatch, db)

    response = await world.admin.client.patch(
        f"/connections/{connection_id}", json={"config": {"collections": ["a"]}}
    )
    assert response.status_code == 200
    resume.set()
    await running

    assert set(await items_of(db, connection_id)) == {"1"}
    connection = await load(db, connection_id)
    assert (connection.cursor, connection.lease_token) == ({}, None)
    await sync(connection_id)
    assert scenario.cursors[-1] == {}


async def test_items_that_cannot_be_stored_are_counted_and_others_go_on(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1), item(2, type="x" * 65)]]))
    connection_id = await connect(db, world)

    run = await sync(connection_id)

    assert totals(run) == (2, 1, 0, 0, 0, 1)
    assert run.errors == [
        {
            "external_id": "2",
            "message": "This item could not be stored: invalid type.",
            "code": "connection.item.invalid",
            "params": {"fields": ["type"]},
        }
    ]
    assert run.message == "Items: 1 new. 1 could not be stored."


def failing_storage(monkeypatch, *external_ids: str) -> set[str]:
    """Storing these items fails, as a database error would, until they leave the set."""
    failing = set(external_ids)
    upsert = memory_service.upsert_source_item

    async def flaky(session, **options):
        if options["item"].external_id in failing:
            raise RuntimeError("the database went away")
        return await upsert(session, **options)

    monkeypatch.setattr(memory_service, "upsert_source_item", flaky)
    return failing


async def test_an_item_that_cannot_be_stored_holds_its_batch_back_until_it_is(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1), item(2)], [item(3)]]))
    connection_id = await connect(db, world)
    failing = failing_storage(monkeypatch, "2")

    for attempt in range(1, engine.MAX_FAILURES + 1):
        run = await sync(connection_id)
        assert (run.status, run.error_code) == (RunStatus.FAILED, "internal_error")
        assert run.message == "An item of the source could not be stored."
        connection = await load(db, connection_id)
        assert (connection.cursor, connection.consecutive_failures) == ({}, attempt)
        assert await items_of(db, connection_id) == {}
    assert connection.state == "error"
    assert "An item of the source could not be stored." in connection.error_message

    failing.clear()
    await world.admin.client.post(f"/connections/{connection_id}/retry")
    assert (await sync(connection_id)).status is RunStatus.SUCCEEDED
    assert set(await items_of(db, connection_id)) == {"1", "2", "3"}


async def test_a_full_sync_that_could_not_store_an_item_removes_nothing(
    db: AsyncSession, world: World, monkeypatch, api
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1), item(2)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages = [[item(1), item(2, title="New")], [item(3)]]
    response = await world.admin.client.post(
        f"/connections/{connection_id}/sync", json={"full": True}
    )
    assert response.status_code == 200
    failing = failing_storage(monkeypatch, "2")

    assert (await sync(connection_id)).status is RunStatus.FAILED
    failing.clear()
    assert (await sync(connection_id)).status is RunStatus.SUCCEEDED

    stored = await items_of(db, connection_id)
    assert {key: (entry.title, entry.trashed_at) for key, entry in stored.items()} == {
        "1": ("Item 1", None),
        "2": ("New", None),
        "3": ("Item 3", None),
    }


async def test_an_item_the_source_sends_invalid_is_kept_by_the_next_sweep(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1), item(2)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages = [[item(1), item(2, type="x" * 65)]]
    await world.admin.client.post(f"/connections/{connection_id}/sync", json={"full": True})

    full = await sync(connection_id)
    later = await sync(connection_id)

    assert (full.status, full.failed, later.status) == (RunStatus.SUCCEEDED, 1, RunStatus.SUCCEEDED)
    stored = await items_of(db, connection_id)
    # Its last valid version stays: the source still has it.
    assert stored["2"].trashed_at is None


async def test_items_of_a_parent_never_imported_go_with_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(
        monkeypatch,
        Scenario(
            pages=[[item(1, parent_external_id="channel"), item(2, parent_external_id="channel")]]
        ),
    )
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages.append(["channel"])

    run = await sync(connection_id)

    assert run.deleted == 1
    assert all(entry.trashed_at for entry in (await items_of(db, connection_id)).values())


async def test_a_prefix_delete_removes_every_item_whose_id_starts_with_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(
        monkeypatch,
        Scenario(
            pages=[
                [
                    item("12#1", parent_external_id="12:repository"),
                    # Stored before its parent, and stored before parents existed.
                    item("12#comment-5", parent_external_id="12#9"),
                    item("12#2"),
                    item("12:file:README.md", parent_external_id="12:files"),
                    item("12#comment-6", parent_external_id="12#1"),
                    # Another container whose id starts with the same digits.
                    item("123#1", parent_external_id="123:repository"),
                    item("123:file:a.md"),
                ]
            ]
        ),
    )
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages.append([ItemDelete("12#", prefix=True), ItemDelete("12:", prefix=True)])

    run = await sync(connection_id)

    assert run.deleted == 2
    stored = await items_of(db, connection_id)
    assert {key for key, entry in stored.items() if entry.trashed_at is None} == {
        "123#1",
        "123:file:a.md",
    }
    # A delivery stored for later keeps the prefix.
    event = ItemDelete("12#", prefix=True)
    assert engine._decode(engine._encode(event)) == event
    assert engine._decode(engine._encode(ItemDelete("12#1"))) == ItemDelete("12#1")


# --- Audit ------------------------------------------------------------------


async def test_a_run_writes_one_audit_event_with_its_totals(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(pages=[[item(n) for n in range(25)], [item(n) for n in range(25, 40)]]),
    )
    connection_id = await connect(db, world)

    await sync(connection_id)

    events = list(
        await db.scalars(select(AuditEvent).where(AuditEvent.target_id == str(connection_id)))
    )
    imports = await db.scalar(
        select(func.count()).where(AuditEvent.action.startswith("memory_item."))
    )
    assert imports == 0
    [run] = [event for event in events if event.action == "connection.sync"]
    assert (run.details["status"], run.outcome) == ("succeeded", "success")
    # Totals count items some audit readers cannot see: they stay in the run history.
    assert set(run.details) == {"run_id", "trigger", "full", "status", "error_code"}
    recorded = await db.get(engine.ConnectionRun, uuid.UUID(run.details["run_id"]))
    assert recorded.created == 40


# --- Restricted content -----------------------------------------------------


async def test_restricted_items_go_up_and_never_come_down_on_their_own(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, restricted=True), item(2)]]))
    connection_id = await connect(db, world, level_rank=10)
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    assert (stored["1"].level_rank, stored["2"].level_rank) == (30, 10)

    # The source lifts the restriction of 1 and restricts 2.
    scenario.pages.append(
        [item(1, title="Open now", restricted=False), item(2, title="Closed", restricted=True)]
    )
    await sync(connection_id)

    stored = await items_of(db, connection_id)
    assert (stored["1"].level_rank, stored["2"].level_rank) == (30, 30)
    states = dict(
        (
            await db.execute(
                select(RestrictedItem.item_id, RestrictedItem.state).where(
                    RestrictedItem.connection_id == connection_id
                )
            )
        ).all()
    )
    assert states == {
        stored["1"].id: RestrictionState.LIFTED,
        stored["2"].id: RestrictionState.RESTRICTED,
    }
    await db.commit()

    # The admin (clearance 20) cannot read the item, so it is not listed for them.
    url = f"/connections/{connection_id}/unrestricted"
    assert (await world.admin.client.get(url)).json() == []
    assert (await world.admin.client.post(f"{url}/{stored['1'].id}/accept")).status_code == 404
    # The owner can; accepting lowers it through the audited lowering of the memory.
    listed = (await world.owner.client.get(url)).json()
    assert [(entry["item_id"], entry["title"]) for entry in listed] == [
        (str(stored["1"].id), "Open now")
    ]
    assert (await world.owner.client.post(f"{url}/{stored['1'].id}/accept")).status_code == 204
    assert (await world.owner.client.post(f"{url}/{stored['2'].id}/accept")).status_code == 404

    assert (await items_of(db, connection_id))["1"].level_rank == 10
    lowered = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "memory_item.lower_level",
            AuditEvent.target_id == str(stored["1"].id),
        )
    )
    assert (lowered.details["from"], lowered.details["to"], lowered.actor_user_id) == (
        30,
        10,
        world.owner.id,
    )


async def test_a_restriction_is_applied_even_when_the_new_version_cannot_be_stored(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1), item(2)]]))
    connection_id = await connect(db, world, level_rank=10)
    await sync(connection_id)

    # The source restricts both; the new version of 2 has a type storage refuses.
    scenario.pages.append(
        [item(1, restricted=True), item(2, type="x" * 65, title="Secret", restricted=True)]
    )
    run = await sync(connection_id)

    assert (run.status, run.failed) == (RunStatus.SUCCEEDED, 1)
    assert (await load(db, connection_id)).cursor == {"page": 2}
    stored = await items_of(db, connection_id)
    assert (stored["1"].level_rank, stored["2"].level_rank) == (30, 30)
    # The stored version of 2 stays as it was, now at the top level.
    assert stored["2"].title == "Item 2"
    restricted = await db.scalar(
        select(RestrictedItem.state).where(RestrictedItem.item_id == stored["2"].id)
    )
    assert restricted is RestrictionState.RESTRICTED


async def test_details_storage_cannot_keep_are_fitted_instead_of_failing_the_item(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world, level_rank=10)
    await sync(connection_id)

    scenario.pages.append(
        [
            item(
                1,
                title="Secret\x00plan",
                body="Body\x00",
                url="https://x/" + "a" * 3000,
                author={"name": "N" * 300, "external_id": "i" * 300},
                labels=("l" * 200,),
                restricted=True,
            )
        ]
    )
    run = await sync(connection_id)

    assert (run.status, run.failed, run.updated) == (RunStatus.SUCCEEDED, 0, 1)
    stored = (await items_of(db, connection_id))["1"]
    assert (stored.level_rank, stored.url, stored.title, stored.body) == (
        30,
        None,
        "Secretplan",
        "Body",
    )
    assert (len(stored.author_name), stored.author_external_id) == (255, None)
    assert stored.labels == ["l" * 120]


async def test_keeping_an_item_restricted_clears_the_flag(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, restricted=True)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages.append([item(1, title="Open", restricted=False)])
    await sync(connection_id)
    item_id = (await items_of(db, connection_id))["1"].id
    await db.commit()

    kept = await world.owner.client.post(
        f"/connections/{connection_id}/unrestricted/{item_id}/keep"
    )

    assert kept.status_code == 204
    assert (await world.owner.client.get(f"/connections/{connection_id}/unrestricted")).json() == []
    assert (await items_of(db, connection_id))["1"].level_rank == 30


# --- Failures ---------------------------------------------------------------


async def test_a_rate_limit_waits_as_asked_and_keeps_the_progress(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)], [item(2)]]))
    scenario.fail_at[1] = RateLimitedError(retry_after=900)
    connection_id = await connect(db, world)
    before = datetime.now(UTC)

    run = await sync(connection_id)

    assert (run.status, run.error_code) == (RunStatus.FAILED, "rate_limited")
    connection = await load(db, connection_id)
    assert connection.state == "active"
    assert connection.cursor == {"page": 1}
    assert before + timedelta(seconds=900) <= connection.next_sync_at
    assert connection.next_sync_at <= datetime.now(UTC) + timedelta(seconds=950)
    shown = (await world.admin.client.get(f"/connections/{connection_id}")).json()
    assert shown["health"]["problem"]["code"] == "rate_limited"
    assert shown["health"]["sentence"].endswith("It is retried automatically.")

    # Even repeated, a rate limit never stops the connection.
    for _ in range(engine.MAX_FAILURES):
        scenario.fail_at[1] = RateLimitedError(retry_after=5)
        await sync(connection_id)
    assert (await load(db, connection_id)).state == "active"
    # Nor do those pauses count as failures when something else goes wrong once.
    scenario.fail_at[1] = ConnectorError("The source answered 400.")
    await sync(connection_id)
    assert (await load(db, connection_id)).state == "active"

    resumed = await sync(connection_id)
    assert scenario.cursors[-1] == {"page": 1}
    assert resumed.status is RunStatus.SUCCEEDED
    assert set(await items_of(db, connection_id)) == {"1", "2"}
    assert (await load(db, connection_id)).consecutive_failures == 0


async def test_rejected_credentials_stop_the_connection_until_retried(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    scenario.fail_at[0] = AuthenticationError(
        "The source rejected the credentials.", fix="Create a new token and save it."
    )
    connection_id = await connect(db, world)

    run = await sync(connection_id)

    connection = await load(db, connection_id)
    assert (run.status, run.error_code) == (RunStatus.FAILED, "authentication_failed")
    assert (connection.state, connection.next_sync_at) == ("error", None)
    shown = (await world.admin.client.get(f"/connections/{connection_id}")).json()
    assert shown["health"]["sentence"] == (
        "Stopped: The source rejected the credentials. Create a new token and save it."
    )
    assert await engine.run_sync(connection_id, force=True) is None
    async with engine.SessionLocal() as session:
        assert connection_id not in await engine.due_connections(session)

    retried = await world.admin.client.post(f"/connections/{connection_id}/retry")
    assert retried.json()["state"] == "active"
    assert (await sync(connection_id)).status is RunStatus.SUCCEEDED


async def test_repeated_failures_back_off_then_stop(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world)
    delays = []
    for _ in range(engine.MAX_FAILURES):
        scenario.fail_at[0] = ConnectorError("The source answered 400.")
        started = datetime.now(UTC)
        await sync(connection_id)
        connection = await load(db, connection_id)
        if connection.next_sync_at is not None:
            delays.append(connection.next_sync_at - started)

    assert delays == sorted(delays)
    assert delays[0] >= timedelta(minutes=1)
    assert connection.state == "error"
    assert connection.error_message.startswith(f"The last {engine.MAX_FAILURES} imports failed.")


async def test_an_unexpected_exception_is_a_failed_run_without_details(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    scenario.fail_at[0] = RuntimeError("secret internals")
    connection_id = await connect(db, world)

    run = await sync(connection_id)

    assert (run.error_code, run.message) == ("internal_error", "The connector failed unexpectedly.")
    assert (await load(db, connection_id)).state == "active"


async def test_a_connector_with_nothing_to_pull_is_not_a_failure(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    hooks = HooksConnector()
    monkeypatch.setitem(registry.get_registry().connectors, "hooks", hooks)
    install(monkeypatch)
    connection_id = await connect(db, world, connector="hooks")
    await db.execute(
        text(
            "INSERT INTO memory_items (kind, workspace_id, project_id, level_rank, source_type, "
            "connection_id, external_id, item_type, content_hash) VALUES ('source', :w, :p, 10, "
            "'hooks', :c, 'pushed', 'document', 'x')"
        ),
        {"w": world.acme, "p": world.general, "c": connection_id},
    )
    await db.commit()

    run = await sync(connection_id)

    assert (run.status, run.error_code) == (RunStatus.SUCCEEDED, None)
    assert run.message.startswith("Nothing to import")
    connection = await load(db, connection_id)
    assert (connection.state, connection.next_sync_at, connection.consecutive_failures) == (
        "active",
        None,
        0,
    )
    # No sweep: the pushed item stays.
    assert (await items_of(db, connection_id))["pushed"].trashed_at is None
    async with engine.SessionLocal() as session:
        assert connection_id not in await engine.due_connections(session)


# --- Scheduling and owners --------------------------------------------------


async def test_the_scheduler_enqueues_due_connections_once(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)]]))
    due = await connect(db, world)
    later = await connect(db, world)
    connection = await load(db, later)
    connection.next_sync_at = datetime.now(UTC) + timedelta(hours=1)
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    await tasks.schedule.func()
    await tasks.schedule.func()

    rows = await db.execute(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = 'connections.sync'")
    )
    assert [row.args for row in rows] == [{"connection_id": str(due)}]


async def test_a_personal_connection_pauses_when_its_owner_loses_access(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection = await service.create_connection(
        db,
        world.editor.principal,
        uuid.UUID(world.acme),
        connector_key="fake",
        name="Mine",
        scope=ConnectionScope.PERSONAL,
        secrets={"token": TOKEN},
    )
    await db.commit()
    await service.activate(db, world.editor.principal, connection.id)
    await db.commit()
    await sync(connection.id)
    [stored] = (await items_of(db, connection.id)).values()
    assert (stored.audience_id, stored.level_rank) == (connection.audience_id, 10)

    # Lowering the editor's clearance below the connection level is caught at the next run.
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
    )
    assert response.status_code == 200
    assert await engine.run_sync(connection.id, force=True) is None
    paused = await load(db, connection.id)
    assert paused.state == "paused"
    # Above the owner's clearance now, the connection is out of their sight like its items.
    resume = await world.editor.client.post(f"/connections/{connection.id}/resume")
    assert resume.status_code == 404


# --- Real connectors, mocked sources ----------------------------------------


async def test_github_happy_path(db: AsyncSession, world: World) -> None:
    api = "https://api.github.com"
    source = MockSource()
    source.add("GET", f"{api}/user", json={"login": "ada", "id": 7})
    repo = {"id": 1, "full_name": "octo/app", "html_url": "https://github.com/octo/app"}
    source.add("GET", f"{api}/repos/octo/app", json=repo)
    issue = {
        "id": 5001,
        "number": 1,
        "title": "Login fails",
        "body": "Steps",
        "state": "open",
        "html_url": "https://github.com/octo/app/issues/1",
        "user": {"login": "ada", "id": 7},
        "labels": [],
        "assignees": [],
        "milestone": None,
        "created_at": "2026-01-01T09:00:00Z",
        "updated_at": "2026-02-01T10:00:00Z",
    }
    source.add("GET", f"{api}/repos/octo/app/issues", json=[issue])
    source.add("GET", f"{api}/repos/octo/app/issues/comments", json=[])
    connection_id = await connect(
        db,
        world,
        connector="github",
        # Issues only: files and releases are covered by the suite of the connector.
        config={"repositories": ["octo/app"], "documentation": False, "releases": False},
        secrets={"access_token": "github_pat_TEST1234567890"},
        transport=source.transport,
    )

    run = await sync(connection_id, transport=source.transport)

    assert run.status is RunStatus.SUCCEEDED, run.message
    [stored] = (await items_of(db, connection_id)).values()
    assert (stored.title, stored.source_type, stored.item_type) == (
        "Login fails",
        "github",
        "issue",
    )


# --- Actions ----------------------------------------------------------------


async def _comment(world: World, connection_id: uuid.UUID) -> dict:
    """The editor comments on item 1, in a transaction of its own, as a request would."""
    async with engine.SessionLocal() as session:
        output = await service.run_action(
            session,
            world.editor.principal,
            connection_id,
            "comment",
            {"item": "1", "text": "Done"},
        )
        await session.commit()
        return output


async def _raise(world: World, item_id: uuid.UUID, *, commit: asyncio.Event | None = None):
    async with engine.SessionLocal() as session:
        await memory_service.raise_level(session, world.admin.principal, item_id, 20)
        if commit is not None:
            await commit.wait()
        await session.commit()


async def test_a_level_raise_waits_for_an_action_on_the_item_in_flight(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]], action_release=asyncio.Event()))
    connection_id = await connect(db, world, level_rank=10)
    await sync(connection_id)
    item_id = (await items_of(db, connection_id))["1"].id
    await db.commit()

    action = asyncio.create_task(_comment(world, connection_id))
    await asyncio.wait_for(scenario.action_started.wait(), 5)
    raising = asyncio.create_task(_raise(world, item_id))
    try:
        await asyncio.sleep(0.5)
        # The action reached the source while the editor could read the item: the raise waits.
        assert not raising.done()
    finally:
        scenario.action_release.set()
        done = await asyncio.wait_for(asyncio.gather(action, raising, return_exceptions=True), 5)

    assert done[0]["id"] == "comment-1"
    assert done[1] is None
    assert (await items_of(db, connection_id))["1"].level_rank == 20


async def test_an_action_waits_for_a_level_raise_under_way_then_is_refused(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world, level_rank=10)
    await sync(connection_id)
    item_id = (await items_of(db, connection_id))["1"].id
    await db.commit()

    commit = asyncio.Event()
    raising = asyncio.create_task(_raise(world, item_id, commit=commit))
    await asyncio.sleep(0.3)
    action = asyncio.create_task(_comment(world, connection_id))
    try:
        await asyncio.sleep(0.5)
        assert not action.done()
    finally:
        commit.set()
        done = await asyncio.wait_for(asyncio.gather(raising, action, return_exceptions=True), 5)

    assert done[0] is None
    assert isinstance(done[1], ApiError)
    assert done[1].code == "connection.action_target_not_found"
    assert scenario.actions_run == []


async def test_an_action_the_source_does_not_finish_in_time_is_a_failure(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]], action_release=asyncio.Event()))
    connection_id = await connect(db, world, level_rank=10)
    await sync(connection_id)
    monkeypatch.setattr(service, "ACTION_TIMEOUT_SECONDS", 0.3)

    with pytest.raises(ConnectionFailure) as failure:
        await _comment(world, connection_id)

    assert failure.value.problem.code == "source_unavailable"
    assert "did not answer in time" in failure.value.problem.message
    assert scenario.actions_run == []


async def _jira(db: AsyncSession, world: World) -> tuple[uuid.UUID, MockSource]:
    """A Jira connection of Acme that imported DOCS-1, which Jira restricts."""
    site = "https://acme.atlassian.net"
    api = f"{site}/rest/api/3"
    source = MockSource()
    source.add(
        "GET", f"{api}/myself", json={"accountId": "1", "displayName": "Ada", "timeZone": "UTC"}
    )
    source.add("GET", f"{api}/field", json=[])
    source.add("GET", f"{api}/project/DOCS", json={"id": "10000", "key": "DOCS", "name": "Docs"})
    source.add(
        "GET",
        f"{api}/mypermissions",
        json={"permissions": {"BROWSE_PROJECTS": {"havePermission": True}}},
    )
    fields = {
        "summary": "Write the guide",
        "description": None,
        "status": {"name": "To Do", "statusCategory": {"name": "To Do"}},
        "issuetype": {"name": "Task"},
        "priority": None,
        "assignee": None,
        "reporter": None,
        "labels": [],
        "parent": None,
        "project": {"id": "10000", "key": "DOCS", "name": "Docs"},
        "security": {"id": "1", "name": "Staff"},
        "created": "2026-01-01T09:00:00.000+0000",
        "updated": "2026-02-01T10:00:00.000+0000",
        "comment": {"comments": [], "startAt": 0, "maxResults": 0, "total": 0},
    }
    source.add(
        "GET",
        f"{api}/search/jql",
        json={"issues": [{"id": "20001", "key": "DOCS-1", "fields": fields}], "isLast": True},
    )
    connection_id = await connect(
        db,
        world,
        connector="jira",
        config={"site_url": site, "projects": ["DOCS"], "restricted_content": "import"},
        secrets={"email": "ada@acme.example", "api_token": "ATATT3xTEST1234567890"},
        transport=source.transport,
    )
    run = await sync(connection_id, transport=source.transport)
    assert run.status is RunStatus.SUCCEEDED, run.message
    return connection_id, source


async def test_jira_happy_path(db: AsyncSession, world: World) -> None:
    connection_id, _ = await _jira(db, world)

    [stored] = (await items_of(db, connection_id)).values()
    assert (stored.title, stored.source_type) == ("DOCS-1: Write the guide", "jira")
    # Jira restricts it with a security level: kept at the top level.
    assert stored.level_rank == 30


async def test_a_restricted_jira_issue_is_not_changed_for_who_cannot_read_it(
    db: AsyncSession, world: World
) -> None:
    connection_id, source = await _jira(db, world)
    transitions = "/rest/api/3/issue/DOCS-1/transitions"

    async def transition(actor) -> None:
        await service.run_action(
            db,
            actor.principal,
            connection_id,
            "transition_issue",
            {"issue": "DOCS-1", "transition": "Done"},
            transport=source.transport,
        )

    with pytest.raises(ApiError) as refused:
        await transition(world.editor)
    assert refused.value.code == "connection.action_target_not_found"
    assert not any(request.url.path == transitions for request in source.requests)

    # The owner reads it: the action reaches Jira.
    with pytest.raises(ConnectionFailure):
        await transition(world.owner)
    assert any(request.url.path == transitions for request in source.requests)


async def test_webhook_connector_happy_path(db: AsyncSession, world: World, anonymous) -> None:
    secret = "another-long-shared-secret"
    connection_id = await connect(
        db,
        world,
        connector="webhook",
        config={"authentication": "bearer"},
        secrets={"secret": secret},
    )
    connection = await load(db, connection_id)
    body = b'{"title": "Deploy done", "body": "Version 2 is live"}'

    response = await anonymous.post(
        f"/hooks/{connection.hook_id}",
        content=body,
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert response.status_code == 202
    delivery = await db.scalar(text("SELECT id FROM connection_deliveries"))
    await db.commit()
    await engine.apply_delivery(delivery)

    [stored] = (await items_of(db, connection_id)).values()
    assert (stored.title, stored.body) == ("Deploy done", "Version 2 is live")
    assert stored.external_id.startswith("sha256:")
    # Its last import is the delivery: a source that sends its items has no runs.
    await db.refresh(connection)
    assert connection.last_success_at is not None
    # Noted again when the worker stopped between applying it and noting it.
    connection.last_success_at = None
    await db.commit()
    await engine.apply_delivery(delivery)
    await db.refresh(connection)
    assert connection.last_success_at is not None
    assert len(await items_of(db, connection_id)) == 1


@pytest.mark.parametrize("fail_first", [False, True])
async def test_git_webhook_claim_skips_duplicates_and_can_be_retried(
    db: AsyncSession, world: World, monkeypatch, fail_first: bool
) -> None:
    connector = registry.get_connector("git")
    monkeypatch.setattr(connector, "check", AsyncMock(return_value=CheckResult.success("Ready")))
    connection_id = await connect(
        db,
        world,
        connector="git",
        config={"url": "ssh://git@git.example/repo"},
        secrets={"webhook_secret": WEBHOOK_SECRET},
    )
    connection = await load(db, connection_id)
    connection.cursor = {"ssh_host_key": "saved"}
    await db.commit()
    events = [ItemUpsert(item(1))]
    pushed = AsyncMock(return_value=events)
    monkeypatch.setattr(connector, "_pushed", pushed)
    handle = AsyncMock(wraps=connector.handle_webhook)
    monkeypatch.setattr(connector, "handle_webhook", handle)
    request = WebhookRequest(b"{}", {"X-Gitlab-Token": WEBHOOK_SECRET, "Webhook-Id": "123"})
    if fail_first:
        # A trust error propagates from handle_webhook (transient errors normally defer to sync).
        handle.side_effect = ConnectorError("Host key changed")
        with pytest.raises(ConnectorError, match="Host key changed"):
            await engine.receive_webhook(db, connection, request)
        await db.commit()
        rejected = (await db.scalars(select(WebhookDelivery))).one()
        assert rejected.status is DeliveryStatus.REJECTED
        assert rejected.delivery_id is None
        handle.side_effect = None
    accepted = await engine.receive_webhook(db, connection, request)
    assert accepted.status is DeliveryStatus.PENDING
    await db.commit()
    duplicate = await engine.receive_webhook(db, connection, request)
    assert duplicate.status is DeliveryStatus.DUPLICATE
    assert handle.await_count == 1 + fail_first
    assert pushed.await_args.args[0].cursor == connection.cursor
    stored = await db.get(WebhookDelivery, accepted.delivery)
    assert stored.delivery_id == "webhook-id:123"
    assert stored.event_count == 1
    assert stored.events == [engine._encode(events[0])]
    assert stored.message is None
    assert stored.processed_at is None


@pytest.mark.parametrize("step", ["check", "discover", "estimate"])
async def test_git_setup_persists_enrollment_on_failure_and_through_activation(
    db: AsyncSession, world: World, monkeypatch, step: str
) -> None:
    connector = registry.get_connector("git")
    connection = await service.create_connection(
        db,
        world.admin.principal,
        uuid.UUID(world.acme),
        connector_key="git",
        name="Docs",
        scope=ConnectionScope.SHARED,
        config={"url": "ssh://git@git.example/repo"},
        secrets={"ssh_private_key": "deploy"},
    )
    await db.commit()
    pin = {"ssh_host_key": "saved"}

    async def enroll(ctx):
        ctx.cursor.update(pin)
        await ctx.persist_cursor()
        ctx.cursor["commit"] = "draft"
        if step == "check":
            return CheckResult.failure("Deploy key refused")
        raise AuthenticationError("Deploy key refused")

    monkeypatch.setattr(connector, step, enroll)
    outcome = await getattr(service, step)(connection)
    assert not outcome.ok
    assert "Deploy key refused" in outcome.message
    async with engine.SessionLocal() as reader:
        assert (await load(reader, connection.id)).cursor == {**pin, "commit": "draft"}

    ready = AsyncMock(return_value=CheckResult.success("Ready"))
    monkeypatch.setattr(connector, "check", ready)
    async with engine.SessionLocal() as session:
        active = await service.activate(session, world.admin.principal, connection.id)
        assert active.cursor == pin
        active.cursor = {**pin, "commit": "new"}
        await session.commit()
    assert ready.await_args.args[0].cursor == {**pin, "commit": "draft"}

    # A setup call holding the earlier draft cannot overwrite an active connection's cursor.
    async def active_check(ctx):
        await ctx.persist_cursor()
        ctx.cursor["commit"] = "stale"
        return CheckResult.success("Ready")

    monkeypatch.setattr(connector, "check", active_check)
    assert (await service.check(connection)).ok
    assert (await load(db, connection.id)).cursor == {**pin, "commit": "new"}


@pytest.mark.parametrize(
    ("change", "expected_cursor"),
    [
        ("host_before_probe", {}),
        ("repository", {"ssh_host_key": "checked"}),
        ("pin", {"ssh_host_key": "replacement"}),
    ],
)
async def test_activation_rejects_a_change_during_check(
    db: AsyncSession, world: World, monkeypatch, change: str, expected_cursor: dict
) -> None:
    connector = registry.get_connector("git")
    connection = await service.create_connection(
        db,
        world.admin.principal,
        uuid.UUID(world.acme),
        connector_key="git",
        name="Docs",
        scope=ConnectionScope.SHARED,
        config={"url": "ssh://git@git.example/repo"},
        secrets={"ssh_private_key": "deploy"},
    )
    await db.commit()

    async def check(ctx):
        ctx.cursor["ssh_host_key"] = "checked"
        if change != "host_before_probe":
            await ctx.persist_cursor()
        async with engine.SessionLocal() as editor:
            if change == "pin":
                row = await load(editor, connection.id)
                row.cursor = expected_cursor
            else:
                host = "other.example" if change == "host_before_probe" else "git.example"
                await service.update_connection(
                    editor,
                    world.admin.principal,
                    connection.id,
                    {"config": {"url": f"git@{host}:other"}},
                )
            await editor.commit()
        if change == "host_before_probe":
            await ctx.persist_cursor()
        ctx.cursor["commit"] = "stale"
        return CheckResult.success("Ready")

    monkeypatch.setattr(connector, "check", check)
    connection_id = connection.id
    with pytest.raises(HTTPException, match="check it again") as error:
        await service.activate(db, world.admin.principal, connection_id)
    assert error.value.status_code == 409
    await db.rollback()
    row = await load(db, connection_id)
    assert row.state is ConnectionState.DRAFT
    assert row.cursor == expected_cursor


async def test_https_connection_can_enroll_after_switching_to_ssh(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    connector = registry.get_connector("git")
    monkeypatch.setattr(connector, "check", AsyncMock(return_value=CheckResult.success("Ready")))
    connection_id = await connect(
        db,
        world,
        connector="git",
        config={"url": "https://git.example/repo"},
        secrets={"ssh_private_key": "deploy"},
    )
    connection = await load(db, connection_id)
    connection.cursor = {"commit": "old"}
    await db.commit()
    await service.update_connection(
        db, world.admin.principal, connection_id, {"config": {"url": "git@git.example:repo"}}
    )
    assert connection.cursor == {}
    await db.commit()

    async def refused(ctx):
        async with engine.SessionLocal() as worker:
            row = await load(worker, connection_id)
            row.cursor = {"commit": "new"}
            await worker.commit()
        ctx.cursor.update(ssh_host_key="learned", commit="stale")
        await ctx.persist_cursor()
        async with engine.SessionLocal() as reader:
            assert (await load(reader, connection_id)).cursor == {
                "ssh_host_key": "learned",
                "commit": "new",
            }
        raise AuthenticationError("Deploy key refused")

    monkeypatch.setattr(connector, "check", refused)
    outcome = await service.check(connection)
    assert not outcome.ok
    assert "Deploy key refused" in outcome.message
    assert (await load(db, connection_id)).cursor == {"ssh_host_key": "learned", "commit": "new"}


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("reader@other.example:repo", {}),
        ("ssh://git@git.example:2222/repo", {}),
        ("ssh://reader@GIT.EXAMPLE:22/other", {"ssh_host_key": None}),
    ],
)
async def test_legacy_git_cursor_follows_the_ssh_endpoint(
    db: AsyncSession, world: World, monkeypatch, url: str, expected: dict
) -> None:
    connector = registry.get_connector("git")
    monkeypatch.setattr(connector, "check", AsyncMock(return_value=CheckResult.success("Ready")))
    connection_id = await connect(
        db,
        world,
        connector="git",
        config={"url": "git.example:repo"},
        secrets={"ssh_private_key": "deploy"},
    )
    connection = await load(db, connection_id)
    connection.cursor = {"commit": "old"}
    await db.commit()
    await service.update_connection(
        db, world.admin.principal, connection_id, {"config": {"url": url}}
    )
    assert connection.cursor == expected


async def test_git_full_sync_and_settings_changes_preserve_host_trust(
    db: AsyncSession, world: World, tmp_path, monkeypatch
) -> None:
    connector = registry.get_connector("git")
    config = {"url": "ssh://git@127.0.0.1/repo"}
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", "127.0.0.1")
    monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(tmp_path / "empty"))
    with monkeypatch.context() as setup:
        setup.setattr(connector, "check", AsyncMock(return_value=CheckResult.success("Ready")))
        connection_id = await connect(
            db, world, connector="git", config=config, secrets={"ssh_private_key": "deploy"}
        )
    connection = await load(db, connection_id)
    connection.cursor = {"commit": "old", "ssh_host_key": "saved"}
    await db.commit()
    await service.request_sync(db, world.admin.principal, connection_id, full=True)
    assert connection.cursor == {"ssh_host_key": "saved"}
    await service.update_connection(
        db, world.admin.principal, connection_id, {"config": {**config, "branch": "docs"}}
    )
    assert connection.cursor == {"ssh_host_key": "saved"}

    # An established legacy connection still requires its cache copy after changing settings.
    connection.cursor = {"commit": "old"}
    await db.commit()
    await service.update_connection(
        db, world.admin.principal, connection_id, {"config": {**config, "branch": "main"}}
    )
    await db.commit()
    assert connection.cursor == {"ssh_host_key": None}
    for step in (service.check, service.discover, service.estimate):
        outcome = await step(connection)
        assert not outcome.ok
        assert "pin was lost" in outcome.message
    run = await sync(connection_id)
    assert run.full
    assert run.status is RunStatus.FAILED
    assert "pin was lost" in run.message
