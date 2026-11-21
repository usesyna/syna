"""The person's outstanding work, projected from sources under their current access."""

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import Principal, PrincipalDep
from syna.databases.assigned import HomeAssignedRow, assigned_rows
from syna.db import SessionDep
from syna.errors import ApiError
from syna.memory import access
from syna.memory.models import FactEvidence, MemoryItem, ReviewStatus
from syna.notifications import service as notifications
from syna.notifications.models import Notification
from syna.workspaces.models import ConfidentialityLevel, Project

router = APIRouter(tags=["inbox"])


class InboxFact(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project: str
    level: str
    title: str
    created_at: datetime


class InboxNotice(notifications.NotificationItem):
    actor: str | None


class InboxFeed(BaseModel):
    notices: list[InboxNotice]
    facts: list[InboxFact]
    tasks: list[HomeAssignedRow]


async def _notices(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None
) -> list[InboxNotice]:
    rows = []
    for visible in notifications.visible(principal, workspace_id):
        stmt = (
            select(Notification, User.name)
            .outerjoin(User, User.id == Notification.actor_id)
            .where(
                visible,
                Notification.read_at.is_(None),
                or_(
                    Notification.kind.in_(
                        ("mention", "comment_mention", "thread_reply", "comment_reply")
                    ),
                    and_(
                        Notification.kind == "comment_thread_opened",
                        Notification.source_type == "page",
                    ),
                ),
            )
        )
        rows.extend((await session.execute(stmt)).all())
    rendered = await notifications.render(session, principal, [row for row, _ in rows])
    return [
        InboxNotice(**notifications.item(row, shown).model_dump(), actor=name)
        for row, name in rows
        if (shown := rendered.get(row.id)) is not None and not shown.withheld
    ]


def _due_day(value: str, zone: ZoneInfo) -> date:
    if "T" in value:
        return datetime.fromisoformat(value).astimezone(zone).date()
    return date.fromisoformat(value)


@router.get("/me/inbox")
async def get_inbox(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    time_zone: str = "UTC",
) -> InboxFeed:
    try:
        zone = ZoneInfo(time_zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ApiError(422, "inbox.time_zone", "Unknown time zone") from exc
    today = datetime.now(zone).date()
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    source = aliased(MemoryItem)
    readable_sources = (
        select(source.id)
        .join_from(source, scope, access.readable(principal, scope, source))
        .correlate(None)
    )
    hidden_evidence = (
        select(1)
        .where(
            FactEvidence.fact_id == MemoryItem.id, FactEvidence.source_id.not_in(readable_sources)
        )
        .exists()
    )
    stmt = (
        select(
            MemoryItem.id,
            MemoryItem.workspace_id,
            Project.name.label("project"),
            ConfidentialityLevel.name.label("level"),
            func.coalesce(func.nullif(MemoryItem.title, ""), func.left(MemoryItem.body, 160)).label(
                "title"
            ),
            MemoryItem.created_at,
        )
        .join_from(MemoryItem, scope, access.manageable(principal, scope))
        .join(Project, Project.id == MemoryItem.project_id)
        .join(
            ConfidentialityLevel,
            and_(
                ConfidentialityLevel.workspace_id == MemoryItem.workspace_id,
                ConfidentialityLevel.rank == MemoryItem.level_rank,
            ),
        )
        .where(
            MemoryItem.review_status == ReviewStatus.PENDING,
            MemoryItem.trashed_at.is_(None),
            ~hidden_evidence,
        )
    )
    return InboxFeed(
        notices=await _notices(session, principal, workspace_id),
        facts=[InboxFact(**row) for row in (await session.execute(stmt)).mappings()],
        tasks=[
            row
            for row in await assigned_rows(session, principal, scope)
            if row.due and _due_day(row.due, zone) <= today
        ],
    )
