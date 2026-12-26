"""Stale pages and page reviews. Functions flush; the caller commits."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, Select, String, and_, cast, distinct, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions
from syna.health.models import PageReview
from syna.memory import access
from syna.memory.models import FactEvidence, MemoryItem, MemoryKind
from syna.pages.models import Page, PageKind, ReferenceTarget
from syna.pages.reading import ActivePageReference as PageReference
from syna.pages.service import PageAccess
from syna.pages.verification import expired
from syna.permissions import Principal
from syna.workspaces import people
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings as workspace_settings

# Only documents. A database page does not change when its rows do, so its age says
# nothing; rows are records kept up to date through their database; whiteboards are
# not in the page tree.
_LISTED_KINDS = (PageKind.DOC,)


@dataclass(frozen=True, slots=True)
class StalePage:
    page: Page
    reviewed_at: datetime | None
    reviewed_by: str | None
    backlinks: int
    citations: int


@dataclass(frozen=True, slots=True)
class Review:
    reviewed_at: datetime
    reviewed_by_id: uuid.UUID | None
    reviewed_by: str | None


def _usage(principal: Principal, workspace_id: uuid.UUID) -> tuple[ColumnElement, ColumnElement]:
    """How many pages link to ``Page`` and how many facts derive from it, among readable ones.

    The mirror of a page and the page are one target: citing the mirror is
    linking the page.
    """
    scope = permissions.access_scope(principal, workspace_id=workspace_id).cte("read_scope")
    mirrors = select(MemoryItem.id).where(
        MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == cast(Page.id, String)
    )
    citing = aliased(Page)
    backlinks = (
        select(func.count(distinct(PageReference.page_id)))
        .join(citing, citing.id == PageReference.page_id)
        .join(
            scope,
            permissions.content_visible(
                principal,
                scope,
                citing.project_id,
                citing.level_rank,
                audience_id=citing.audience_id,
            ),
        )
        .where(
            citing.trashed_at.is_(None),
            citing.id != Page.id,
            or_(
                and_(
                    PageReference.target_type == ReferenceTarget.PAGE,
                    PageReference.target_id == Page.id,
                ),
                and_(
                    PageReference.target_type == ReferenceTarget.MEMORY_ITEM,
                    PageReference.target_id.in_(mirrors),
                ),
            ),
        )
        .correlate(Page)
        .scalar_subquery()
    )
    fact = aliased(MemoryItem)
    citations = (
        select(func.count(distinct(FactEvidence.fact_id)))
        .join(fact, fact.id == FactEvidence.fact_id)
        .join(scope, access.readable(principal, scope, fact))
        .where(FactEvidence.source_id.in_(mirrors))
        .correlate(Page)
        .scalar_subquery()
    )
    return backlinks, citations


def _stale(
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    cutoff: datetime,
) -> tuple[Select, ColumnElement, ColumnElement]:
    scope = permissions.access_scope(
        principal, workspace_id=workspace_id, project_id=project_id
    ).cte("edit_scope")
    last_activity = func.greatest(Page.updated_at, PageReview.reviewed_at, Page.verified_at)
    backlinks, citations = _usage(principal, workspace_id)
    stmt = (
        select(
            Page,
            PageReview.reviewed_at,
            PageReview.reviewed_by_id,
            backlinks.label("backlinks"),
            citations.label("citations"),
        )
        .select_from(Page)
        .join(
            scope,
            and_(
                permissions.content_visible(
                    principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
                ),
                scope.c.role.in_(access.EDITOR_ROLES),
            ),
        )
        .outerjoin(PageReview, PageReview.page_id == Page.id)
        .where(
            Page.workspace_id == workspace_id,
            Page.trashed_at.is_(None),
            Page.kind.in_(_LISTED_KINDS),
            or_(last_activity < cutoff, expired()),
        )
    )
    return stmt, backlinks + citations, last_activity


async def stale_pages(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, int, list[StalePage]]:
    """``(threshold_days, total, page)`` of the stale pages the caller edits.

    Ranked by how much they are still relied on, then oldest first.
    """
    workspace = await session.get_one(Workspace, workspace_id)
    days = workspace_settings(workspace).stale_page_days
    cutoff = datetime.now(UTC) - timedelta(days=days)
    stmt, usage, last_activity = _stale(principal, workspace_id, project_id, cutoff)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    found = await session.execute(
        stmt.order_by(expired().is_(True).desc(), usage.desc(), last_activity, Page.id)
        .limit(limit)
        .offset(offset)
    )
    rows = found.all()
    names = await people.names(session, principal, (row.reviewed_by_id for row in rows))
    pages = [
        StalePage(
            page=row.Page,
            reviewed_at=row.reviewed_at,
            reviewed_by=names.get(row.reviewed_by_id),
            backlinks=row.backlinks,
            citations=row.citations,
        )
        for row in rows
    ]
    return days, total, pages


async def get_review(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID
) -> Review | None:
    row = (
        await session.execute(
            select(PageReview.reviewed_at, PageReview.reviewed_by_id).where(
                PageReview.page_id == page_id
            )
        )
    ).one_or_none()
    if row is None:
        return None
    names = await people.names(session, principal, [row.reviewed_by_id])
    return Review(row.reviewed_at, row.reviewed_by_id, names.get(row.reviewed_by_id))


async def mark_reviewed(session: AsyncSession, found: PageAccess) -> Review:
    """Record that the caller confirmed the page is still accurate (editor role, checked by
    the caller): its clock starts again."""
    page = found.page
    await session.execute(
        insert(PageReview)
        .values(page_id=page.id, reviewed_by_id=found.access.user_id)
        .on_conflict_do_update(
            index_elements=[PageReview.page_id],
            set_={"reviewed_by_id": found.access.user_id, "reviewed_at": func.now()},
        )
    )
    await events.emit(
        session,
        "page.review",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={"project_id": page.project_id},
    )
    review = await get_review(session, found.principal, page.id)
    assert review is not None
    return review
