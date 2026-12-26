"""Background work of the databases: due reminders, and the cells a model fills in."""

import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.auth.models import User, UserKind
from syna.auth.principal import principal_of_user
from syna.databases import ai_fill, pull_requests, synced
from syna.databases.assigned import assigned_query, assignment_date, parse_assignment_date
from syna.databases.models import ReminderSweep
from syna.db import SessionLocal
from syna.notifications import registry
from syna.notifications.models import Notification, NotificationSettings
from syna.pages.models import Page
from syna.permissions import Principal, access_scope_cte

DUE_REMINDER = "assigned_row_due"


def current_due_reminder(principal: Principal):
    """Match the same row and deadline that produced the reminder, under current access."""
    return (
        assigned_query(principal, access_scope_cte(principal))
        .where(
            Page.id == Notification.source_id,
            func.uuid_generate_v5(Page.id, assignment_date()["start"].astext)
            == Notification.target_id,
        )
        .with_only_columns(Page.id)
        .order_by(None)
        .correlate(Notification)
        .exists()
    )


async def remind_due_rows(session: AsyncSession, now: datetime) -> int:
    watermark = await session.scalar(
        select(ReminderSweep.swept_through).where(ReminderSweep.name == DUE_REMINDER)
    )
    people = await session.execute(
        select(User.id, NotificationSettings.time_zone)
        .outerjoin(NotificationSettings, NotificationSettings.user_id == User.id)
        .where(User.is_active, User.kind == UserKind.PERSON)
        .order_by(User.id)
    )
    notifications = []
    for user_id, zone in people:
        zone = zone or "UTC"
        tz = ZoneInfo(zone)
        today = now.astimezone(tz).date()
        last_day = min(watermark.astimezone(tz).date(), today) if watermark is not None else today
        principal = await principal_of_user(session, user_id, include_active_sessions=True)
        stmt = assigned_query(
            principal,
            access_scope_cte(principal),
            zone=zone,
            due_from=last_day - timedelta(days=1),
            due_by=today,
        ).with_only_columns(Page.id, Page.workspace_id, assignment_date()["start"].astext)
        # Reuse the registry's unique (person, kind, target) across retries and workers.
        due = {
            uuid.uuid5(row_id, start): (row_id, workspace_id)
            for row_id, workspace_id, start in await session.execute(stmt)
            if parse_assignment_date(start) is not None
        }
        if not due:
            continue
        sent = set(
            await session.scalars(
                select(Notification.target_id).where(
                    Notification.user_id == user_id,
                    Notification.kind == DUE_REMINDER,
                    Notification.target_id.in_(due),
                )
            )
        )
        for target_id, (row_id, workspace_id) in due.items():
            if target_id in sent:
                continue
            notice = registry.Notice(
                kind=DUE_REMINDER,
                workspace_id=workspace_id,
                user_ids=[user_id],
                source=registry.Ref("page", row_id),
                target=registry.Ref("assignment_due", target_id),
            )
            notifications.extend(await registry.create(session, notice))
    await registry.publish(session, notifications)
    sweep = insert(ReminderSweep).values(name=DUE_REMINDER, swept_through=now)
    await session.execute(
        sweep.on_conflict_do_update(
            index_elements=[ReminderSweep.name],
            set_={
                "swept_through": func.greatest(
                    ReminderSweep.swept_through, sweep.excluded.swept_through
                )
            },
        )
    )
    return len(notifications)


@jobs.sweeper("databases.remind_due_rows", cron="0 * * * *")
async def sweep_due_rows(session: AsyncSession) -> int:
    return await remind_due_rows(session, datetime.now(UTC))


@jobs.task(ai_fill.FILL, retries=2)
async def fill_property(
    row_id: str, property_id: str, user_id: str, only_empty: bool, auto: bool
) -> None:
    async with SessionLocal() as session:
        await ai_fill.run(
            session,
            uuid.UUID(row_id),
            property_id,
            uuid.UUID(user_id),
            only_empty=only_empty,
            auto=auto,
        )
        await session.commit()


@jobs.task(synced.SYNC, retries=2)
async def sync_source(database_id: str) -> None:
    async with SessionLocal() as session:
        if await synced.sync(session, uuid.UUID(database_id)):
            await synced.enqueue(session, [uuid.UUID(database_id)])
            await session.commit()


@jobs.task(pull_requests.LINK, retries=3)
async def link_pull_requests(database_id: str) -> None:
    async with SessionLocal() as session:
        await pull_requests.link(session, uuid.UUID(database_id))


@jobs.task(pull_requests.LINK_ONE, retries=3)
async def link_pull_request(item_id: str) -> None:
    async with SessionLocal() as session:
        await pull_requests.link_item(session, uuid.UUID(item_id))


@jobs.periodic("databases.sync_sources", cron="*/10 * * * *")
async def sync_sources() -> None:
    """What no import tells of: an item moved, raised or put in the trash here."""
    async with SessionLocal() as session:
        await synced.enqueue(session, await synced.followers(session, None))
        await session.commit()
