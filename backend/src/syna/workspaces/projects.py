"""Projects and their explicit members."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import agent_guides, events, permissions, realtime
from syna.agent_guides import AgentGuideOut, AgentGuideUpdate
from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.connections import service as connections
from syna.connections.models import Connection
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
from syna.templates.projects import apply_project_template
from syna.workspaces import activity, project_merge, service
from syna.workspaces.access import SAME
from syna.workspaces.models import Project, ProjectVisibility, Role, Workspace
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
MayCreate = Annotated[
    WorkspaceAccess, Depends(permissions.require_may(permissions.Action.CREATE_PROJECTS))
]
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
    workspace_project_count: int
    sources_need_attention: bool


@router.get("/me/projects")
async def project_directory(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    search: str = "",
    sort: Literal["project", "workspace", "role", "review", "sources", "updated"] = "project",
    descending: bool = False,
    match_default: bool = False,
    match_workspace: uuid.UUID | None = None,
    review: bool = False,
    attention: bool = False,
    writable: bool = False,
    archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[DirectoryProject]:
    """Reachable projects, with review and source indicators computed under the caller's
    access. The archived ones are listed apart, with ``archived``."""
    reviews, _ = _review_inbox(principal, workspace_id, None, require_evidence=True)
    counts = (
        reviews.with_only_columns(MemoryItem.project_id, func.count().label("count"))
        .group_by(MemoryItem.project_id)
        .subquery()
    )
    scope = permissions.access_scope(principal, workspace_id=workspace_id).subquery()
    editors = [role for role in Role if role.at_least(Role.EDITOR)]
    source_attention = (
        select(1)
        .select_from(Connection)
        .where(connections.needs_attention(principal, scope))
        .correlate(scope)
        .exists()
    )
    projects = (
        select(
            Project.id,
            Project.workspace_id,
            Project.slug,
            Project.name,
            Project.is_default,
            scope.c.role,
            func.count().over(partition_by=Project.workspace_id).label("workspace_project_count"),
            source_attention.label("sources_need_attention"),
            Project.updated_at,
            func.coalesce(counts.c.count, 0).label("review_count"),
        )
        .join_from(Project, scope, scope.c.project_id == Project.id)
        .outerjoin(counts, counts.c.project_id == Project.id)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.archived_at.is_not(None) if archived else Project.archived_at.is_(None))
    )
    if search.strip():
        projects = projects.where(
            or_(
                Project.name.icontains(search.strip(), autoescape=True),
                Workspace.name.icontains(search.strip(), autoescape=True),
                and_(match_default, Project.is_default, Project.name == "General"),
                Project.workspace_id == match_workspace,
            )
        )
    if review:
        projects = projects.where(counts.c.count > 0)
    if attention:
        projects = projects.where(source_attention)
    if writable:
        projects = projects.where(scope.c.role.in_(editors))
    column = {
        "project": func.lower(Project.name),
        "workspace": func.lower(Workspace.name),
        "review": func.coalesce(counts.c.count, 0),
        "sources": source_attention,
        "updated": Project.updated_at,
        "role": scope.c.role,
    }[sort]
    projects = projects.order_by(
        column.desc() if descending else column, func.lower(Project.name), Project.id
    )
    return [
        DirectoryProject(**row)
        for row in (await session.execute(projects.offset(offset).limit(limit))).mappings()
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
    payload: ProjectCreate, access: MayCreate, principal: PrincipalDep, session: SessionDep
) -> ProjectOut:
    """Create a project: who the workspace lets (``create_projects``). Who is not an admin of
    the workspace becomes an admin of the project."""
    project = await service.create_project(
        session,
        access,
        name=payload.name,
        slug=payload.slug,
        visibility=payload.visibility
        or (ProjectVisibility.PRIVATE if payload.template else ProjectVisibility.WORKSPACE),
        default_level_rank=payload.default_level_rank,
        fact_review_mode=payload.fact_review_mode,
        icon=payload.icon,
    )
    if payload.template is not None:
        # The whole project, with its template parts, is created or nothing is.
        project_access = await permissions.require_project_access(
            session, principal, project.id, Role.EDITOR
        )
        await apply_project_template(session, principal, project_access, payload.template)
    await session.commit()
    return service.project_out(
        project, access.role if access.role.at_least(Role.ADMIN) else Role.ADMIN
    )


@router.get("/projects/{project_id}")
async def get_project(access: AsProjectMember, session: SessionDep) -> ProjectOut:
    project = await session.get_one(Project, access.project_id)
    return service.project_out(project, access.role)


@router.get("/projects/{project_id}/merge-into/preview", responses=responses(403, 404, 409))
async def preview_project_merge(
    project_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
    response: Response,
    destination: Annotated[project_merge.ProjectMergeDestination, Query()],
) -> project_merge.ProjectMergePreview:
    """Preview the readable, active content and the access gained in the destination."""
    response.headers["Cache-Control"] = "no-store"
    try:
        preview = await project_merge.merge_project(
            session,
            principal,
            project_id,
            destination.target_project_id,
            target_workspace_id=destination.target_workspace_id,
        )
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) not in {"40P01", "55P03"}:
            raise
        raise project_merge.busy_error() from error
    assert isinstance(preview, project_merge.ProjectMergePreview)
    return preview


@router.post("/projects/{project_id}/merge-into", responses=responses(403, 404, 409))
async def merge_project(
    project_id: uuid.UUID,
    payload: project_merge.ProjectMergeInput,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> project_merge.ProjectMerged:
    """Move the project into an existing or new destination and trash the empty source."""
    try:
        merged = await project_merge.merge_project(
            session,
            principal,
            project_id,
            payload.target_project_id,
            target_workspace_id=payload.target_workspace_id,
            confirm_name=payload.confirm_name,
        )
        assert isinstance(merged, project_merge.ProjectMerged)
        await session.commit()
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) not in {"40P01", "55P03"}:
            raise
        raise project_merge.busy_error() from error
    return merged


@router.get("/projects/{project_id}/activity", responses=responses(404))
async def project_activity(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep, response: Response
) -> activity.ProjectActivity:
    """Count readable pages updated and facts verified over the last seven days."""
    response.headers["Cache-Control"] = "no-store"
    return await activity.summary(session, principal, access.project_id)


@router.get("/projects/{project_id}/activity/{kind}", responses=responses(404))
async def project_activity_items(
    kind: activity.ActivityKind,
    access: AsProjectMember,
    principal: PrincipalDep,
    session: SessionDep,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(description="The previous page's next cursor.")] = None,
) -> activity.ActivityItems:
    """List the readable items behind an activity count, most recent first."""
    response.headers["Cache-Control"] = "no-store"
    return await activity.details(
        session, principal, access.project_id, kind, limit=limit, cursor=cursor
    )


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
        verification_days=payload.verification_days,
        verification_reset_on_edit=payload.verification_reset_on_edit,
        icon=payload.icon,
        icon_set="icon" in payload.model_fields_set,
        page_display=payload.page_display,
        archived=payload.archived,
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


@router.get("/projects/{project_id}/agent-guide")
async def get_project_agent_guide(access: AsProjectMember, session: SessionDep) -> AgentGuideOut:
    """What the admins of the project tell the agents that work in it. Whoever reaches the
    project reads it."""
    project = await session.get_one(Project, access.project_id)
    return await _guide_out(session, project, admin=access.role.at_least(Role.ADMIN))


async def _guide_out(session: AsyncSession, project: Project, *, admin: bool) -> AgentGuideOut:
    """The guide of ``project``; who changed it last only for those who may change it."""
    edited_by = (
        await agent_guides.editor(session, project.agent_guide_edited_by_id) if admin else None
    )
    return agent_guides.guide_out(project.agent_guide, project.agent_guide_edited_at, edited_by)


@router.put("/projects/{project_id}/agent-guide", responses=responses(403, 422))
async def update_project_agent_guide(
    payload: AgentGuideUpdate, access: AsProjectAdmin, principal: PrincipalDep, session: SessionDep
) -> AgentGuideOut:
    """Replace the guide of the project; an empty one removes it. Agents receive it as
    instructions, so only a browser session changes it, never a token."""
    permissions.ensure_browser_session(principal)
    markdown = agent_guides.markdown_of(payload)
    project = await session.get_one(Project, access.project_id, with_for_update=True)
    if markdown != project.agent_guide:
        project.agent_guide = markdown
        project.agent_guide_withdrawn_at = None if markdown else func.now()
        project.agent_guide_edited_at = datetime.now(UTC)
        project.agent_guide_edited_by_id = access.user_id
        await events.emit(
            session,
            "project.change_agent_guide",
            workspace_id=access.workspace_id,
            target_type="project",
            target_id=project.id,
            metadata={"name": project.name},
        )
    await session.commit()
    return await _guide_out(session, project, admin=True)


@router.post("/projects/{project_id}/make-default", status_code=204, responses=responses(403, 404))
async def make_default_project(
    access: AsProjectAdmin, principal: PrincipalDep, session: SessionDep
) -> None:
    permissions.ensure_browser_session(principal)
    await permissions.require_workspace_access(session, principal, access.workspace_id, Role.ADMIN)
    await session.execute(
        select(Workspace.id)
        .where(Workspace.id == access.workspace_id)
        .with_for_update(key_share=True)
    )
    await permissions.require_workspace_access(session, principal, access.workspace_id, Role.ADMIN)
    await permissions.require_project_access(session, principal, access.project_id, Role.ADMIN)
    project = await session.get_one(Project, access.project_id, populate_existing=True)
    if not project.is_default:
        await service.set_default_project(session, project)
        await realtime.publish(
            session, "tenancy.changed", {}, realtime.to_workspace(access.workspace_id)
        )
    await session.commit()


# --- Members ----------------------------------------------------------------


@router.get("/projects/{project_id}/members")
async def list_project_members(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep
) -> list[ProjectMemberOut]:
    """Explicit members of the project. Workspace owners and admins always have access. An
    external person is told of the people they may know, and of their own groups."""
    return await service.list_project_members(session, access.project_id, caller=principal)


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
    member = await service.add_project_member(
        session, access, payload.user_id, payload.role, ends_on=payload.ends_on
    )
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
    """Change the role of who was added to the project, or until when they are in it; a higher
    role, or another last day, needs a browser session."""
    member = await service.update_project_member(
        session,
        access,
        user_id,
        payload.role if "role" in payload.model_fields_set else SAME,
        principal,
        ends_on=payload.ends_on if "ends_on" in payload.model_fields_set else SAME,
    )
    await session.commit()
    return member


@router.delete("/projects/{project_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_project_member(
    user_id: uuid.UUID, access: AsProjectAdmin, session: SessionDep
) -> None:
    await service.remove_project_member(session, access, user_id)
    await session.commit()
