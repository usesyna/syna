"""The person's outstanding work, projected from sources under their current access."""

import hashlib
import uuid
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import (
    DateTime,
    Integer,
    Text,
    Uuid,
    and_,
    cast,
    false,
    func,
    literal,
    null,
    or_,
    select,
    text,
    true,
    tuple_,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import Principal, PrincipalDep, SessionPrincipalDep
from syna.automations import publications
from syna.automations.publications import InboxPublication
from syna.capture.models import Capture
from syna.capture.router import CaptureOut
from syna.comments.models import Comment
from syna.databases.assigned import HomeAssignedRow, assigned_query, assigned_rows
from syna.databases.models import Database, DatabaseRow
from syna.db import ONLY_READS, SessionDep
from syna.errors import ApiError, responses
from syna.feed_pagination import FeedCursor, feed_page
from syna.memory import access, service
from syna.memory.models import MemoryItem, ReviewStatus
from syna.messaging.models import Conversation, Message
from syna.notifications import service as notifications
from syna.notifications.models import Notification
from syna.pages.models import Page
from syna.workspaces import people
from syna.workspaces.models import ConfidentialityLevel, Project, Workspace, WorkspaceKind

router = APIRouter(tags=["inbox"])


class InboxFact(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project: str
    level: str
    title: str
    created_at: datetime
    updated_at: datetime


class InboxReview(BaseModel):
    decision: service.ReviewDecision
    expected_updated_at: AwareDatetime


class InboxNotice(notifications.NotificationItem):
    actor: str | None


class InboxFeed(BaseModel):
    notices: list[InboxNotice]
    facts: list[InboxFact]
    tasks: list[HomeAssignedRow]
    captures: list[CaptureOut] = []
    publications: list[InboxPublication] = []
    has_more: bool = False
    next_cursor: str | None = None
    revision: str


class InboxCursor(FeedCursor):
    at: datetime
    id: uuid.UUID
    kind: Literal["notice", "fact", "task", "capture", "publication"]


class InboxCount(BaseModel):
    workspace_id: uuid.UUID
    count: int
    tasks: int
    captures: int
    people: int
    review: int
    approvals: int
    visible_tasks: int


def _facts(principal, scope, *, correlate_inputs: bool = True):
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
            MemoryItem.updated_at,
        )
        .join_from(
            MemoryItem,
            scope,
            access.manageable(principal, scope, correlate_inputs=correlate_inputs),
        )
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


# The notifications the inbox lists.
_FOR_PEOPLE = or_(
    Notification.kind.in_(
        (
            "mention",
            "comment_mention",
            "thread_reply",
            "comment_reply",
            "message_reminder",
            "access_requested",
            "content_reported",
            "access_review",
            "access_review_ended",
        )
    ),
    and_(Notification.kind == "comment_thread_opened", Notification.source_type == "page"),
)


async def _entries(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID | None,
    zone: ZoneInfo,
    scope,
):
    among = await notifications.unread_sources(session, principal, workspace_id, _FOR_PEOPLE)
    notices = select(
        Notification.id,
        Notification.workspace_id,
        Notification.created_at.label("at"),
        literal("notice").label("kind"),
        cast(null(), DateTime(timezone=True)).label("changed_at"),
        cast(null(), Integer).label("row_version"),
        cast(null(), Integer).label("schema_version"),
        cast(null(), Text).label("metadata"),
    ).where(
        or_(false(), *notifications.visible(principal, workspace_id, among=among, targets=True)),
        Notification.read_at.is_(None),
        _FOR_PEOPLE,
    )
    pending = _facts(principal, scope).subquery().c
    facts = select(
        pending.id,
        pending.workspace_id,
        pending.created_at,
        literal("fact"),
        pending.updated_at,
        literal(None),
        literal(None),
        cast(func.row(pending.title, pending.project, pending.level), Text),
    )
    parent = aliased(Page)
    tasks = (
        assigned_query(
            principal, scope, due_by=datetime.now(zone).date(), zone=zone.key, parent=parent
        )
        .order_by(None)
        .with_only_columns(
            Page.id,
            Page.workspace_id,
            Page.updated_at,
            literal("task"),
            Page.updated_at,
            DatabaseRow.version,
            Database.schema_version,
            cast(
                func.row(Page.title, Project.slug, Project.name, parent.title, scope.c.role), Text
            ),
        )
    )
    branches = [notices, facts, tasks]
    if principal.token_id is None:
        spaces = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
        branches.append(
            select(
                Capture.id,
                Workspace.id,
                Capture.created_at,
                literal("capture"),
                Capture.updated_at,
                literal(None),
                literal(None),
                literal(None),
            )
            .join_from(Workspace, spaces, spaces.c.workspace_id == Workspace.id)
            .join(Capture, Capture.owner_id == principal.user_id)
            .where(Workspace.kind == WorkspaceKind.PERSONAL)
        )
        drafts = publications.pending_drafts(principal).subquery()
        branches.append(
            select(
                drafts.c.id,
                drafts.c.workspace_id,
                drafts.c.created_at,
                literal("publication"),
                drafts.c.created_at,
                literal(None),
                literal(None),
                literal(None),
            ).join_from(drafts, spaces, spaces.c.workspace_id == drafts.c.workspace_id)
        )
    return union_all(*branches).subquery()


@router.post("/me/inbox/facts/{fact_id}/review", status_code=204, responses=responses(404, 409))
async def review_inbox_fact(
    fact_id: uuid.UUID, payload: InboxReview, principal: PrincipalDep, session: SessionDep
) -> None:
    scope = permissions.access_scope_cte(principal)
    if not await session.scalar(
        select(_facts(principal, scope).where(MemoryItem.id == fact_id).exists())
    ):
        raise ApiError(404, "inbox.fact_not_found", "Pending fact not found")
    await service.review_fact(
        session,
        principal,
        fact_id,
        payload.decision,
        expected_updated_at=payload.expected_updated_at,
    )
    await session.commit()


@router.post("/me/inbox/publications/{publication_id}/approve", responses=responses(403, 404, 409))
async def approve_inbox_publication(
    publication_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> publications.PublicationOutcome:
    """Publish a draft prepared by a rule. A draft that can no longer be published
    (its rule changed, its destination or a source is out of reach) ends as ``failed``."""
    return await publications.approve(session, principal, publication_id)


@router.post(
    "/me/inbox/publications/{publication_id}/reject",
    status_code=204,
    responses=responses(403, 404, 409),
)
async def reject_inbox_publication(
    publication_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    await publications.reject(session, principal, publication_id)


def _notice_revision(entries):
    """Track what can change in rendered notices without rendering every page."""
    mention = func.jsonb_array_elements(Message.mentions).table_valued("value")
    mentioned_names = (
        select(func.jsonb_object_agg(User.id, User.name))
        .select_from(mention)
        .join(User, User.id == cast(mention.c.value.op("->>")("id"), Uuid))
        .where(mention.c.value.op("->>")("type") == "user")
        .correlate(Message)
        .scalar_subquery()
    )
    return (
        select(
            func.hashtextextended(
                cast(
                    func.row(
                        Message.edited_at,
                        mentioned_names,
                        Comment.id,
                        Comment.edited_at,
                        Conversation.name,
                        Page.title,
                        MemoryItem.title,
                        Project.slug,
                        Workspace.slug,
                        User.name,
                    ),
                    Text,
                ),
                0,
            )
        )
        .select_from(Notification)
        .join(Workspace, Workspace.id == Notification.workspace_id)
        .outerjoin(User, User.id == Notification.actor_id)
        .outerjoin(
            Conversation,
            and_(
                Notification.source_type == "conversation",
                Conversation.id == Notification.source_id,
            ),
        )
        .outerjoin(
            Message,
            and_(
                Message.conversation_id == Conversation.id,
                Notification.target_type == "message",
                Message.id == Notification.target_id,
            ),
        )
        .outerjoin(
            Page, and_(Notification.source_type == "page", Page.id == Notification.source_id)
        )
        .outerjoin(Project, Project.id == Page.project_id)
        .outerjoin(
            MemoryItem,
            and_(
                Notification.source_type == "memory_item", MemoryItem.id == Notification.source_id
            ),
        )
        .outerjoin(
            Comment,
            and_(
                Notification.source_type.in_(("page", "memory_item")),
                Notification.target_type == "comment",
                Comment.id == Notification.target_id,
                Comment.thread_id == Notification.thread_id,
                Comment.deleted_at.is_(None),
            ),
        )
        .where(entries.c.kind == "notice", Notification.id == entries.c.id)
        .correlate(entries)
        .scalar_subquery()
    )


@router.get("/me/inbox/counts", dependencies=ONLY_READS)
async def inbox_counts(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    time_zone: str = "UTC",
    hidden: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> list[InboxCount]:
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    entry = (await _entries(session, principal, workspace_id, _zone(time_zone), scope)).c
    shown = entry.id.not_in(hidden) if hidden else true()
    stmt = select(
        entry.workspace_id,
        func.count().filter(shown).label("count"),
        func.count().filter(entry.kind == "task").label("tasks"),
        func.count().filter(shown, entry.kind == "capture").label("captures"),
        func.count().filter(shown, entry.kind == "notice").label("people"),
        func.count().filter(shown, entry.kind == "fact").label("review"),
        func.count().filter(shown, entry.kind == "publication").label("approvals"),
        func.count().filter(shown, entry.kind == "task").label("visible_tasks"),
    ).group_by(entry.workspace_id)
    # Compiling the shared visibility predicates costs more than executing them.
    await session.execute(text("SET LOCAL jit = off"))
    return [InboxCount(**row) for row in (await session.execute(stmt)).mappings()]


@router.get("/me/inbox")
async def get_inbox(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    time_zone: str = "UTC",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    cursor: str | None = None,
    kind: Literal["people", "review", "task", "file", "approval"] | None = None,
    hidden: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> InboxFeed:
    zone = _zone(time_zone)
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    entries = await _entries(session, principal, workspace_id, zone, scope)
    stmt = select(entries)
    if hidden:
        stmt = stmt.where(entries.c.id.not_in(hidden))
    if kind:
        stmt = stmt.where(
            entries.c.kind
            == {
                "people": "notice",
                "review": "fact",
                "task": "task",
                "file": "capture",
                "approval": "publication",
            }[kind]
        )
    entries = stmt.cte()
    entries = select(entries, _notice_revision(entries).label("notice_revision")).cte()
    after = None
    if cursor is not None:
        position = InboxCursor.decode(cursor)
        after = or_(
            entries.c.at < position.at,
            and_(
                entries.c.at == position.at,
                tuple_(entries.c.id, entries.c.kind) > (position.id, position.kind),
            ),
        )
    await session.execute(text("SET LOCAL jit = off"))
    rows, revision = await feed_page(
        session,
        entries,
        lambda c: (c.at.desc(), c.id, c.kind),
        limit=limit,
        offset=offset if cursor is None else 0,
        after=after,
    )
    drafts: dict[uuid.UUID, InboxPublication] = {}
    if principal.token_id is None and kind in (None, "approval"):
        # A draft withheld or redacted since keeps its entry: the revision says it changed.
        drafts = await publications.shown_drafts(session, principal, workspace_id, hidden)
        shown = "".join(
            card.model_dump_json() for _, card in sorted(drafts.items(), key=lambda c: str(c[0]))
        )
        revision = hashlib.md5(f"{revision}:{shown}".encode(), usedforsecurity=False).hexdigest()
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = InboxCursor(at=last.at, id=last.id, kind=last.kind).encode()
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
        unknown = await people.unknown(session, principal, [n.actor_id for n, _ in selected])
        notices = [
            InboxNotice(
                **notifications.item(n, shown).model_dump(),
                actor=None if n.actor_id in unknown else name,
            )
            for n, name in selected
            if (shown := rendered.get(n.id)) and not shown.withheld
        ]
    # Preserve the result order of the existing fact hydration query.
    facts = _facts(principal, scope, correlate_inputs=False).where(
        MemoryItem.id.in_(ids.get("fact", []))
    )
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
        publications=[drafts[i] for i in ids.get("publication", []) if i in drafts],
        has_more=next_cursor is not None,
        next_cursor=next_cursor,
        revision=revision,
    )
