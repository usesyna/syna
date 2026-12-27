"""The notification centre of a person: list, counts and read state.

Everything is read through the sources (``syna.notifications.registry``) with
the access of the caller at the moment of the request: a notification about a
place they can no longer read is neither listed nor counted.
"""

import uuid
from collections.abc import Collection
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import status
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, and_, func, or_, select, true, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.auth.principal import principal_of_user, still_valid
from syna.claude_code.models import ClaudeCodeTaskReport
from syna.claude_code.notifications import TASK_REPORT
from syna.errors import ApiError
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import Principal

__all__ = [
    "NotificationCounts",
    "NotificationItem",
    "NotificationList",
    "counts",
    "list_notifications",
    "mark_matching_read",
    "mark_read",
    "publish_read",
    "set_read",
    "unread_ids",
    "unread_sources",
    "visible",
]


class RefOut(BaseModel):
    type: str
    id: uuid.UUID


class NotificationPlace(BaseModel):
    kind: Literal["page", "comment", "message"]
    title: str | None = Field(description="Null where the place has no name.")
    path: str = Field(description="Where the web app opens it, from its root.")


class EndingAccess(BaseModel):
    """What ends, for the kind `access_end`."""

    of: Literal["workspace", "project", "group"]
    person: str | None = Field(description="Whose access it is. Null: the caller's own.")
    ends_on: date


class NotificationItem(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: str = Field(
        description="`mention`, `direct_message`, `thread_reply`, `keyword`, `message`, "
        "`conversation_added`, `comment_mention`, `comment_reply`, `comment_thread_opened`, "
        "`comment_thread_resolved`, `scheduled_message_failed`; more may come."
    )
    level_rank: int | None = Field(default=None, exclude=True)
    actor_id: uuid.UUID | None
    source: RefOut = Field(description="Where it happened: a conversation, a page, ...")
    target: RefOut = Field(description="What it is about: a message, a comment, ...")
    thread_id: uuid.UUID | None
    place: str | None = Field(
        description="The name of the place as the caller may see it now (`#channel`, a page "
        "title); null for a direct conversation."
    )
    excerpt: str | None = Field(description="The start of the message or comment.")
    path: str = Field(description="Where the web app opens it, from its root.")
    count: int | None = Field(
        default=None, description="How many things it sums up, when it is one for several."
    )
    mentions: int = Field(
        default=0,
        description="For who just joined: in how many places they were mentioned before.",
    )
    places: list[NotificationPlace] = Field(
        default=[], description="Of these places, the latest the caller can open now."
    )
    ending: EndingAccess | None = None
    created_at: datetime
    read_at: datetime | None


class NotificationList(BaseModel):
    items: list[NotificationItem] = Field(description="Newest first.")
    has_more: bool
    unread_count: int = Field(description="Unread notifications the caller can still open.")


class WorkspaceCount(BaseModel):
    workspace_id: uuid.UUID
    unread: int


class NotificationCounts(BaseModel):
    total: int
    workspaces: list[WorkspaceCount]


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "notification.not_found", "Notification not found")


def visible(
    principal: Principal,
    workspace_id: uuid.UUID | None = None,
    *,
    only: str | None = None,
    among: Collection[str] | None = None,
    targets: bool = True,
) -> list[ColumnElement[bool]]:
    """One condition per source (or the source named ``only``, or those named in ``among``):
    the caller's notifications about a source of that kind they can read now. Each one is
    queried on its own (the sources build their SQL on the same access scope)."""
    mine = [Notification.user_id == principal.user_id]
    if workspace_id is not None:
        mine.append(Notification.workspace_id == workspace_id)
    return [
        and_(
            *mine,
            source.target_visible(principal)
            if targets and hasattr(source, "target_visible")
            else true(),
            source.delivery_visible(principal) if hasattr(source, "delivery_visible") else true(),
            Notification.source_type == source.name,
            Notification.source_id.in_(source.readable(principal, workspace_id).scalar_subquery()),
        )
        for source in registry.sources()
        if (only is None or source.name == only) and (among is None or source.name in among)
    ]


async def unread_sources(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID | None = None,
    *filters: ColumnElement[bool],
) -> set[str]:
    """The kinds of source the caller's unread notifications are about, readable or not: the
    ones worth asking :func:`visible` about, whose conditions take longer to plan than these
    few rows to read. Never an answer by itself."""
    stmt = select(Notification.source_type).where(
        Notification.user_id == principal.user_id, Notification.read_at.is_(None), *filters
    )
    if workspace_id is not None:
        stmt = stmt.where(Notification.workspace_id == workspace_id)
    return set(await session.scalars(stmt.distinct()))


async def unread_ids(
    session: AsyncSession,
    principal: Principal,
    *filters: ColumnElement[bool],
    targets: bool = True,
) -> list[uuid.UUID]:
    """The caller's unread notifications matching ``filters`` that they may read now: what a
    bulk change may touch, whatever the filters name."""
    found: list[uuid.UUID] = []
    for condition in visible(principal, targets=targets):
        found += await session.scalars(
            select(Notification.id).where(condition, Notification.read_at.is_(None), *filters)
        )
    return found


async def render(
    session: AsyncSession, principal: Principal, notifications: list[Notification]
) -> dict[uuid.UUID, registry.Rendered]:
    by_source: dict[str, list[Notification]] = {}
    for notification in notifications:
        by_source.setdefault(notification.source_type, []).append(notification)
    rendered: dict[uuid.UUID, registry.Rendered] = {}
    for name, group in by_source.items():
        source = registry.get_source(name)
        if source is not None:
            rendered.update(await source.render(session, principal, group))
    return rendered


async def render_for_email(
    session: AsyncSession, user_id: uuid.UUID, rows: list[Notification]
) -> dict[uuid.UUID, registry.Rendered]:
    """Due reminders follow the active sessions considered by the assignment sweep."""
    from syna.databases.tasks import DUE_REMINDER

    groups: dict[bool, list[Notification]] = {}
    for row in rows:
        groups.setdefault(row.kind == DUE_REMINDER, []).append(row)
    shown = {}
    for include_active_sessions, group in groups.items():
        principal = await principal_of_user(
            session, user_id, include_active_sessions=include_active_sessions
        )
        if await still_valid(session, principal):
            shown.update(await render(session, principal, group))
    return shown


async def recheck_delivery(
    session: AsyncSession,
    user_id: uuid.UUID,
    notifications: list[Notification],
    shown: dict[uuid.UUID, registry.Rendered],
    principal: Principal | None = None,
) -> dict[uuid.UUID, registry.Rendered]:
    """Hold the recipient's grants through the handoff of the rendered notification."""
    from syna.audiences.models import Audience
    from syna.messaging.access import lock_person
    from syna.messaging.models import Message
    from syna.messaging.references import page_ids
    from syna.pages.models import Page
    from syna.workspaces.models import Project, Workspace

    rows = [row for row in notifications if row.id in shown]
    if not rows:
        return {}
    pages = {row.source_id for row in rows if row.source_type == "page"}
    message_ids = {row.message_id for row in rows if row.message_id is not None}
    if message_ids:
        for body in await session.scalars(select(Message.body).where(Message.id.in_(message_ids))):
            pages.update(page_ids(body))
    workspaces = {row.workspace_id for row in rows}
    await session.execute(
        select(Workspace.id)
        .where(Workspace.id.in_(workspaces))
        .order_by(Workspace.id)
        .with_for_update(read=True)
    )
    if pages:
        placements = select(Page.id, Page.project_id, Page.audience_id).where(Page.id.in_(pages))
        before = set((await session.execute(placements)).all())
        projects = {project_id for _, project_id, _ in before}
        await session.execute(
            select(Project.id)
            .where(Project.id.in_(projects))
            .order_by(Project.id)
            .with_for_update(read=True)
        )
    for workspace_id in sorted(workspaces):
        await lock_person(session, user_id, workspace_id)
    if pages:
        await session.execute(
            select(Audience.id)
            .where(Audience.id.in_({audience_id for _, _, audience_id in before if audience_id}))
            .order_by(Audience.id)
            .with_for_update(read=True)
        )
        after = await session.execute(placements.order_by(Page.id).with_for_update(read=True))
        if set(after) != before:
            return {}
    if principal is None:
        current = await render_for_email(session, user_id, rows)
    elif await still_valid(session, principal):
        current = await render(session, principal, rows)
    else:
        return {}
    return {key: value for key, value in current.items() if value == shown[key]}


def item(notification: Notification, shown: registry.Rendered) -> NotificationItem:
    return NotificationItem(
        id=notification.id,
        workspace_id=notification.workspace_id,
        kind=notification.kind,
        actor_id=notification.actor_id,
        source=RefOut(type=notification.source_type, id=notification.source_id),
        target=RefOut(type=notification.target_type, id=notification.target_id),
        thread_id=notification.thread_id,
        level_rank=shown.level_rank,
        place=shown.place,
        excerpt=shown.excerpt,
        path=shown.path,
        count=shown.count,
        mentions=shown.mentions,
        places=[
            NotificationPlace(kind=place.kind, title=place.title, path=place.path)
            for place in shown.places
        ],
        ending=EndingAccess(**shown.extra) if notification.kind == "access_end" else None,
        created_at=notification.created_at,
        read_at=notification.read_at,
    )


async def list_notifications(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None,
    unread_only: bool,
    before: uuid.UUID | None,
    limit: int,
    targets: bool = True,
) -> NotificationList:
    stmt = (
        select(Notification)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit + 1)
    )
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    if before is not None:
        kind = await session.scalar(
            select(Notification.source_type).where(
                Notification.id == before, Notification.user_id == principal.user_id
            )
        )
        conditions = visible(principal, workspace_id, only=kind, targets=targets) if kind else []
        if not conditions:
            raise _not_found()
        cursor = (
            await session.execute(
                select(Notification.created_at, Notification.id).where(
                    Notification.id == before, *conditions
                )
            )
        ).one_or_none()
        if cursor is None:
            raise _not_found()
        stmt = stmt.where(
            tuple_(Notification.created_at, Notification.id) < tuple_(cursor[0], cursor[1])
        )
    rows: list[Notification] = []
    unread = 0
    for condition in visible(principal, workspace_id, targets=targets):
        rows += await session.scalars(stmt.where(condition))
        unread += (
            await session.scalar(
                select(func.count())
                .select_from(Notification)
                .where(condition, Notification.read_at.is_(None))
            )
            or 0
        )
    rows.sort(key=lambda row: (row.created_at, row.id), reverse=True)
    page = rows[:limit]
    shown = await render(session, principal, page)
    return NotificationList(
        items=[item(row, shown[row.id]) for row in page if row.id in shown],
        has_more=len(rows) > limit,
        unread_count=unread,
    )


async def counts(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None = None
) -> NotificationCounts:
    unread: dict[uuid.UUID, int] = {}
    among = await unread_sources(session, principal, workspace_id)
    for condition in visible(principal, workspace_id, among=among, targets=True):
        for space_id, count in await session.execute(
            select(Notification.workspace_id, func.count())
            .where(condition, Notification.read_at.is_(None))
            .group_by(Notification.workspace_id)
        ):
            unread[space_id] = unread.get(space_id, 0) + count
    return NotificationCounts(
        total=sum(unread.values()),
        workspaces=[
            WorkspaceCount(workspace_id=space_id, unread=count)
            for space_id, count in sorted(unread.items(), key=lambda item: str(item[0]))
        ],
    )


async def publish_read(
    session: AsyncSession, user_id: uuid.UUID, changed: list[Notification]
) -> None:
    """Tell the other devices of the person: their lists and counts are loaded again. One
    event per source, which reaches them only while they can read it."""
    sources = dict.fromkeys((row.source_type, row.source_id, row.workspace_id) for row in changed)
    for source_type, source_id, workspace_id in sources:
        await realtime.publish(
            session,
            "notification.read",
            {
                "conversation_ids": [source_id] if source_type == "conversation" else [],
                "sources": [{"type": source_type, "id": source_id}],
            },
            registry.to_readers(registry.Ref(source_type, source_id), workspace_id, [user_id]),
        )


async def set_read(
    session: AsyncSession, principal: Principal, notification_id: uuid.UUID, read: bool
) -> NotificationItem:
    notification = await session.scalar(
        select(Notification).where(
            Notification.id == notification_id, Notification.user_id == principal.user_id
        )
    )
    # Rendering checks that the caller can still read it.
    shown = (await render(session, principal, [notification])) if notification else {}
    if notification is None or notification.id not in shown:
        raise _not_found()
    if (notification.read_at is not None) != read:
        notification.read_at = datetime.now(UTC) if read else None
        await session.flush()
        await publish_read(session, principal.user_id, [notification])
    return item(notification, shown[notification.id])


async def mark_read(
    session: AsyncSession,
    principal: Principal,
    *conditions: ColumnElement[bool],
    workspace_id: uuid.UUID | None = None,
    source_type: str | None = None,
    source_id: uuid.UUID | None = None,
    thread_id: uuid.UUID | None = None,
    target_id: uuid.UUID | None = None,
) -> int:
    """Mark as read the caller's unread notifications matching the filters; all without any.

    Only what the caller may read now is touched, whatever the filters name."""
    filters = list(conditions)
    if workspace_id is not None:
        filters.append(Notification.workspace_id == workspace_id)
    if source_type == "page" and source_id is not None:
        reports = select(ClaudeCodeTaskReport.id).where(
            ClaudeCodeTaskReport.tracker_id == source_id
        )
        filters.append(
            or_(
                and_(Notification.source_type == "page", Notification.source_id == source_id),
                and_(Notification.source_type == TASK_REPORT, Notification.source_id.in_(reports)),
            )
        )
    else:
        if source_type is not None:
            filters.append(Notification.source_type == source_type)
        if source_id is not None:
            filters.append(Notification.source_id == source_id)
    if thread_id is not None:
        filters.append(
            or_(Notification.thread_id == thread_id, Notification.target_id == thread_id)
        )
    if target_id is not None:
        filters.append(Notification.target_id == target_id)
    return len(await mark_matching_read(session, principal, *filters))


async def mark_matching_read(
    session: AsyncSession,
    principal: Principal,
    *filters: ColumnElement[bool],
    targets: bool = True,
) -> list[Notification]:
    """Mark matching unread notifications and return the rows changed for auditing."""
    stmt = (
        update(Notification)
        .where(Notification.read_at.is_(None), *filters)
        .values(read_at=func.now())
        .returning(Notification)
    )
    changed = []
    for condition in visible(principal, targets=targets):
        changed.extend(
            await session.scalars(
                stmt.where(condition).execution_options(synchronize_session=False)
            )
        )
    if changed:
        await publish_read(session, principal.user_id, changed)
    return changed
