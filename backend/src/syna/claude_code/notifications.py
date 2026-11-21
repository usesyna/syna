"""Task alerts follow the current access to the tracker and its reported rows."""

import uuid
from collections.abc import Collection

from sqlalchemy import Select, any_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import weblinks
from syna.databases.access import Reader
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.pages.models import Page, PageKind
from syna.permissions import Principal
from syna.workspaces.models import Project, Workspace

from .models import ClaudeCodeTaskReport

TASK_REPORT = "claude_code_task_report"


class _TaskReportSource:
    name = TASK_REPORT

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        reader = Reader(principal)
        row = aliased(Page)
        readable_row = (
            select(row.id)
            .where(
                row.id == any_(ClaudeCodeTaskReport.row_ids),
                row.kind == PageKind.ROW,
                row.trashed_at.is_(None),
                reader.can_read(row.project_id, row.level_rank),
            )
            .exists()
        )
        stmt = (
            select(ClaudeCodeTaskReport.id)
            .join(Page, Page.id == ClaudeCodeTaskReport.tracker_id)
            .where(
                Page.trashed_at.is_(None),
                reader.can_read(Page.project_id, Page.level_rank),
                readable_row,
            )
        )
        if workspace_id is not None:
            stmt = stmt.where(Page.workspace_id == workspace_id)
        return stmt

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found = set()
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=True)
            if await session.scalar(
                self.readable(principal, workspace_id).where(ClaudeCodeTaskReport.id == source_id)
            ):
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, registry.Rendered]:
        trackers = {
            report_id: registry.Rendered(
                place=title or None,
                excerpt=None,
                path=weblinks.page(workspace, project, tracker_id),
            )
            for report_id, tracker_id, title, workspace, project in await session.execute(
                self.readable(principal, None)
                .add_columns(Page.id, Page.title, Workspace.slug, Project.slug)
                .join(Workspace, Workspace.id == Page.workspace_id)
                .join(Project, Project.id == Page.project_id)
                .where(ClaudeCodeTaskReport.id.in_({item.source_id for item in notifications}))
            )
        }
        return {
            item.id: trackers[item.source_id]
            for item in notifications
            if item.source_id in trackers
        }


registry.register_source(_TaskReportSource())
