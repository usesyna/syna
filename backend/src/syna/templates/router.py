"""Page template gallery and single-transaction creation."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.pages import service as pages
from syna.pages.schemas import PageOut
from syna.pages.template_catalog import Language
from syna.permissions import (
    ProjectAccess,
    WorkspaceAccess,
    require_project_role,
    require_workspace_role,
)
from syna.templates import project_catalog, saved, service
from syna.templates.service import (
    CreateFromPageTemplate,
    PageTemplateOut,
    SavePageTemplate,
    UpdatePageTemplate,
)
from syna.workspaces.models import Role

router = APIRouter(tags=["page templates"])
AsProjectEditor = Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))]
AsWorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]


@router.get("/workspaces/{workspace_id}/page-templates")
async def list_page_templates(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep, language: Language = "en"
) -> list[PageTemplateOut]:
    return await service.list_page_templates(session, principal, workspace_id, language)


@router.get("/workspaces/{workspace_id}/project-templates")
async def list_project_templates(
    access: AsWorkspaceMember, session: SessionDep, language: Language = "en"
) -> list[project_catalog.ProjectTemplateOut]:
    """The templates a new project can start from: the built-in ones, then, for the admins of
    the workspace, those saved from projects, with what the caller would receive of them."""
    return [*project_catalog.catalog(language), *await saved.catalog(session, access)]


@router.get("/workspaces/{workspace_id}/project-templates/saved", responses=responses(403, 404))
async def list_workspace_saved_project_templates(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[saved.SavedProjectTemplateOut]:
    """Every template saved in the workspace, deleted ones and those whose project is gone
    included (workspace admins)."""
    return await saved.list_workspace_templates(session, principal, workspace_id)


@router.post(
    "/projects/{project_id}/project-templates",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409),
)
async def save_project_template(
    payload: saved.SaveProjectTemplate,
    access: AsProjectEditor,
    principal: PrincipalDep,
    session: SessionDep,
) -> saved.SavedProjectTemplateOut:
    """Save the project as a template of its workspace (workspace admins)."""
    template = await saved.save_template(session, principal, access, payload)
    await session.commit()
    return template


@router.get("/projects/{project_id}/project-templates", responses=responses(403, 404))
async def list_saved_project_templates(
    access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> list[saved.SavedProjectTemplateOut]:
    """The templates saved from this project, deleted ones included (workspace admins)."""
    return await saved.list_project_templates(session, principal, access)


@router.patch("/project-templates/{template_id}", responses=responses(403, 404))
async def update_project_template(
    template_id: uuid.UUID,
    payload: saved.UpdateProjectTemplate,
    principal: PrincipalDep,
    session: SessionDep,
) -> saved.SavedProjectTemplateOut:
    """Rename a saved template, or offer it to every workspace (instance admins)."""
    template = await saved.update_template(session, principal, template_id, payload)
    await session.commit()
    return template


@router.post("/project-templates/{template_id}/refresh", responses=responses(403, 404, 409))
async def refresh_project_template(
    template_id: uuid.UUID,
    payload: saved.RefreshProjectTemplate,
    principal: PrincipalDep,
    session: SessionDep,
) -> saved.SavedProjectTemplateOut:
    """Save the project the template came from again, as it is now."""
    template = await saved.refresh_template(session, principal, template_id, payload)
    await session.commit()
    return template


@router.delete("/project-templates/{template_id}", responses=responses(404))
async def delete_project_template(
    template_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> saved.SavedProjectTemplateOut:
    """Put a saved template aside: new projects no longer start from it until it is restored."""
    template = await saved.delete_template(session, principal, template_id)
    await session.commit()
    return template


@router.post("/project-templates/{template_id}/restore", responses=responses(404))
async def restore_project_template(
    template_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> saved.SavedProjectTemplateOut:
    template = await saved.delete_template(session, principal, template_id, restore=True)
    await session.commit()
    return template


@router.post("/pages/{page_id}/templates", status_code=status.HTTP_201_CREATED)
async def save_page_template(
    page_id: uuid.UUID, payload: SavePageTemplate, principal: PrincipalDep, session: SessionDep
) -> uuid.UUID:
    template_id = await service.save_page_template(session, principal, page_id, payload)
    await session.commit()
    return template_id


@router.post("/projects/{project_id}/pages/from-template", status_code=status.HTTP_201_CREATED)
async def create_page_from_template(
    payload: CreateFromPageTemplate,
    access: AsProjectEditor,
    principal: PrincipalDep,
    session: SessionDep,
) -> PageOut:
    page = await service.create_from_page_template(session, principal, access, payload)
    await session.commit()
    return await pages.page_out(session, principal, page.id)


@router.patch(
    "/page-templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def update_page_template(
    template_id: uuid.UUID,
    payload: UpdatePageTemplate,
    principal: PrincipalDep,
    session: SessionDep,
) -> None:
    """Rename or describe a saved template (who made it, or an admin of its project)."""
    await service.update_page_template(session, principal, template_id, payload)
    await session.commit()


@router.delete(
    "/page-templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def delete_page_template(
    template_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Delete a saved template for good. The pages made from it stay."""
    await service.delete_page_template(session, principal, template_id)
    await session.commit()
