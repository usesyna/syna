"""Task alerts follow the current access to the tracker and its reported rows."""

import uuid
from collections.abc import Collection
from itertools import batched

from sqlalchemy import Select, Uuid, any_, literal, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, realtime, weblinks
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

    def tenancy(self) -> Select:
        return select(ClaudeCodeTaskReport.id, Page.workspace_id, Page.project_id).join(
            Page, Page.id == ClaudeCodeTaskReport.tracker_id
        )

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        reader = Reader(principal)
        row = aliased(Page)
        readable_row = (
            select(row.id)
            .where(
                row.id == any_(ClaudeCodeTaskReport.row_ids),
                row.kind == PageKind.ROW,
                row.trashed_at.is_(None),
                reader.can_read(row.project_id, row.level_rank, row.audience_id),
            )
            .exists()
        )
        stmt = (
            select(ClaudeCodeTaskReport.id)
            .join(Page, Page.id == ClaudeCodeTaskReport.tracker_id)
            .where(
                Page.trashed_at.is_(None),
                reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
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
                level_rank=rank,
                excerpt=None,
                path=weblinks.page(workspace, project, tracker_id),
            )
            for report_id, tracker_id, title, rank, workspace, project in await session.execute(
                self.readable(principal, None)
                .add_columns(Page.id, Page.title, Page.level_rank, Workspace.slug, Project.slug)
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


async def _invalidate_task_alerts(session: AsyncSession, event: events.Event) -> None:
    if event.target_id is None or event.workspace_id is None:
        return
    page_ids = list(
        {
            uuid.UUID(str(page_id))
            for page_id in (
                event.target_id,
                *event.payload.get("page_ids", ()),
                *event.metadata.get("page_ids", ()),
            )
        }
    )
    changed_pages = literal(page_ids, type_=ARRAY(Uuid()))
    user_ids = await session.scalars(
        select(Notification.user_id)
        .join(ClaudeCodeTaskReport, ClaudeCodeTaskReport.id == Notification.source_id)
        .where(
            Notification.source_type == TASK_REPORT,
            Notification.workspace_id == event.workspace_id,
            or_(
                ClaudeCodeTaskReport.tracker_id == any_(changed_pages),
                ClaudeCodeTaskReport.row_ids.overlap(changed_pages),
            ),
        )
        .distinct()
    )
    # The recipients may have lost access. Send only a request to reload their own alerts.
    for users in batched(user_ids, 100):
        await realtime.publish_ephemeral(
            session, "notification.invalidated", {}, realtime.to_users(users)
        )


events.subscribe(
    _invalidate_task_alerts,
    actions={
        "page.change_level",
        "page.change_privacy",
        "page.move",
        "page.trash",
        "page.restore",
    },
)
