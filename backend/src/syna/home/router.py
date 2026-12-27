"""Personal Home projections. Each source is filtered before ordering or deriving a title."""

import uuid
from datetime import date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Select, func, select, true
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import Principal, PrincipalDep
from syna.connections import service as connections
from syna.connections.models import Connection, ConnectionState
from syna.databases.assigned import HomeAssignedRow, HomePageItem, assigned_rows
from syna.db import ONLY_READS, SessionDep
from syna.home import briefing
from syna.memory.models import MemoryItem, ReviewStatus
from syna.memory.router import _review_inbox
from syna.messaging.models import Conversation
from syna.notifications import preferences
from syna.notifications import service as notifications
from syna.notifications.models import Notification
from syna.pages.models import Page
from syna.workspaces.models import Project

router = APIRouter(tags=["home"])

#: Changes by others over a weekend still reach Monday's briefing.
CHANGES_SINCE = timedelta(days=3)
#: Unread replies and direct messages shown, the newest of each place first.
REPLIES = 10
REPLY_KINDS = ("direct_message", "thread_reply", "comment_reply")


class HomeReview(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    title: str
    pending: bool
    raised_at: datetime


class HomeSource(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    project_slug: str
    project_name: str
    name: str
    state: ConnectionState
    last_success_at: datetime | None
    updated_at: datetime


class HomeNotification(notifications.NotificationItem):
    project_id: uuid.UUID | None = Field(
        description="The project of the page, fact or channel it happened in, which the "
        "caller can read; null for a direct or group conversation."
    )


class HomeFeed(BaseModel):
    recent: list[HomePageItem]
    changes: list[HomePageItem] = Field(
        description="Pages someone else changed in the last three days, newest first."
    )
    assigned: list[HomeAssignedRow]
    reviews: list[HomeReview]
    mentions: list[HomeNotification]
    replies: list[HomeNotification] = Field(
        description="The newest unread direct message or reply to the caller in each "
        "conversation or page, newest first."
    )
    sources: list[HomeSource] = Field(
        description="Sources the caller sees that are stopped by an error or failing."
    )


@router.get("/me/home/briefing/summary")
async def get_briefing_summary(
    principal: PrincipalDep,
    session: SessionDep,
    language: briefing.Language = "en",
    snoozed: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> briefing.BriefingSummaryOut:
    """Today's summary of the briefing if a model wrote it, otherwise whether one can.

    Today and what is due are read in the time zone of the caller's notification settings.
    `snoozed`: the items the reader put off until a later day, which no sentence shown
    cites. Never calls a model. Each sentence is shown only while the caller can read every
    item it cites. `off` when the caller turned the briefing off."""
    today = await _briefing_day(session, principal)
    if today is None:
        return briefing.BriefingSummaryOut(state="off")
    day, zone = today
    listing = await _briefing_items(session, principal, day, zone, snoozed)
    return await briefing.read(session, principal, listing, day, language)


@router.post("/me/home/briefing/summary")
async def write_briefing_summary(
    principal: PrincipalDep,
    session: SessionDep,
    language: briefing.Language = "en",
    snoozed: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> briefing.BriefingSummaryOut:
    """Write today's summary of the briefing, once a day per language: a later call reads
    the one already written. Today and what is due are read in the time zone of the
    caller's notification settings; the items in `snoozed` are not sent to a model.
    `failed` when no model answered with a usable sentence; nothing is kept then. `off`,
    without calling a model, when the caller turned the briefing off."""
    today = await _briefing_day(session, principal)
    if today is None:
        return briefing.BriefingSummaryOut(state="off")
    day, zone = today
    return await briefing.write(
        session,
        principal,
        lambda: _briefing_items(session, principal, day, zone, snoozed),
        day,
        language,
    )


async def _briefing_day(
    session: AsyncSession, principal: Principal
) -> tuple[date, ZoneInfo] | None:
    """The person's today in the time zone they saved, or else where their device last said
    they are, as in the lists. Never one a request picks: one paid summary a day. None when
    they turned the briefing off."""
    chosen = await preferences.get_preferences(session, principal.user_id)
    if not chosen.briefing_enabled:
        return None
    zone = chosen.time_zone
    # What is there before anybody chooses one.
    if zone == preferences.NotificationPreferences().time_zone:
        zone = (await session.get_one(User, principal.user_id)).time_zone or zone
    return briefing.today_in(zone)


async def _briefing_items(
    session: AsyncSession,
    principal: Principal,
    day: date,
    zone: ZoneInfo,
    snoozed: list[uuid.UUID] | None,
) -> briefing.Listing:
    chosen = await preferences.get_preferences(session, principal.user_id)
    if not chosen.briefing_enabled:
        return briefing.Listing()
    feed = await home_feed(session, principal)
    hidden = chosen.briefing_hidden_projects
    return briefing.candidates(feed, day, zone, hidden, set(snoozed or ()))


@router.get("/me/home", dependencies=ONLY_READS)
async def get_home(
    principal: PrincipalDep, session: SessionDep, workspace_id: uuid.UUID | None = None
) -> HomeFeed:
    return await home_feed(session, principal, workspace_id)


async def home_feed(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None = None
) -> HomeFeed:
    """What Home shows the principal now, in one workspace or in all of them."""
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)

    def newest(limit: int, *conditions: ColumnElement[bool]) -> Select:
        """The last changed of the readable pages. Taken from each project first, which an
        index gives in this order: a project can hold a million rows."""
        newest_here = (
            select(Page.id, Page.workspace_id, Page.project_id, Page.title, Page.updated_at)
            .where(
                permissions.content_visible(
                    principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
                ),
                Page.trashed_at.is_(None),
                *conditions,
            )
            .order_by(Page.updated_at.desc(), Page.id)
            .limit(limit)
            .correlate(scope)
            .lateral("newest_here")
        )
        return (
            select(
                newest_here,
                Project.slug.label("project_slug"),
                Project.name.label("project_name"),
            )
            .select_from(scope)
            .join(newest_here, true())
            .join(Project, Project.id == newest_here.c.project_id)
            .order_by(newest_here.c.updated_at.desc(), newest_here.c.id)
            .limit(limit)
        )

    pages = newest(6)
    changes = newest(
        10,
        Page.updated_by_id.is_distinct_from(principal.user_id),
        Page.updated_at > func.now() - CHANGES_SINCE,
    )
    sources = (
        select(
            Connection.id,
            Connection.workspace_id,
            Connection.project_id,
            Project.slug.label("project_slug"),
            Project.name.label("project_name"),
            Connection.name,
            Connection.state,
            Connection.last_success_at,
            Connection.updated_at,
        )
        .join_from(Connection, scope, connections.needs_attention(principal, scope))
        .join(Project, Project.id == Connection.project_id)
        .order_by(Connection.updated_at.desc(), Connection.id)
        .limit(10)
    )
    reviews, raised_at = _review_inbox(principal, workspace_id, None, require_evidence=True)
    reviews = reviews.with_only_columns(
        MemoryItem.id,
        MemoryItem.workspace_id,
        MemoryItem.project_id,
        func.coalesce(func.nullif(MemoryItem.title, ""), func.left(MemoryItem.body, 160)).label(
            "title"
        ),
        (MemoryItem.review_status.is_not_distinct_from(ReviewStatus.PENDING)).label("pending"),
        raised_at.label("raised_at"),
    ).order_by(raised_at.desc(), MemoryItem.id)
    mentions: list[Notification] = []
    replies: list[Notification] = []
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
        # The newest unread reply of each conversation or page, so one busy place
        # cannot use up the limit.
        newest = (
            select(Notification)
            .where(
                visible,
                Notification.kind.in_(REPLY_KINDS),
                Notification.read_at.is_(None),
            )
            .ext(distinct_on(Notification.source_type, Notification.source_id))
            .order_by(
                Notification.source_type,
                Notification.source_id,
                Notification.created_at.desc(),
                Notification.id,
            )
            .subquery()
        )
        latest = aliased(Notification, newest)
        replies.extend(
            await session.scalars(
                select(latest).order_by(latest.created_at.desc(), latest.id).limit(REPLIES)
            )
        )
    replies = sorted(replies, key=lambda n: n.created_at, reverse=True)
    rendered = await notifications.render(session, principal, [*mentions, *replies])
    readable = [
        n for n in [*mentions, *replies] if n.id in rendered and not rendered[n.id].withheld
    ]
    # Where each one happened, read only of what the caller can open now.
    projects: dict[tuple[str, uuid.UUID], uuid.UUID | None] = {}
    for kind, table in (
        ("page", Page),
        ("memory_item", MemoryItem),
        ("conversation", Conversation),
    ):
        ids = {n.source_id for n in readable if n.source_type == kind}
        if ids:
            rows = await session.execute(
                select(table.id, table.project_id).where(table.id.in_(ids))
            )
            projects.update(((kind, row.id), row.project_id) for row in rows)

    def shown(entries: list[Notification]) -> list[HomeNotification]:
        return [
            HomeNotification(
                **notifications.item(n, rendered[n.id]).model_dump(),
                project_id=projects.get((n.source_type, n.source_id)),
            )
            for n in entries
            if n.id in rendered and not rendered[n.id].withheld
        ]

    return HomeFeed(
        recent=[HomePageItem(**row) for row in (await session.execute(pages)).mappings()],
        changes=[HomePageItem(**row) for row in (await session.execute(changes)).mappings()],
        assigned=await assigned_rows(session, principal, scope),
        reviews=[HomeReview(**row) for row in (await session.execute(reviews)).mappings()],
        mentions=shown(mentions),
        replies=shown(replies)[:REPLIES],
        sources=[HomeSource(**row) for row in (await session.execute(sources)).mappings()],
    )
