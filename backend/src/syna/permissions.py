"""Access control: the single enforcement point.

Every endpoint, search, chat retrieval and MCP tool decides what a caller can
reach through this module. Never re-implement these rules elsewhere: build on
the functions below.

The model
---------
A :class:`Principal` (from ``syna.auth.principal``) is the authenticated caller.
Its *access scope* is the set of rows ``(workspace_id, project_id, role,
clearance_rank)``, one per project it can reach:

* a project with visibility ``workspace`` is reachable by every member of its
  workspace; a ``private`` project only by its explicit members and by the
  workspace owners and admins;
* ``role`` is the workspace role, replaced by the project membership role when
  one is set. Workspace owners and admins keep their workspace role everywhere;
* ``clearance_rank`` is the member's clearance; owners get
  :data:`UNLIMITED_CLEARANCE`;
* a token scoped to a workspace only yields rows of that workspace;
* a read-only token yields the role ``viewer`` everywhere, so any check that
  requires more than reading fails for it without further code.

A content row is visible when its project is in the scope and its
``level_rank <= clearance_rank``.

Public API
----------
SQL constructs (compose them into your own queries):

* :func:`access_scope`: ``SELECT workspace_id, project_id, role,
  clearance_rank``, optionally narrowed to one workspace or project.
* :func:`access_scope_cte`: the same as a CTE to join content tables against.
* :func:`content_visible`: the join condition between a content table and the
  scope. Typical use::

      scope = access_scope_cte(principal, workspace_id=workspace_id)
      stmt = select(Page).join(scope, content_visible(scope, Page.project_id, Page.level_rank))

* :func:`workspace_scope`: ``SELECT workspace_id, role, clearance_rank``: the
  workspaces of the principal, for workspace-level checks.

Lookups (return ``None`` or an empty list when there is no access):

* :func:`list_workspace_access`, :func:`get_workspace_access`
* :func:`list_project_access`, :func:`get_project_access`

Checks (raise ``HTTPException``: 404 when the target is not reachable, so its
existence is not revealed, 403 when the role or clearance is insufficient):

* :func:`require_workspace_access`, :func:`require_project_access`: return the
  :class:`WorkspaceAccess` / :class:`ProjectAccess` of the caller.
* :func:`ensure_role`: the access object carries at least the given role.
* :func:`ensure_can_assign_level`: nobody assigns a level above their clearance.
* :func:`ensure_can_grant`: only owners grant the owner role; nobody grants a
  clearance above their own.
* :func:`ensure_can_modify_member`: only owners modify or remove owners.

FastAPI dependencies:

* :func:`require_workspace_role`: for routes with a ``workspace_id`` path parameter.
* :func:`require_project_role`: for routes with a ``project_id`` path parameter.

  Both take the minimum role and resolve to the caller's access object::

      @router.post("/projects/{project_id}/pages")
      async def create_page(
          access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))], ...
      ):
          ensure_can_assign_level(access, payload.level_rank)
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import CTE, ColumnElement, Select, and_, case, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import Principal, PrincipalDep
from syna.db import SessionDep
from syna.workspaces.models import Project, ProjectMember, ProjectVisibility, Role, WorkspaceMember

__all__ = [
    "UNLIMITED_CLEARANCE",
    "Principal",
    "ProjectAccess",
    "Role",
    "WorkspaceAccess",
    "access_scope",
    "access_scope_cte",
    "content_visible",
    "ensure_can_assign_level",
    "ensure_can_grant",
    "ensure_can_modify_member",
    "ensure_role",
    "get_project_access",
    "get_workspace_access",
    "list_project_access",
    "list_workspace_access",
    "require_project_access",
    "require_project_role",
    "require_workspace_access",
    "require_workspace_role",
    "workspace_scope",
]

# Clearance of workspace owners: the largest value of the integer rank columns.
UNLIMITED_CLEARANCE = 2**31 - 1

_MANAGER_ROLES = (Role.OWNER, Role.ADMIN)


@dataclass(frozen=True, slots=True)
class WorkspaceAccess:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    role: Role
    clearance_rank: int


@dataclass(frozen=True, slots=True)
class ProjectAccess:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    role: Role
    clearance_rank: int


# --- SQL constructs ---------------------------------------------------------


def _effective_role(principal: Principal, role: ColumnElement[Role]) -> ColumnElement[Role]:
    if principal.read_only:
        return literal(Role.VIEWER, type_=WorkspaceMember.role.type)
    return role


def _effective_clearance() -> ColumnElement[int]:
    return case(
        (WorkspaceMember.role == Role.OWNER, UNLIMITED_CLEARANCE),
        else_=WorkspaceMember.clearance_rank,
    )


def _memberships(principal: Principal, workspace_id: uuid.UUID | None) -> list[ColumnElement[bool]]:
    """Workspace memberships the credential may use."""
    conditions = [WorkspaceMember.user_id == principal.user_id]
    if principal.workspace_id is not None:
        conditions.append(WorkspaceMember.workspace_id == principal.workspace_id)
    if workspace_id is not None:
        conditions.append(WorkspaceMember.workspace_id == workspace_id)
    return conditions


def workspace_scope(principal: Principal, *, workspace_id: uuid.UUID | None = None) -> Select:
    """``SELECT workspace_id, role, clearance_rank`` for the principal's workspaces."""
    return select(
        WorkspaceMember.workspace_id,
        _effective_role(principal, WorkspaceMember.role).label("role"),
        _effective_clearance().label("clearance_rank"),
    ).where(*_memberships(principal, workspace_id))


def access_scope(
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> Select:
    """``SELECT workspace_id, project_id, role, clearance_rank``: one row per reachable project."""
    is_manager = WorkspaceMember.role.in_(_MANAGER_ROLES)
    role = case(
        (is_manager, WorkspaceMember.role),
        else_=func.coalesce(ProjectMember.role, WorkspaceMember.role),
    )
    stmt = (
        select(
            WorkspaceMember.workspace_id,
            Project.id.label("project_id"),
            _effective_role(principal, role).label("role"),
            _effective_clearance().label("clearance_rank"),
        )
        .select_from(WorkspaceMember)
        .join(Project, Project.workspace_id == WorkspaceMember.workspace_id)
        .outerjoin(
            ProjectMember,
            and_(
                ProjectMember.project_id == Project.id,
                ProjectMember.user_id == WorkspaceMember.user_id,
            ),
        )
        .where(
            *_memberships(principal, workspace_id),
            or_(
                Project.visibility == ProjectVisibility.WORKSPACE,
                is_manager,
                ProjectMember.id.is_not(None),
            ),
        )
    )
    if project_id is not None:
        stmt = stmt.where(Project.id == project_id)
    return stmt


def access_scope_cte(
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> CTE:
    """The access scope as a CTE named ``access_scope``, to join content tables against."""
    return access_scope(principal, workspace_id=workspace_id, project_id=project_id).cte(
        "access_scope"
    )


def content_visible(
    scope: CTE, project_id: ColumnElement[uuid.UUID], level_rank: ColumnElement[int]
) -> ColumnElement[bool]:
    """Join condition between a content table and :func:`access_scope_cte`."""
    return and_(project_id == scope.c.project_id, level_rank <= scope.c.clearance_rank)


# --- Lookups ----------------------------------------------------------------


async def list_workspace_access(
    session: AsyncSession, principal: Principal
) -> list[WorkspaceAccess]:
    rows = await session.execute(workspace_scope(principal))
    return [
        WorkspaceAccess(principal.user_id, row.workspace_id, row.role, row.clearance_rank)
        for row in rows
    ]


async def get_workspace_access(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> WorkspaceAccess | None:
    row = (
        await session.execute(workspace_scope(principal, workspace_id=workspace_id))
    ).one_or_none()
    if row is None:
        return None
    return WorkspaceAccess(principal.user_id, row.workspace_id, row.role, row.clearance_rank)


async def list_project_access(
    session: AsyncSession, principal: Principal, *, workspace_id: uuid.UUID | None = None
) -> list[ProjectAccess]:
    rows = await session.execute(access_scope(principal, workspace_id=workspace_id))
    return [
        ProjectAccess(
            principal.user_id, row.workspace_id, row.project_id, row.role, row.clearance_rank
        )
        for row in rows
    ]


async def get_project_access(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> ProjectAccess | None:
    row = (await session.execute(access_scope(principal, project_id=project_id))).one_or_none()
    if row is None:
        return None
    return ProjectAccess(
        principal.user_id, row.workspace_id, row.project_id, row.role, row.clearance_rank
    )


# --- Checks -----------------------------------------------------------------


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, detail)


def ensure_role(access: WorkspaceAccess | ProjectAccess, minimum: Role) -> None:
    if not access.role.at_least(minimum):
        raise _forbidden(f"This action requires the {minimum.value} role")


async def require_workspace_access(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
) -> WorkspaceAccess:
    access = await get_workspace_access(session, principal, workspace_id)
    if access is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    ensure_role(access, minimum)
    return access


async def require_project_access(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
) -> ProjectAccess:
    access = await get_project_access(session, principal, project_id)
    if access is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    ensure_role(access, minimum)
    return access


def ensure_can_assign_level(access: WorkspaceAccess | ProjectAccess, level_rank: int) -> None:
    if level_rank > access.clearance_rank:
        raise _forbidden("You cannot assign a confidentiality level above your own clearance")


def ensure_can_grant(
    access: WorkspaceAccess, *, role: Role | None = None, clearance_rank: int | None = None
) -> None:
    """Check the role and clearance ``access`` is about to give to another member."""
    if role is Role.OWNER and access.role is not Role.OWNER:
        raise _forbidden("Only an owner can grant the owner role")
    if clearance_rank is not None and clearance_rank > access.clearance_rank:
        raise _forbidden("You cannot grant a clearance above your own")


def ensure_can_modify_member(access: WorkspaceAccess, target_role: Role) -> None:
    if target_role is Role.OWNER and access.role is not Role.OWNER:
        raise _forbidden("Only an owner can modify an owner")


# --- FastAPI dependencies ---------------------------------------------------


def require_workspace_role(
    minimum: Role = Role.VIEWER,
) -> Callable[..., Awaitable[WorkspaceAccess]]:
    """Dependency for routes with a ``workspace_id`` path parameter."""

    async def dependency(
        workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> WorkspaceAccess:
        return await require_workspace_access(session, principal, workspace_id, minimum)

    return dependency


def require_project_role(minimum: Role = Role.VIEWER) -> Callable[..., Awaitable[ProjectAccess]]:
    """Dependency for routes with a ``project_id`` path parameter."""

    async def dependency(
        project_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> ProjectAccess:
        return await require_project_access(session, principal, project_id, minimum)

    return dependency
