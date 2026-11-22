"""Recent project activity, from the rows the caller can read today."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import CTE, Select, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.principal import Principal
from syna.memory import access as memory_access
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages.models import Page

ActivityKind = Literal["pages", "facts"]
WINDOW = timedelta(days=7)


class ProjectActivity(BaseModel):
    pages_updated: int
    facts_verified: int


class ActivityItem(BaseModel):
    id: uuid.UUID
    title: str | None
    excerpt: str | None
    activity_at: datetime


class ActivityItems(BaseModel):
    items: list[ActivityItem]
    next_offset: int | None


def _items(principal: Principal, scope: CTE, kind: ActivityKind, now: datetime) -> Select:
    since = now - WINDOW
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
            .where(Page.trashed_at.is_(None), Page.updated_at.between(since, now))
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
            MemoryItem.verified,
            MemoryItem.verified_at.between(since, now),
            memory_access.evidence_readable(principal, scope),
        )
    )


async def summary(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> ProjectActivity:
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    now = datetime.now(UTC)
    pages = _items(principal, scope, "pages", now).with_only_columns(func.count())
    facts = _items(principal, scope, "facts", now).with_only_columns(func.count())
    row = (
        (
            await session.execute(
                select(
                    pages.scalar_subquery().label("pages_updated"),
                    facts.scalar_subquery().label("facts_verified"),
                )
            )
        )
        .mappings()
        .one()
    )
    return ProjectActivity(**row)


async def details(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    kind: ActivityKind,
    *,
    limit: int,
    offset: int,
) -> ActivityItems:
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    items = _items(principal, scope, kind, datetime.now(UTC))
    rows = (
        (
            await session.execute(
                items.order_by(items.selected_columns.activity_at.desc(), items.selected_columns.id)
                .offset(offset)
                .limit(limit + 1)
            )
        )
        .mappings()
        .all()
    )
    return ActivityItems(
        items=[ActivityItem(**row) for row in rows[:limit]],
        next_offset=offset + limit if len(rows) > limit else None,
    )
