"""Resolve a page-based starter in the current reader's search scope."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import Page
from syna.pages.service import visible_pages
from syna.permissions import Principal
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings


async def topic(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_ids: Sequence[uuid.UUID] | None,
    project_ids: Sequence[uuid.UUID] | None,
    page_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, str] | None:
    stmt = (
        visible_pages(principal)
        .with_only_columns(Page.id, Page.title, Page.level_rank, Workspace)
        .join(Workspace, Workspace.id == Page.workspace_id)
        .where(Page.trashed_at.is_(None), Page.title != "")
        .execution_options(populate_existing=True)
    )
    if workspace_ids is not None:
        stmt = stmt.where(Page.workspace_id.in_(workspace_ids))
    if project_ids is not None:
        stmt = stmt.where(Page.project_id.in_(project_ids))
    if page_id is None:
        stmt = (
            stmt.where(Page.updated_at >= datetime.now(UTC) - timedelta(days=7))
            .order_by(Page.updated_at.desc(), Page.id)
            .limit(1)
        )
    else:
        stmt = stmt.where(Page.id == page_id)
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None
    target, title, rank, workspace = row
    ceiling = get_settings(workspace).external_processing_max_rank
    return (target, title) if ceiling is None or rank <= ceiling else None
