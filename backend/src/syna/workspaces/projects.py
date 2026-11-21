"""Projects and their explicit members."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy import func, select

from syna import permissions
from syna.auth.principal import PrincipalDep
from syna.connections.models import ConnectionState
from syna.connections.service import list_connections
from syna.db import SessionDep
from syna.errors import responses
from syna.memory.models import MemoryItem
from syna.memory.router import _review_inbox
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


class DirectoryProject(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    slug: str
    name: str
    is_default: bool
    role: Role
    updated_at: datetime
    review_count: int
    sources_need_attention: bool


@router.get("/me/projects")
async def project_directory(
    principal: PrincipalDep, session: SessionDep, workspace_id: uuid.UUID | None = None
) -> list[DirectoryProject]:
    """Reachable projects, with review and source indicators computed under the caller's access."""
    reviews, _ = _review_inbox(principal, workspace_id, None)
    counts = (
        reviews.with_only_columns(MemoryItem.project_id, func.count().label("count"))
        .group_by(MemoryItem.project_id)
        .subquery()
    )
    scope = permissions.access_scope(principal, workspace_id=workspace_id).subquery()
    projects = (
        select(
            Project.id,
            Project.workspace_id,
            Project.slug,
            Project.name,
            Project.is_default,
            scope.c.role,
            Project.updated_at,
            func.coalesce(counts.c.count, 0).label("review_count"),
        )
        .join_from(Project, scope, scope.c.project_id == Project.id)
        .outerjoin(counts, counts.c.project_id == Project.id)
        .order_by(Project.name, Project.id)
    )
    connections = await list_connections(session, principal, workspace_id=workspace_id)
    now = datetime.now(UTC)
    attention = {
        source.project_id
        for source in connections
        if source.state == ConnectionState.ERROR
        or (
            source.state == ConnectionState.ACTIVE
            and source.consecutive_failures > 0
            and (source.lease_until is None or source.lease_until <= now)
        )
    }
    return [
        DirectoryProject(**row, sources_need_attention=row["id"] in attention)
        for row in (await session.execute(projects)).mappings()
    ]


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
