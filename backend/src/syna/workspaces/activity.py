"""Recent project activity, from the rows the caller can read today."""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Literal

from pydantic import AwareDatetime, BaseModel
from sqlalchemy import CTE, Select, func, literal, select, true, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, realtime
from syna.auth.principal import Principal
from syna.feed_pagination import FeedCursor
from syna.memory import access as memory_access
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages.models import Page

ActivityKind = Literal["pages", "facts"]
WINDOW = timedelta(days=7)


class ProjectActivity(BaseModel):
    pages_updated: int
    facts_verified: int
    refresh_after_ms: int | None


class ActivityItem(BaseModel):
    id: uuid.UUID
    title: str | None
    excerpt: str | None
    activity_at: datetime


class ActivityItems(BaseModel):
    items: list[ActivityItem]
    next_cursor: str | None


class ActivityCursor(FeedCursor):
    at: AwareDatetime
    id: uuid.UUID


def _readable(principal: Principal, scope: CTE, kind: ActivityKind) -> Select:
    if kind == "pages":
        return (
            select(
                Page.id,
                Page.title,
                literal(None).label("excerpt"),
                Page.updated_at.label("activity_at"),
            )
            .join_from(
                Page,
                scope,
                permissions.content_visible(
                    principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
                ),
            )
            .where(Page.trashed_at.is_(None))
        )
    return (
        select(
            MemoryItem.id,
            MemoryItem.title,
            func.left(MemoryItem.body, 240).label("excerpt"),
            MemoryItem.verified_at.label("activity_at"),
        )
        .join_from(MemoryItem, scope, memory_access.readable(principal, scope))
        .where(
            MemoryItem.kind == MemoryKind.FACT,
            memory_access.evidence_readable(principal, scope),
        )
    )


def _items(
    principal: Principal, scope: CTE, project_id: uuid.UUID, kind: ActivityKind, now: datetime
) -> Select:
    stmt = _readable(principal, scope, kind)
    at = stmt.selected_columns.activity_at
    stmt = stmt.where(at > now - WINDOW, at <= now)
    # Bind the first index column directly so the index also supplies the order.
    if kind == "pages":
        return stmt.where(Page.project_id == project_id)
    return stmt.where(MemoryItem.project_id == project_id, MemoryItem.verified)


def _count_and_oldest(items: Select):
    return items.with_only_columns(
        func.count().label("count"), func.min(items.selected_columns.activity_at).label("oldest")
    ).subquery()


async def summary(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> ProjectActivity:
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    now = datetime.now(UTC)
    pages = _count_and_oldest(_items(principal, scope, project_id, "pages", now))
    facts = _count_and_oldest(_items(principal, scope, project_id, "facts", now))
    row = (
        await session.execute(
            select(
                pages.c.count,
                facts.c.count,
                func.least(pages.c.oldest, facts.c.oldest),
            ).select_from(pages.join(facts, literal(True)))
        )
    ).one()
    pages_updated, facts_verified, oldest = row
    return ProjectActivity(
        pages_updated=pages_updated,
        facts_verified=facts_verified,
        refresh_after_ms=(
            max(0, ceil((oldest + WINDOW - datetime.now(UTC)).total_seconds() * 1000))
            if oldest is not None
            else None
        ),
    )


async def details(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    kind: ActivityKind,
    *,
    limit: int,
    cursor: str | None,
) -> ActivityItems:
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    items = _items(principal, scope, project_id, kind, datetime.now(UTC))
    at, item_id = items.selected_columns.activity_at, items.selected_columns.id
    if cursor is not None:
        after = ActivityCursor.decode(cursor)
        items = items.where(tuple_(at, item_id) < tuple_(after.at, after.id))
    rows = (
        (await session.execute(items.order_by(at.desc(), item_id.desc()).limit(limit + 1)))
        .mappings()
        .all()
    )
    page = [ActivityItem(**row) for row in rows[:limit]]
    return ActivityItems(
        items=page,
        next_cursor=(
            ActivityCursor(at=page[-1].activity_at, id=page[-1].id).encode()
            if len(rows) > limit
            else None
        ),
    )


def _content_readers(kind: ActivityKind):
    async def resolve(
        session: AsyncSession, recipients: realtime.Recipients, users: Collection[uuid.UUID]
    ) -> Collection[uuid.UUID]:
        if recipients.workspace_id is None or recipients.id is None or not recipients.ids:
            return ()
        members = permissions.workspace_members_with_access(recipients.workspace_id)
        members = members.where(members.selected_columns.user_id.in_(users)).subquery()
        (project_id,) = recipients.ids
        # Reuse the endpoint's reader scope in one query for all connected members.
        # The hub checks two-step verification for each recipient's session.
        user_id = select(members.c.user_id).correlate(members).scalar_subquery()
        principal = Principal(user_id=user_id, two_step_verified=True)
        scope = permissions.access_scope_cte(principal, workspace_id=recipients.workspace_id)
        items = _readable(principal, scope, kind)
        readable = (
            items.with_only_columns(items.selected_columns.id)
            .where(items.selected_columns.id == recipients.id, scope.c.project_id == project_id)
            .add_cte(scope, nest_here=True)
            .lateral()
        )
        return (await session.scalars(select(members.c.user_id).join(readable, true()))).all()

    return resolve


async def _on_content_change(session: AsyncSession, event: events.Event) -> None:
    if event.target_id is None or event.workspace_id is None:
        return
    target_id = uuid.UUID(event.target_id)
    project_id = event.metadata.get("project_id")
    if event.target_type == "page":
        signal = "page.changed"
        if project_id is None:
            project_id = await session.scalar(
                select(Page.project_id).where(
                    Page.id == target_id, Page.workspace_id == event.workspace_id
                )
            )
    else:
        if event.metadata.get("kind") != MemoryKind.FACT:
            return
        signal = "fact.changed"
    if project_id is not None:
        project_id = uuid.UUID(str(project_id))
        await realtime.publish_ephemeral(
            session,
            signal,
            {"project_id": project_id},
            realtime.to_recipients(
                signal, target_id, workspace_id=event.workspace_id, ids=[project_id]
            ),
        )


realtime.register_recipients("page.changed", _content_readers("pages"))
realtime.register_recipients("fact.changed", _content_readers("facts"))
events.subscribe(
    _on_content_change,
    actions=[
        "page.create",
        "page.rename",
        "page.change_content",
        "page.change_cover",
        "page.change_display",
        "page.restore",
        "memory_item.verify",
        "memory_item.unverify",
        "memory_item.update",
        "memory_item.restore",
    ],
)
