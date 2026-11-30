"""Page template gallery and single-transaction creation."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.pages import service as pages
from syna.pages.schemas import PageOut
from syna.pages.template_catalog import Language
from syna.permissions import (
    ProjectAccess,
    WorkspaceAccess,
    require_project_role,
    require_workspace_role,
)
from syna.templates import project_catalog, service
from syna.templates.service import CreateFromPageTemplate, PageTemplateOut, SavePageTemplate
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
    access: AsWorkspaceMember, language: Language = "en"
) -> list[project_catalog.ProjectTemplateOut]:
    """Built-in project templates: the pages and the database a new project can start with."""
    return project_catalog.catalog(language)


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
