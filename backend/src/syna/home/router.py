"""Personal Home projections. Each source is filtered before ordering or deriving a title."""

import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from syna import permissions
from syna.auth.principal import PrincipalDep
from syna.databases.assigned import HomeAssignedRow, HomePageItem, assigned_rows
from syna.db import SessionDep
from syna.memory.models import MemoryItem, ReviewStatus
from syna.memory.router import _review_inbox
from syna.notifications import service as notifications
from syna.notifications.models import Notification
from syna.pages.models import Page
from syna.workspaces.models import Project

router = APIRouter(tags=["home"])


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
    reviews, raised_at = _review_inbox(principal, workspace_id, None, require_evidence=True)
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
    for visible in notifications.visible(principal, workspace_id, targets=True):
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
        mentions=[
            notifications.item(n, rendered[n.id])
            for n in mentions
            if n.id in rendered and not rendered[n.id].withheld
        ],
    )
