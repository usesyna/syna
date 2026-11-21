"""Resolve page display choices after the caller has established access to the page."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import Page
from syna.pages.schemas import PageDisplayDefault, PageDisplayDefaults
from syna.workspaces.models import Project, Workspace
from syna.workspaces.schemas import ProjectPageDisplay, WorkspacePageDisplay

FIELDS = ("full_width", "show_subpages", "show_backlinks")


def project_default(field: str):
    return getattr(Project, f"default_{field}")


def inherited_value(field: str):
    return func.coalesce(project_default(field), getattr(Workspace, f"default_{field}"))


async def resolve(
    session: AsyncSession, page: Page
) -> tuple[WorkspacePageDisplay, PageDisplayDefaults, ProjectPageDisplay]:
    inherited = (
        await session.execute(
            select(
                *(inherited_value(field).label(field) for field in FIELDS),
                *(
                    project_default(field).is_not(None).label(f"{field}_from_project")
                    for field in FIELDS
                ),
            )
            .select_from(Project)
            .join(Workspace, Workspace.id == Project.workspace_id)
            .where(Project.id == page.project_id)
        )
    ).one()
    defaults = PageDisplayDefaults(
        **{
            field: PageDisplayDefault(
                value=getattr(inherited, field),
                source="project" if getattr(inherited, f"{field}_from_project") else "workspace",
            )
            for field in FIELDS
        }
    )
    overrides = ProjectPageDisplay.model_validate(page, from_attributes=True)
    effective = WorkspacePageDisplay(
        **{
            field: value if value is not None else getattr(defaults, field).value
            for field, value in overrides.model_dump().items()
        }
    )
    return effective, defaults, overrides
