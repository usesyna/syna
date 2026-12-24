"""Resolve page display choices after the caller has established access to the page."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.instance import settings as instance_settings
from syna.pages.models import Page, PageKind
from syna.pages.schemas import PageDisplayDefault, PageDisplayDefaults, PageLayoutDefault
from syna.workspaces.models import Project, Workspace
from syna.workspaces.schemas import ProjectPageDisplay, WorkspacePageDisplay

SWITCHES = ("full_width", "show_subpages", "show_backlinks")
# What a page can say of itself; the layout is of rows only.
FIELDS = (*SWITCHES, "page_layout")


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
                *(inherited_value(field).label(field) for field in SWITCHES),
                *(
                    project_default(field).is_not(None).label(f"{field}_from_project")
                    for field in SWITCHES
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
            for field in SWITCHES
        },
        page_layout=await layout_default(session, page.project_id, page.parent_id)
        if page.kind is PageKind.ROW
        else None,
    )
    overrides = ProjectPageDisplay.model_validate(page, from_attributes=True)
    effective = WorkspacePageDisplay(
        **{
            field: value if value is not None else getattr(defaults, field).value
            for field, value in overrides.model_dump(include=set(SWITCHES)).items()
        },
        page_layout=overrides.page_layout
        or (defaults.page_layout.value if defaults.page_layout else None),
    )
    return effective, defaults, overrides


async def layout_default(
    session: AsyncSession, project_id: uuid.UUID, database_id: uuid.UUID | None = None
) -> PageLayoutDefault:
    """Where the pages of rows show their properties: as the nearest that says it, from the
    database out to the instance."""
    from syna.databases.models import Database

    chosen = (
        await session.execute(
            select(
                select(Database.page_layout)
                .where(Database.id == database_id)
                .scalar_subquery()
                .label("database"),
                Project.default_page_layout.label("project"),
                Workspace.default_page_layout.label("workspace"),
            )
            .select_from(Project)
            .join(Workspace, Workspace.id == Project.workspace_id)
            .where(Project.id == project_id)
        )
    ).one()
    for source, value in chosen._mapping.items():
        if value is not None:
            return PageLayoutDefault(value=value, source=source)
    settings = await instance_settings.get_settings(session)
    return PageLayoutDefault(value=settings.page_layout, source="instance")
