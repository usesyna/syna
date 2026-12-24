"""The page a project opens on.

The admins of a project choose one of its documents or databases. It is answered only to
who can read it: everyone else gets the project's overview, and is not told that a page
was chosen. A page that is moved away, trashed or deleted stops being the home.
"""

import uuid

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.errors import ApiError
from syna.pages import service
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, ProjectAccess
from syna.workspaces.models import Project


class ProjectHome(BaseModel):
    page_id: uuid.UUID | None = Field(
        description="The page the project opens on, or null for its overview."
    )


async def get(session: AsyncSession, principal: Principal, access: ProjectAccess) -> ProjectHome:
    page_id = await session.scalar(
        service.visible_pages(principal, project_id=access.project_id)
        .with_only_columns(Page.id)
        .join(Project, Project.home_page_id == Page.id)
        .where(
            Project.id == access.project_id,
            Page.project_id == access.project_id,
            Page.trashed_at.is_(None),
        )
    )
    return ProjectHome(page_id=page_id)


async def choose(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    page_id: uuid.UUID | None,
) -> ProjectHome:
    if page_id is not None:
        found = await service.get_page(session, principal, page_id, in_trash=False)
        if found.page.project_id != access.project_id:
            raise ApiError(404, "page.not_found", "Page not found")
        if found.page.kind not in (PageKind.DOC, PageKind.DATABASE):
            raise ApiError(
                409, "project.home_kind", "Only a document or a database can be the home"
            )
    project = await session.scalar(
        select(Project).where(Project.id == access.project_id).with_for_update()
    )
    if project.home_page_id != page_id:
        # Named by their ids, so that the log shows it only to who can read those pages.
        involved = [str(value) for value in (project.home_page_id, page_id) if value is not None]
        project.home_page_id = page_id
        await events.emit(
            session,
            "project.change_home",
            workspace_id=access.workspace_id,
            target_type="project",
            target_id=access.project_id,
            metadata={
                "name": project.name,
                "chosen": page_id is not None,
                "page_ids": involved,
            },
        )
    return ProjectHome(page_id=page_id)
