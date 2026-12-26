"""Background work of the connections: scheduling, syncs, webhook deliveries, removal.

Syncs are driven by ``connections.next_sync_at``: the scheduler enqueues every
due connection each minute, so a lost job only delays a run. Deliveries and
removals keep a state on their rows and a sweeper enqueues the stale ones again.
Items waiting for a destination are filed after a change of the rules, and
forgotten when the source has not sent them for ``UNROUTED_RETENTION``.
"""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.connections import engine
from syna.connections.models import (
    ConnectionRun,
    DeliveryStatus,
    RunTrigger,
    UnroutedItem,
    WebhookDelivery,
)
from syna.databases import pull_requests, synced
from syna.db import SessionLocal

#: Deliveries are kept this long: it is also how long a replayed delivery is recognised.
DELIVERY_RETENTION = timedelta(days=14)
RUN_RETENTION = timedelta(days=90)
#: An item waiting for a destination is kept this long after the source last sent it.
UNROUTED_RETENTION = timedelta(days=30)
_STALE = timedelta(minutes=5)


async def _fill_databases(connection_id: uuid.UUID) -> None:
    """The databases that follow this connection take what it just imported, and the rows a
    pull request names are linked to it."""
    async with SessionLocal() as session:
        await synced.enqueue(session, await synced.followers(session, connection_id))
        await pull_requests.imported(session, connection_id)
        await session.commit()


# A run retries on its own schedule (backoff in the engine), not through the queue.
@jobs.task("connections.sync", retries=0)
async def sync(connection_id: str, trigger: str = RunTrigger.SCHEDULE) -> None:
    await engine.run_sync(uuid.UUID(connection_id), trigger=RunTrigger(trigger))
    await _fill_databases(uuid.UUID(connection_id))


@jobs.task("connections.apply_delivery")
async def apply_delivery(delivery_id: str) -> None:
    await engine.apply_delivery(uuid.UUID(delivery_id))
    async with SessionLocal() as session:
        connection_id = await session.scalar(
            select(WebhookDelivery.connection_id).where(
                WebhookDelivery.id == uuid.UUID(delivery_id)
            )
        )
    if connection_id is not None:
        await _fill_databases(connection_id)


@jobs.task("connections.file_waiting")
async def file_waiting(
    connection_id: str, after_created_at: str | None = None, after_id: str | None = None
) -> None:
    """File what waits and the rules may now place, in batches, each going on where the
    one before stopped. A change of the rules meanwhile starts a pass of its own."""
    after = None
    if after_created_at is not None and after_id is not None:
        after = (datetime.fromisoformat(after_created_at), uuid.UUID(after_id))
    _, cursor = await engine.file_waiting(uuid.UUID(connection_id), after=after)
    if cursor is not None:
        async with SessionLocal() as session:
            await jobs.enqueue(
                session,
                file_waiting,
                connection_id=connection_id,
                after_created_at=cursor[0].isoformat(),
                after_id=str(cursor[1]),
                idempotency_key=f"connection-file:{connection_id}:{cursor[1]}",
            )
            await session.commit()


@jobs.task("connections.check_owners")
async def check_owners(
    workspace_id: str, user_id: str | None = None, project_id: str | None = None
) -> None:
    await engine.pause_unfit_owners(
        uuid.UUID(workspace_id),
        owner_id=uuid.UUID(user_id) if user_id else None,
        project_id=uuid.UUID(project_id) if project_id else None,
    )


@jobs.task("connections.remove")
async def remove(connection_id: str) -> None:
    await engine.remove_connection(uuid.UUID(connection_id))


@jobs.periodic("connections.schedule", cron="* * * * *")
async def schedule() -> None:
    async with SessionLocal() as session:
        for connection_id in await engine.due_connections(session):
            await jobs.enqueue(
                session,
                sync,
                connection_id=connection_id,
                idempotency_key=f"connection-sync:{connection_id}",
            )
        await session.commit()


@jobs.sweeper("connections.sweep")
async def sweep(session: AsyncSession) -> int:
    deliveries = await engine.pending_deliveries(session, _STALE)
    for delivery_id in deliveries:
        await jobs.enqueue(
            session,
            apply_delivery,
            delivery_id=delivery_id,
            idempotency_key=f"connection-delivery:{delivery_id}",
        )
    removals = await engine.removals_due(session, _STALE)
    for connection_id in removals:
        await jobs.enqueue(
            session,
            remove,
            connection_id=connection_id,
            idempotency_key=f"connection-remove:{connection_id}",
        )
    return len(deliveries) + len(removals)


@jobs.periodic("connections.prune", cron="23 4 * * *")
async def prune() -> None:
    async with SessionLocal() as session:
        await session.execute(
            delete(WebhookDelivery).where(
                WebhookDelivery.status != DeliveryStatus.PENDING,
                WebhookDelivery.created_at < func.now() - DELIVERY_RETENTION,
            )
        )
        await session.execute(
            delete(ConnectionRun).where(ConnectionRun.created_at < func.now() - RUN_RETENTION)
        )
        await session.execute(
            delete(UnroutedItem).where(UnroutedItem.last_seen_at < func.now() - UNROUTED_RETENTION)
        )
        await session.commit()
