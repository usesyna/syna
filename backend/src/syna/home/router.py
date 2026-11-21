"""Personal Home projections. Each source is filtered before ordering or deriving a title."""

import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import CTE, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.auth.principal import Principal, PrincipalDep
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import PropertyType, Schema
from syna.db import SessionDep
from syna.memory.models import MemoryItem, ReviewStatus
from syna.memory.router import _review_inbox
from syna.notifications import service as notifications
from syna.notifications.models import Notification
from syna.pages.models import Page
from syna.workspaces.models import Project, Role

router = APIRouter(tags=["home"])


class HomePageItem(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_slug: str
    project_name: str
    title: str
    updated_at: datetime


class HomeAssignedRow(HomePageItem):
    database_title: str
    due: str | None
    version: int
    status_property: str | None
    previous_status: str | None
    complete_status: str | None


class HomeReview(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    pending: bool
    raised_at: datetime


class HomeFeed(BaseModel):
    recent: list[HomePageItem]
    assigned: list[HomeAssignedRow]
    reviews: list[HomeReview]
    mentions: list[notifications.NotificationItem]


async def assigned_rows(
    session: AsyncSession, principal: Principal, scope: CTE
) -> list[HomeAssignedRow]:
    parent = aliased(Page)
    # Match the caller only in live person properties, never in a relation, text or deleted field.
    prop = func.jsonb_array_elements(Database.properties).table_valued("value")
    definition = prop.c.value.cast(JSONB)
    assigned = (
        select(1)
        .select_from(prop)
        .where(
            definition["type"].astext == "person",
            definition["deleted_at"].astext.is_(None),
            DatabaseRow.values[definition["id"].astext].contains([str(principal.user_id)]),
        )
        .correlate(Database, DatabaseRow)
        .exists()
    )
    stmt = (
        select(Page, Project, parent.title, Database.properties, DatabaseRow, scope.c.role)
        .join_from(
            Page,
            scope,
            permissions.content_visible(principal, scope, Page.project_id, Page.level_rank),
        )
        .join(Project, Project.id == Page.project_id)
        .join(parent, parent.id == Page.parent_id)
        .join(Database, Database.id == parent.id)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .where(
            permissions.content_visible(principal, scope, parent.project_id, parent.level_rank),
            parent.trashed_at.is_(None),
            Page.trashed_at.is_(None),
            assigned,
        )
        .order_by(Page.updated_at.desc(), Page.id)
    )
    items = []
    for page, project, database_title, properties, row, role in await session.execute(stmt):
        active = Schema(properties).active
        date = next((p for p in active if p.type == PropertyType.DATE), None)
        due = (row.values.get(date.id) or {}).get("start") if date else None
        status = next((p for p in active if p.type == PropertyType.STATUS), None)
        complete = (
            [o["id"] for o in status.options if o.get("group") == "complete"] if status else []
        )
        previous = row.values.get(status.id) if status else None
        if previous in complete:
            continue
        items.append(
            HomeAssignedRow(
                id=page.id,
                workspace_id=page.workspace_id,
                project_slug=project.slug,
                project_name=project.name,
                title=page.title,
                updated_at=page.updated_at,
                database_title=database_title,
                due=due,
                version=row.version,
                status_property=status.id if status else None,
                previous_status=previous,
                complete_status=complete[0] if complete and role.at_least(Role.EDITOR) else None,
            )
        )
    return items


@router.get("/me/home")
async def get_home(
    principal: PrincipalDep, session: SessionDep, workspace_id: uuid.UUID | None = None
) -> HomeFeed:
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    pages = (
        select(
            Page.id,
            Page.workspace_id,
            Page.title,
            Page.updated_at,
            Project.slug.label("project_slug"),
            Project.name.label("project_name"),
        )
        .join_from(
            Page,
            scope,
            permissions.content_visible(principal, scope, Page.project_id, Page.level_rank),
        )
        .join(Project, Project.id == Page.project_id)
        .where(Page.trashed_at.is_(None))
        .order_by(Page.updated_at.desc(), Page.id)
        .limit(6)
    )
    reviews, raised_at = _review_inbox(principal, workspace_id, None)
    reviews = reviews.with_only_columns(
        MemoryItem.id,
        MemoryItem.workspace_id,
        func.coalesce(func.nullif(MemoryItem.title, ""), func.left(MemoryItem.body, 160)).label(
            "title"
        ),
        (MemoryItem.review_status.is_not_distinct_from(ReviewStatus.PENDING)).label("pending"),
        raised_at.label("raised_at"),
    ).order_by(raised_at.desc(), MemoryItem.id)
    mentions = []
    for visible in notifications.visible(principal, workspace_id):
        mentions.extend(
            await session.scalars(
                select(Notification).where(
                    visible,
                    Notification.kind.in_(("mention", "comment_mention")),
                    Notification.read_at.is_(None),
                )
            )
        )
    rendered = await notifications.render(session, principal, mentions)
    return HomeFeed(
        recent=[HomePageItem(**row) for row in (await session.execute(pages)).mappings()],
        assigned=await assigned_rows(session, principal, scope),
        reviews=[HomeReview(**row) for row in (await session.execute(reviews)).mappings()],
        mentions=[notifications.item(n, rendered[n.id]) for n in mentions if n.id in rendered],
    )
