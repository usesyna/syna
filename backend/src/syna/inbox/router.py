"""The person's outstanding work, projected from sources under their current access."""

import uuid
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import and_, func, literal, or_, select, true, union_all

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import Principal, PrincipalDep
from syna.capture.models import Capture
from syna.capture.router import CaptureOut
from syna.databases.assigned import HomeAssignedRow, assigned_query, assigned_rows
from syna.db import SessionDep
from syna.errors import ApiError
from syna.memory import access
from syna.memory.models import MemoryItem, ReviewStatus
from syna.notifications import service as notifications
from syna.notifications.models import Notification
from syna.pages.models import Page
from syna.workspaces.models import ConfidentialityLevel, Project, Workspace, WorkspaceKind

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
    captures: list[CaptureOut] = []
    has_more: bool = False


class InboxCount(BaseModel):
    workspace_id: uuid.UUID
    count: int
    tasks: int
    captures: int
    people: int
    review: int
    visible_tasks: int


def _facts(principal, scope):
    return (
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
            access.evidence_readable(principal, scope),
        )
    )


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ApiError(422, "inbox.time_zone", "Unknown time zone") from exc


def _entries(principal: Principal, workspace_id: uuid.UUID | None, zone: ZoneInfo, scope):
    notices = select(
        Notification.id,
        Notification.workspace_id,
        Notification.created_at.label("at"),
        literal("notice").label("kind"),
    ).where(
        or_(*notifications.visible(principal, workspace_id, targets=True)),
        Notification.read_at.is_(None),
        or_(
            Notification.kind.in_(("mention", "comment_mention", "thread_reply", "comment_reply")),
            and_(Notification.kind == "comment_thread_opened", Notification.source_type == "page"),
        ),
    )
    facts = _facts(principal, scope).with_only_columns(
        MemoryItem.id, MemoryItem.workspace_id, MemoryItem.created_at, literal("fact")
    )
    tasks = (
        assigned_query(principal, scope, due_by=datetime.now(zone).date(), zone=zone.key)
        .order_by(None)
        .with_only_columns(Page.id, Page.workspace_id, Page.updated_at, literal("task"))
    )
    branches = [notices, facts, tasks]
    if principal.token_id is None:
        spaces = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
        branches.append(
            select(Capture.id, Workspace.id, Capture.created_at, literal("capture"))
            .join_from(Workspace, spaces, spaces.c.workspace_id == Workspace.id)
            .join(Capture, Capture.owner_id == principal.user_id)
            .where(Workspace.kind == WorkspaceKind.PERSONAL)
        )
    return union_all(*branches).subquery()


@router.get("/me/inbox/counts")
async def inbox_counts(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    time_zone: str = "UTC",
    hidden: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> list[InboxCount]:
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    entry = _entries(principal, workspace_id, _zone(time_zone), scope).c
    shown = entry.id.not_in(hidden) if hidden else true()
    stmt = select(
        entry.workspace_id,
        func.count().filter(shown).label("count"),
        func.count().filter(entry.kind == "task").label("tasks"),
        func.count().filter(shown, entry.kind == "capture").label("captures"),
        func.count().filter(shown, entry.kind == "notice").label("people"),
        func.count().filter(shown, entry.kind == "fact").label("review"),
        func.count().filter(shown, entry.kind == "task").label("visible_tasks"),
    ).group_by(entry.workspace_id)
    return [InboxCount(**row) for row in (await session.execute(stmt)).mappings()]


@router.get("/me/inbox")
async def get_inbox(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    time_zone: str = "UTC",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    kind: Literal["people", "review", "task", "file"] | None = None,
    hidden: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> InboxFeed:
    zone = _zone(time_zone)
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    entries = _entries(principal, workspace_id, zone, scope)
    stmt = select(entries)
    if hidden:
        stmt = stmt.where(entries.c.id.not_in(hidden))
    if kind:
        stmt = stmt.where(
            entries.c.kind
            == {"people": "notice", "review": "fact", "task": "task", "file": "capture"}[kind]
        )
    rows = (
        await session.execute(
            stmt.order_by(entries.c.at.desc(), entries.c.id, entries.c.kind)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    ids: dict[str, list[uuid.UUID]] = {}
    for row in rows[:limit]:
        ids.setdefault(row.kind, []).append(row.id)
    notices = []
    if "notice" in ids:
        selected = (
            await session.execute(
                select(Notification, User.name)
                .outerjoin(User, User.id == Notification.actor_id)
                .where(
                    Notification.id.in_(ids["notice"]), Notification.user_id == principal.user_id
                )
            )
        ).all()
        rendered = await notifications.render(session, principal, [n for n, _ in selected])
        notices = [
            InboxNotice(**notifications.item(n, shown).model_dump(), actor=name)
            for n, name in selected
            if (shown := rendered.get(n.id)) and not shown.withheld
        ]
    facts = _facts(principal, scope).where(MemoryItem.id.in_(ids.get("fact", [])))
    captures = select(Capture).where(
        Capture.owner_id == principal.user_id, Capture.id.in_(ids.get("capture", []))
    )
    return InboxFeed(
        notices=notices,
        facts=[InboxFact(**row) for row in (await session.execute(facts)).mappings()]
        if "fact" in ids
        else [],
        tasks=await assigned_rows(
            session,
            principal,
            scope,
            ids=ids["task"],
            due_by=datetime.now(zone).date(),
            zone=zone.key,
        )
        if "task" in ids
        else [],
        captures=[CaptureOut.of(c) for c in await session.scalars(captures)]
        if "capture" in ids
        else [],
        has_more=len(rows) > limit,
    )
