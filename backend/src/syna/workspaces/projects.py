"""Projects and their explicit members."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna import permissions
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.permissions import (
    ProjectAccess,
    WorkspaceAccess,
    require_project_role,
    require_workspace_role,
)
from syna.workspaces import service
from syna.workspaces.models import Project, Role
from syna.workspaces.schemas import (
    ProjectCreate,
    ProjectMemberAdd,
    ProjectMemberOut,
    ProjectMemberUpdate,
    ProjectOut,
    ProjectUpdate,
    ProjectUpdated,
)

router = APIRouter(tags=["projects"])

AsWorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsWorkspaceAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]
AsProjectMember = Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))]
AsProjectAdmin = Annotated[ProjectAccess, Depends(require_project_role(Role.ADMIN))]


@router.get("/workspaces/{workspace_id}/projects")
async def list_projects(
    access: AsWorkspaceMember, principal: PrincipalDep, session: SessionDep
) -> list[ProjectOut]:
    """Projects of the workspace the caller can access."""
    return await service.list_projects(session, principal, access.workspace_id)


@router.post(
    "/workspaces/{workspace_id}/projects",
    status_code=status.HTTP_201_CREATED,
    responses=responses(409),
)
async def create_project(
    payload: ProjectCreate, access: AsWorkspaceAdmin, session: SessionDep
) -> ProjectOut:
    project = await service.create_project(
        session,
        access,
        name=payload.name,
        slug=payload.slug,
        visibility=payload.visibility,
        default_level_rank=payload.default_level_rank,
        fact_review_mode=payload.fact_review_mode,
        icon=payload.icon,
    )
    await session.commit()
    return service.project_out(project, access.role)


@router.get("/projects/{project_id}")
async def get_project(access: AsProjectMember, session: SessionDep) -> ProjectOut:
    project = await session.get_one(Project, access.project_id)
    return service.project_out(project, access.role)


@router.patch("/projects/{project_id}", responses=responses(409))
async def update_project(
    payload: ProjectUpdate, access: AsProjectAdmin, principal: PrincipalDep, session: SessionDep
) -> ProjectUpdated:
    """Change the fields present in the body.

    Changing the visibility from ``private`` to ``workspace`` gives every member
    of the workspace access: preview it with ``dry_run`` (who gains access, by
    role and clearance), then send ``confirm_widening: true``. Without it the
    answer is 409 ``project.widening_confirmation_required`` with the preview in
    ``params.visibility_change``. Narrowing needs no confirmation. Widening needs a
    browser session.
    """
    project, change, applied = await service.update_project(
        session,
        access,
        name=payload.name,
        visibility=payload.visibility,
        default_level_rank=payload.default_level_rank,
        fact_review_mode=payload.fact_review_mode,
        icon=payload.icon,
        icon_set="icon" in payload.model_fields_set,
        page_display=payload.page_display,
        confirm_widening=payload.confirm_widening,
        dry_run=payload.dry_run,
        principal=principal,
    )
    updated = ProjectUpdated(
        **service.project_out(project, access.role).model_dump(),
        applied=applied,
        visibility_change=change,
    )
    if applied:
        await session.commit()
    else:
        await session.rollback()
    return updated


# --- Members ----------------------------------------------------------------


@router.get("/projects/{project_id}/members")
async def list_project_members(
    access: AsProjectMember, session: SessionDep
) -> list[ProjectMemberOut]:
    """Explicit members of the project. Workspace owners and admins always have access."""
    return await service.list_project_members(session, access.project_id)


@router.post(
    "/projects/{project_id}/members", status_code=status.HTTP_201_CREATED, responses=responses(409)
)
async def add_project_member(
    payload: ProjectMemberAdd, access: AsProjectAdmin, principal: PrincipalDep, session: SessionDep
) -> ProjectMemberOut:
    """Add a workspace member to the project, optionally with a role that replaces theirs.

    Needs a browser session: a membership gives access to the project, or a role in it.
    """
    permissions.ensure_browser_session(principal)
    member = await service.add_project_member(session, access, payload.user_id, payload.role)
    await session.commit()
    return member


@router.patch("/projects/{project_id}/members/{user_id}")
async def update_project_member(
    user_id: uuid.UUID,
    payload: ProjectMemberUpdate,
    access: AsProjectAdmin,
    principal: PrincipalDep,
    session: SessionDep,
) -> ProjectMemberOut:
    """Change the role of a project member; a higher role needs a browser session."""
    member = await service.update_project_member(session, access, user_id, payload.role, principal)
    await session.commit()
    return member


@router.delete("/projects/{project_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_project_member(
    user_id: uuid.UUID, access: AsProjectAdmin, session: SessionDep
) -> None:
    await service.remove_project_member(session, access, user_id)
    await session.commit()
