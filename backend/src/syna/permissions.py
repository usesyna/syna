"""Access control: the single enforcement point.

Every endpoint, search, chat retrieval and MCP tool decides what a caller can
reach through this module. Never re-implement these rules elsewhere: build on
the functions below.

The model
---------
A :class:`Principal` (from ``syna.auth.principal``) is the authenticated caller.
Its *access scope* is the set of rows ``(workspace_id, project_id, role,
clearance_rank)``, one per project it can reach:

* only active memberships of active accounts count: a suspended member or a
  deactivated user has an empty scope;
* a project with visibility ``workspace`` is reachable by every member of its
  workspace; a ``private`` project only by its explicit members and by the
  workspace owners and admins;
* ``role`` is the workspace role, replaced by the project membership role when
  one is set. Workspace owners and admins keep their workspace role everywhere;
* ``clearance_rank`` is the member's clearance; owners get
  :data:`UNLIMITED_CLEARANCE`;
* a token can narrow the scope of its owner, never widen it: to one workspace,
  to some projects, to a maximum level (``clearance_rank`` is capped). A
  read-only token yields the role ``viewer`` everywhere, so any check that
  requires more than reading fails for it without further code. A token limited
  to some projects is a ``viewer`` at workspace level;
* being an instance admin gives nothing here: content is reached only through
  workspace membership;
* a workspace that requires two-step verification is out of the scope of a
  credential that does not satisfy it (``Principal.two_step_verified``). The
  checks below answer 403 ``workspace.two_step_required`` instead of 404 when
  that is the only reason, so the interface can ask the person to set it up;
* a ``guest`` membership reaches no project at all, and is left out of the
  workspace scope unless a caller asks for guests (``guests=True``, or the
  minimum role ``Role.GUEST`` in the checks and dependencies). A route that
  does not ask for them therefore answers 404 to a guest, whatever it does.
  Guests read the conversations they were added to: ``syna.messaging.access``
  asks for them explicitly (:func:`guest_scope`, :func:`guests_with_access`).
  An account that is only a guest (:func:`is_guest_only`) is refused with 403
  ``permission.guest_not_allowed`` on every authenticated route except the ones
  open to guests (``syna.auth.principal.allow_guests``): authentication and
  their own account, the conversations, the notifications and the instance
  description.

A content row is visible when its project is in the scope, its ``level_rank <=
clearance_rank`` and every registered scope policy agrees.

A content row can also carry an *audience* (``syna.audiences``): the
participants of a private channel or of a direct conversation. Such a row is
visible, on top of the checks above, only to the members of its audience. No
role gives access to it: not workspace owner or admin, not instance admin. A
token reaches it only when it was created with ``include_conversations``
(:func:`reaches_conversations`: without it a token receives no conversation
text at all), and the audience of a direct conversation only when the token is
also limited neither to some projects nor by a level: :func:`audiences_reached`
is the one place where this is decided.

Public API
----------
SQL constructs (compose them into your own queries):

* :func:`access_scope`: ``SELECT workspace_id, project_id, role,
  clearance_rank``, optionally narrowed to one workspace or project.
* :func:`access_scope_cte`: the same as a CTE to join content tables against.
* :func:`content_visible`: the join condition between a content table and the
  scope: the base project and level check AND-ed with the scope policies that
  extensions registered. Typical use::

      scope = access_scope_cte(principal, workspace_id=workspace_id)
      visible = content_visible(principal, scope, Page.project_id, Page.level_rank)
      stmt = select(Page).join(scope, visible)

* :func:`content_visible_in`: the same check as a predicate, for content that is all in one
  project (the rows of a database): the scope is read once, not for every row.
* :func:`audience_visible`: the audience check alone, for content tables that
  have an ``audience_id`` column. AND it with :func:`content_visible`, or pass
  the column and let it do so::

      visible = content_visible(
          principal, scope, Message.project_id, Message.level_rank,
          audience_id=Message.audience_id,
      )

* :func:`workspace_scope`: ``SELECT workspace_id, role, clearance_rank``: the
  workspaces of the principal, for workspace-level checks.
* :func:`guest_scope`: ``SELECT workspace_id, clearance_rank``: the workspaces
  where the principal is a guest.
* :func:`workspace_access_overview`: ``SELECT user_id, project_id, role,
  clearance_rank`` for every member of a workspace: who reaches what, computed
  by the same rules.

Lookups (return ``None`` or an empty list when there is no access):

* :func:`list_workspace_access`, :func:`get_workspace_access`
* :func:`list_project_access`, :func:`get_project_access`
* :func:`is_instance_admin`
* :func:`workspaces_requiring_two_step`: the workspaces left out of the scope
  only because the credential does not satisfy their two-step requirement.

Reverse lookups (who reaches something, to fan an event out to the people
connected right now; they answer for people signed in with a browser session):

* :func:`members_with_access`: which of some users have access to a workspace
  (guests only when asked).
* :func:`readers_of`: which of some users see content of a project at a level,
  scope policies included. Never guests: they see no project content. The
  readers of a conversation (``syna.messaging.access.readers``) add the guests
  who are in it; a principal built for a guest has an empty access scope, so
  whatever is computed as "what every reader can access" is empty for them.
* :func:`limited_reach`: what the people limited to some projects reach.
* :func:`guests_with_access`: which of some users are guests of a workspace with
  a clearance up to a level.
* :func:`requires_two_step`: whether a workspace is out of the scope of
  credentials that do not satisfy two-step verification. The lookups above do
  not know the credential: whoever delivers to a session checks this as well.

Checks (raise ``HTTPException``, as ``syna.errors.ApiError`` with a code: 404
when the target is not reachable, so its existence is not revealed, 403 when the
role or clearance is insufficient):

* :func:`require_workspace_access`, :func:`require_project_access`: return the
  :class:`WorkspaceAccess` / :class:`ProjectAccess` of the caller.
* :func:`ensure_role`: the access object carries at least the given role.
* :func:`ensure_can_assign_level`: nobody assigns a level above their clearance.
* :func:`ensure_browser_session`: granting a privilege or weakening a protection
  (an admin or owner role, a higher clearance, a wider setting) needs a browser
  session, never a personal access token; the command line stays the recovery path.
* :func:`ensure_can_grant`: only owners grant the owner and admin roles; nobody grants a
  clearance above their own (the owner role counts as unlimited clearance).
* :func:`ensure_can_modify_member`: only owners modify or remove owners.
* :func:`ensure_duty`: they are an admin, or have this part of the administration (``Duty``).
  :func:`has_duty`, this and :func:`require_duty` are the only ways to ask, and a duty gives
  nothing else.
* :func:`ensure_may`: the settings of the workspace let them do this (``Action``). It never
  opens content: it is asked on top of the check of what they reach. In SQL, :func:`may`.
  A token stops reaching a workspace that no longer lets its person connect applications.
* :func:`ensure_can_create_workspace`: the instance setting ``workspace_creation``.

FastAPI dependencies:

* :func:`require_workspace_role`: for routes with a ``workspace_id`` path parameter.
* :func:`require_project_role`: for routes with a ``project_id`` path parameter.

* :func:`require_duty`: for the routes of a part of the administration.

* :func:`require_may`: for those that create what the settings leave to some (``Action``).

  The first two take the minimum role and resolve to the caller's access object::

      @router.post("/projects/{project_id}/pages")
      async def create_page(
          access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))], ...
      ):
          ensure_can_assign_level(access, payload.level_rank)

* :func:`require_instance_admin`: operator endpoints; needs a browser session.

Extension seam:

* :data:`ScopePolicy`: ``(ContentTarget) -> SQL predicate | None``, registered
  with ``syna.extensions.registry.add_scope_policy``. A policy can only narrow
  what the base check allows.
"""

import dataclasses
import uuid
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from fastapi import status
from sqlalchemy import (
    CTE,
    ColumnElement,
    Row,
    ScalarSelect,
    Select,
    String,
    and_,
    case,
    cast,
    exists,
    false,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna.audiences.models import Audience, AudienceMember
from syna.auth.models import User
from syna.auth.principal import Principal, PrincipalDep, SessionPrincipalDep, is_guest_only
from syna.db import SessionDep, matches_ids
from syna.errors import ApiError, declares
from syna.extensions import registry
from syna.instance import settings as instance_settings
from syna.workspaces.models import (
    Action,
    Duty,
    GroupMember,
    MembershipStatus,
    Project,
    ProjectMember,
    ProjectVisibility,
    Role,
    Workspace,
    WorkspaceKind,
    WorkspaceMember,
)

__all__ = [
    "HAS_ACCESS",
    "UNLIMITED_CLEARANCE",
    "Action",
    "ContentTarget",
    "Duty",
    "Principal",
    "ProjectAccess",
    "Role",
    "ScopePolicy",
    "WorkspaceAccess",
    "access_scope",
    "access_scope_cte",
    "audience_visible",
    "audiences_reached",
    "content_visible",
    "content_visible_in",
    "ensure_browser_session",
    "ensure_can_assign_level",
    "ensure_can_create_workspace",
    "ensure_can_grant",
    "ensure_can_modify_member",
    "ensure_duty",
    "ensure_may",
    "ensure_role",
    "get_project_access",
    "get_workspace_access",
    "guest_scope",
    "guests_with_access",
    "has_duty",
    "is_guest_only",
    "is_instance_admin",
    "limited_reach",
    "list_project_access",
    "list_workspace_access",
    "lock_readers",
    "may",
    "members_with_access",
    "private_project_grant",
    "reaches_conversations",
    "readers_of",
    "readership",
    "require_duty",
    "require_instance_admin",
    "require_may",
    "require_project_access",
    "require_project_role",
    "require_workspace_access",
    "require_workspace_role",
    "requires_two_step",
    "workspace_access_overview",
    "workspace_members_with_access",
    "workspace_scope",
    "workspaces_requiring_two_step",
]

# Clearance of workspace owners: the largest value of the integer rank columns.
UNLIMITED_CLEARANCE = 2**31 - 1


@dataclass(frozen=True, slots=True)
class WorkspaceAccess:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    role: Role
    clearance_rank: int
    # What the person administers without being an admin: asked with :func:`has_duty`. A token
    # carries none.
    duties: frozenset[Duty] = field(default_factory=frozenset)


@dataclass(frozen=True, slots=True)
class ProjectAccess:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    role: Role
    clearance_rank: int


@dataclass(frozen=True, slots=True)
class ContentTarget:
    """What a scope policy is asked about: a content table joined to the scope of a principal."""

    principal: Principal
    scope: CTE
    project_id: ColumnElement[uuid.UUID]
    level_rank: ColumnElement[int]
    # Set when the content table restricts rows to an audience.
    audience_id: ColumnElement[uuid.UUID | None] | None = None


ScopePolicy = Callable[[ContentTarget], ColumnElement[bool] | None]


# --- SQL constructs ---------------------------------------------------------

_IS_MANAGER = WorkspaceMember.role.in_((Role.OWNER, Role.ADMIN))
_PROJECT_ROLE = case(
    (_IS_MANAGER, WorkspaceMember.role),
    else_=func.coalesce(ProjectMember.role, WorkspaceMember.role),
)
_CLEARANCE = case(
    (WorkspaceMember.role == Role.OWNER, UNLIMITED_CLEARANCE),
    else_=WorkspaceMember.clearance_rank,
)


def _counts(valid_until: ColumnElement[datetime | None]) -> ColumnElement[bool]:
    """Whether what a membership says still counts (``syna.workspaces.access``)."""
    return or_(valid_until.is_(None), valid_until > func.statement_timestamp())


_ended = aliased(ProjectMember)
# Someone limited to some projects, one of which came to its end, may still find in the others
# what was written from it: they reach nothing until that is worked out
# (``access.end``). Who reaches every open project finds nothing of the kind.
_WORKED_OUT = or_(
    WorkspaceMember.all_projects,
    _IS_MANAGER,
    ~exists()
    .where(
        _ended.workspace_id == WorkspaceMember.workspace_id,
        _ended.user_id == WorkspaceMember.user_id,
        _ended.valid_until <= func.statement_timestamp(),
    )
    .correlate(WorkspaceMember),
)

# A membership gives access only while it is active, its account is active and it counts: the
# condition for whoever reads ``workspace_members`` directly.
HAS_ACCESS = and_(
    WorkspaceMember.status == MembershipStatus.ACTIVE,
    _counts(WorkspaceMember.valid_until),
    _WORKED_OUT,
    WorkspaceMember.user_id.in_(select(User.id).where(User.is_active)),
)
_NOT_GUEST = WorkspaceMember.role != Role.GUEST


def active_workspace(workspace_id: ColumnElement[uuid.UUID]) -> ColumnElement[bool]:
    return workspace_id.in_(select(Workspace.id).where(Workspace.trashed_at.is_(None)))


def active_project(project_id: ColumnElement[uuid.UUID]) -> ColumnElement[bool]:
    return project_id.in_(
        select(Project.id).where(
            Project.trashed_at.is_(None), active_workspace(Project.workspace_id)
        )
    )


def active_tenancy(
    workspace_id: ColumnElement[uuid.UUID], project_id: ColumnElement[uuid.UUID]
) -> ColumnElement[bool]:
    return active_workspace(workspace_id) & (project_id.is_(None) | active_project(project_id))


async def lock_active_tenancy(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    *,
    write_project: bool = False,
) -> bool:
    """Keep a background state change ordered with trash and restore."""
    workspace = (
        await session.execute(
            select(Workspace.trashed_at)
            .where(Workspace.id == workspace_id)
            .with_for_update(read=True)
        )
    ).one_or_none()
    if workspace is None or workspace.trashed_at is not None:
        return False
    if project_id is None:
        return True
    project = (
        await session.execute(
            select(Project.trashed_at)
            .where(Project.id == project_id, Project.workspace_id == workspace_id)
            .with_for_update(read=not write_project, key_share=write_project)
        )
    ).one_or_none()
    return project is not None and project.trashed_at is None


async def lock_membership(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, *, write: bool = False
) -> None:
    """Keep the actor's account and grants stable for a fresh access check.

    Project membership writes also take a write lock on the workspace membership.
    """
    await session.execute(
        select(User.id).where(User.id == principal.user_id).with_for_update(read=True)
    )
    await session.execute(
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == principal.user_id,
        )
        .with_for_update(read=not write, key_share=write)
    )


async def lock_readers(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Keep who reads the workspace as it is until the transaction ends, for a write that
    must not gain readers: the accounts that are off, then the memberships. What changes a
    person's access locks theirs first; who joins waits for the lock of the workspace, which
    the caller holds."""
    people = select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
    await session.execute(
        select(User.id)
        .where(User.id.in_(people), User.is_active.is_(False))
        .order_by(User.id)
        .with_for_update(read=True)
    )
    await session.execute(
        select(WorkspaceMember.id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.id)
        .with_for_update(read=True)
    )


def private_project_grant() -> ColumnElement[bool]:
    """Whether the joined memberships grant project access even when the project is private."""
    return or_(_IS_MANAGER, ProjectMember.id.is_not(None))


def readership() -> ColumnElement[ProjectVisibility]:
    """The visibility of the joined ``Project`` for what its content may be used for elsewhere.

    A project open to the workspace counts as private while someone limited to some projects
    does not reach it: "everyone in the workspace may read it" is not true then.
    """
    member, grant, person = aliased(WorkspaceMember), aliased(ProjectMember), aliased(User)
    left_out = (
        select(member.id)
        .join(person, person.id == member.user_id)
        .where(
            member.workspace_id == Project.workspace_id,
            ~member.all_projects,
            member.role.not_in((Role.OWNER, Role.ADMIN, Role.GUEST)),
            member.status == MembershipStatus.ACTIVE,
            person.is_active,
            ~select(grant.id)
            .where(
                grant.project_id == Project.id,
                grant.user_id == member.user_id,
                _counts(grant.valid_until),
            )
            .correlate(Project, member)
            .exists(),
        )
        .correlate(Project)
        .exists()
    )
    return case(
        (left_out, literal(ProjectVisibility.PRIVATE, type_=Project.visibility.type)),
        else_=Project.visibility,
    )


def _reachable_projects(stmt: Select, *, include_trashed_projects: bool = False) -> Select:
    """Join every membership that gives access to the projects it reaches."""
    stmt = (
        stmt.select_from(WorkspaceMember)
        .join(Project, Project.workspace_id == WorkspaceMember.workspace_id)
        .outerjoin(
            ProjectMember,
            and_(
                ProjectMember.project_id == Project.id,
                ProjectMember.user_id == WorkspaceMember.user_id,
            ),
        )
        .where(
            HAS_ACCESS,
            active_workspace(Project.workspace_id),
            # A guest reaches no project, whatever the project memberships say.
            _NOT_GUEST,
            or_(_IS_MANAGER, _counts(ProjectMember.valid_until)),
            or_(
                and_(
                    Project.visibility == ProjectVisibility.WORKSPACE,
                    WorkspaceMember.all_projects,
                ),
                private_project_grant(),
            ),
        )
    )
    if not include_trashed_projects:
        stmt = stmt.where(Project.trashed_at.is_(None))
    return stmt


# Workspaces whose setting ``require_two_step`` is on.
_REQUIRING_TWO_STEP = select(Workspace.id).where(
    Workspace.settings["require_two_step"].as_boolean()
)


# --- What a workspace lets people do ----------------------------------------

type WhoMay = Literal["off", "admins", "editors", "managers", "everyone", "groups"]

_ROLE_ORDER = {role.value: role.order for role in Role}
_NOBODY = max(_ROLE_ORDER.values()) + 1

# Of each action: who may do it where the settings of the workspace do not say, and the role
# it takes, where the action happens, also of those the settings let do it.
_ACTIONS: dict[Action, tuple[WhoMay, Role]] = {
    Action.CREATE_PROJECTS: ("admins", Role.EDITOR),
    Action.PUBLISH: ("off", Role.EDITOR),
    Action.EXPORT: ("everyone", Role.GUEST),
    Action.GUESTS: ("admins", Role.VIEWER),
    Action.PERSONAL_SOURCES: ("editors", Role.EDITOR),
    Action.CONNECT_APPS: ("everyone", Role.GUEST),
    Action.CREATE_AGENTS: ("admins", Role.EDITOR),
}
# Never done by who is from outside the company.
_INTERNAL_ONLY = frozenset({Action.CREATE_PROJECTS, Action.CREATE_AGENTS})


def who_may(action: Action, kind: WorkspaceKind) -> WhoMay:
    """Who may do it in a workspace whose settings do not say."""
    if action is Action.PUBLISH and kind is WorkspaceKind.PERSONAL:
        return "editors"
    return _ACTIONS[action][0]


def role_needed(
    action: Action,
    workspace_id: ColumnElement[uuid.UUID] | uuid.UUID,
    user_id: ColumnElement[uuid.UUID] | uuid.UUID,
    *,
    kept: bool = False,
) -> ColumnElement[int]:
    """The order of the role the person needs for the action now, where they do it; above any
    role when nobody may. ``kept``: for what they made already, which an admin may have left
    going when the workspace stopped letting them do it (``WorkspaceSettings.kept``)."""
    if isinstance(user_id, uuid.UUID):
        user_id = literal(user_id)
    base = _ACTIONS[action][1].order
    # Its own, whatever the statement around it reads.
    workspace = aliased(Workspace)
    settings = workspace.settings
    default = case(
        (workspace.kind == WorkspaceKind.PERSONAL, who_may(action, WorkspaceKind.PERSONAL)),
        else_=who_may(action, WorkspaceKind.COMPANY),
    )
    who = func.coalesce(settings[action.value].as_string(), default)
    person = aliased(WorkspaceMember)
    place = aliased(GroupMember)

    def listed(name: str, value: ColumnElement[str]) -> ColumnElement[bool]:
        return func.coalesce(func.jsonb_exists(settings[(name, action.value)], value), false())

    in_a_group = (
        select(place.id)
        .where(
            place.workspace_id == workspace.id,
            place.user_id == user_id,
            _counts(place.ends_at),
            listed("allowed_groups", cast(place.group_id, String)),
        )
        .correlate_except(place)
        .exists()
    )
    external = false()
    if action in _INTERNAL_ONLY:
        external = (
            select(person.id)
            .where(person.workspace_id == workspace.id, person.user_id == user_id)
            .where(person.is_external)
            .correlate_except(person)
            .exists()
        )
    cases: list[tuple[ColumnElement[bool], int]] = []
    if kept:
        cases.append((and_(~external, listed("kept", cast(user_id, String))), base))
    cases += [(who == "off", _NOBODY), (external, Role.ADMIN.order)]
    cases += [
        (who == "editors", max(base, Role.EDITOR.order)),
        (who.in_(("everyone", "managers")), base),
        (and_(who == "groups", in_a_group), base),
    ]
    return (
        select(case(*cases, else_=Role.ADMIN.order))
        .where(workspace.id == workspace_id)
        .correlate_except(workspace)
        .scalar_subquery()
    )


def may(
    action: Action,
    workspace_id: ColumnElement[uuid.UUID] | uuid.UUID,
    user_id: ColumnElement[uuid.UUID] | uuid.UUID,
    role: ColumnElement[Role],
    *,
    kept: bool = False,
) -> ColumnElement[bool]:
    """Whether a person with this role, where the action happens, may do it now."""
    order = case(_ROLE_ORDER, value=cast(role, String), else_=Role.GUEST.order)
    return order >= role_needed(action, workspace_id, user_id, kept=kept)


async def is_allowed(
    session: AsyncSession,
    access: "WorkspaceAccess | ProjectAccess",
    action: Action,
    *,
    kept: bool = False,
) -> bool:
    """Whether the settings of the workspace let them do it, with the role they have where
    they do it: that of the project for what happens in a project. Content leaves as files
    with the role they have in the workspace."""
    role = access.role
    if action is Action.EXPORT and isinstance(access, ProjectAccess):
        role = await session.scalar(
            select(WorkspaceMember.role).where(
                WorkspaceMember.workspace_id == access.workspace_id,
                WorkspaceMember.user_id == access.user_id,
            )
        )
    needed = await session.scalar(
        select(role_needed(action, access.workspace_id, access.user_id, kept=kept))
    )
    return needed is not None and role is not None and role.order >= needed


async def ensure_may(
    session: AsyncSession, access: "WorkspaceAccess | ProjectAccess", action: Action
) -> None:
    if not await is_allowed(session, access, action):
        raise await not_allowed(session, access.workspace_id, action)


async def not_allowed(session: AsyncSession, workspace_id: uuid.UUID, action: Action) -> ApiError:
    """Says who may, so the interface can explain what is off."""
    workspace = await session.get_one(Workspace, workspace_id)
    who = workspace.settings.get(action.value) or who_may(action, workspace.kind)
    return _forbidden(
        "permission.not_allowed_here",
        "This workspace does not let you do this",
        action=action.value,
        who=who,
        workspace_id=workspace_id,
    )


def _memberships(principal: Principal, workspace_id: uuid.UUID | None) -> list[ColumnElement[bool]]:
    """Workspace memberships the credential may use."""
    conditions = [WorkspaceMember.user_id == principal.user_id]
    if not principal.two_step_verified:
        conditions.append(WorkspaceMember.workspace_id.not_in(_REQUIRING_TWO_STEP))
    if _is_app(principal):
        conditions.append(
            may(
                Action.CONNECT_APPS,
                WorkspaceMember.workspace_id,
                principal.user_id,
                WorkspaceMember.role,
            )
        )
    if principal.workspace_id is not None:
        conditions.append(WorkspaceMember.workspace_id == principal.workspace_id)
    if workspace_id is not None:
        conditions.append(WorkspaceMember.workspace_id == workspace_id)
    return conditions


def _is_app(principal: Principal) -> bool:
    """Whether the credential was given by a person to something that works for them: not a run
    of an agent of the workspace, nor a bot its admins installed."""
    return (
        principal.token_id is not None
        and principal.agent_account_id is None
        and not principal.is_bot
    )


def _role(role: ColumnElement[Role], *, viewer: bool) -> ColumnElement[Role]:
    if viewer:
        # A guest stays a guest: the role ``viewer`` would let them past every check.
        return case(
            (
                WorkspaceMember.role == Role.GUEST,
                literal(Role.GUEST, type_=WorkspaceMember.role.type),
            ),
            else_=literal(Role.VIEWER, type_=WorkspaceMember.role.type),
        )
    return role


def _clearance(principal: Principal) -> ColumnElement[int]:
    if principal.max_level_rank is not None:
        return func.least(_CLEARANCE, principal.max_level_rank)
    return _CLEARANCE


def workspace_scope(
    principal: Principal, *, workspace_id: uuid.UUID | None = None, guests: bool = False
) -> Select:
    """``SELECT workspace_id, role, clearance_rank`` for the principal's workspaces.

    The workspaces where the principal is a guest are left out unless ``guests``.
    """
    limited_to_projects = principal.project_ids is not None
    stmt = select(
        WorkspaceMember.workspace_id,
        _role(WorkspaceMember.role, viewer=principal.read_only or limited_to_projects).label(
            "role"
        ),
        _clearance(principal).label("clearance_rank"),
    ).where(
        HAS_ACCESS,
        active_workspace(WorkspaceMember.workspace_id),
        *_memberships(principal, workspace_id),
    )
    if not guests:
        stmt = stmt.where(_NOT_GUEST)
    if limited_to_projects:
        # Only the workspaces in which the token still reaches one of its projects.
        reachable = access_scope(principal).subquery()
        stmt = stmt.where(WorkspaceMember.workspace_id.in_(select(reachable.c.workspace_id)))
    return stmt


def guest_scope(principal: Principal, *, workspace_id: uuid.UUID | None = None) -> Select:
    """``SELECT workspace_id, clearance_rank`` for the workspaces where the principal is a
    guest. A token limited to projects reaches none of them."""
    stmt = select(
        WorkspaceMember.workspace_id, _clearance(principal).label("clearance_rank")
    ).where(
        HAS_ACCESS,
        active_workspace(WorkspaceMember.workspace_id),
        WorkspaceMember.role == Role.GUEST,
        *_memberships(principal, workspace_id),
    )
    if principal.project_ids is not None:
        stmt = stmt.where(literal(False))
    return stmt


def access_scope(
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    include_trashed_projects: bool = False,
) -> Select:
    """``SELECT workspace_id, project_id, role, clearance_rank``: one row per reachable project."""
    stmt = _reachable_projects(
        select(
            WorkspaceMember.workspace_id,
            Project.id.label("project_id"),
            _role(_PROJECT_ROLE, viewer=principal.read_only).label("role"),
            _clearance(principal).label("clearance_rank"),
        ),
        include_trashed_projects=include_trashed_projects,
    ).where(*_memberships(principal, workspace_id))
    if principal.project_ids is not None:
        stmt = stmt.where(Project.id.in_(principal.project_ids))
    if project_id is not None:
        stmt = stmt.where(Project.id == project_id)
    return stmt


def access_scope_cte(
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> CTE:
    """An independent scope that can be composed with other domains in one query."""
    return access_scope(principal, workspace_id=workspace_id, project_id=project_id).cte()


def owned_workspaces(principal: Principal) -> Select:
    """Owner memberships usable by the browser session, including trashed workspaces."""
    ensure_browser_session(principal)
    return select(WorkspaceMember.workspace_id).where(
        HAS_ACCESS, WorkspaceMember.role == Role.OWNER, *_memberships(principal, None)
    )


def managed_trashed_projects(principal: Principal) -> Select:
    """Projects this browser session can restore while their workspace is active."""
    return select(Project.id).where(
        Project.workspace_id.in_(owned_workspaces(principal)),
        active_workspace(Project.workspace_id),
        Project.trashed_at.is_not(None),
    )


def reaches_conversations(principal: Principal) -> bool:
    """Whether the credential receives what people write to each other at all.

    A browser session does. A personal access token only when it was created
    with ``include_conversations``: without it, it gets no conversation, no
    notification about one, nothing restricted to an audience and nothing a
    conversation contributes to the memory, public channels included
    (``syna.memory.access.reachable``).
    """
    return principal.token_id is None or principal.include_conversations


def audiences_reached(principal: Principal) -> Select[tuple[uuid.UUID]]:
    """``SELECT audience_id`` of the audiences whose content the credential reaches.

    A browser session reaches every audience its user is in. Tokens also reach their user's
    page audiences. A token reaches conversation audiences only when
    it :func:`reaches_conversations`, and then not the audiences of direct
    conversations when it is limited to some projects or capped at a level:
    what people write to each other belongs to no project and has no level of
    its own, so no such limit can be said to include it.
    """
    reached = select(AudienceMember.audience_id).where(AudienceMember.user_id == principal.user_id)
    if principal.token_id is None:
        return reached
    if principal.agent_account_id is not None:
        return _audiences_of_agent(principal, reached)
    if not reaches_conversations(principal):
        return reached.join(Audience, Audience.id == AudienceMember.audience_id).where(
            or_(Audience.page_owner_id.is_not(None), Audience.row_id.is_not(None))
        )
    if principal.project_ids is not None or principal.max_level_rank is not None:
        reached = reached.join(Audience, Audience.id == AudienceMember.audience_id).where(
            ~Audience.direct
        )
    return reached


def _audiences_of_agent(
    principal: Principal, reached: Select[tuple[uuid.UUID]]
) -> Select[tuple[uuid.UUID]]:
    """Of the audiences of the admin behind a run of an agent, those of the conversations
    the agent itself was added to, and which whoever asked for the run is in too: never the
    admin's private pages, restricted rows or other conversations."""
    from syna.messaging.integration_models import Bot, ConversationBot
    from syna.messaging.models import Conversation

    if not reaches_conversations(principal):
        return reached.where(false())
    reached = reached.where(
        AudienceMember.audience_id.in_(
            select(Conversation.audience_id)
            .join(ConversationBot, ConversationBot.conversation_id == Conversation.id)
            .join(Bot, Bot.id == ConversationBot.bot_id)
            .where(
                Bot.user_id == principal.agent_account_id,
                Conversation.audience_id.is_not(None),
            )
        )
    )
    if principal.asked_by_id is not None:
        asker = aliased(AudienceMember)
        reached = reached.where(
            AudienceMember.audience_id.in_(
                select(asker.audience_id).where(asker.user_id == principal.asked_by_id)
            )
        )
    return reached


def audience_visible(
    principal: Principal, audience_id: ColumnElement[uuid.UUID | None]
) -> ColumnElement[bool]:
    """Whether a content row is outside any audience, or the principal reaches its audience.

    A row without an audience is unaffected. A row with one is visible only to
    the members of that audience, whatever their role, and through a token only
    within :func:`audiences_reached`. It never replaces the project and level
    check: AND it with :func:`content_visible`.
    """
    # Asked about one audience, not as a list to look in: PostgreSQL then reads the list once
    # for a scan and looks the member up for a few rows, where a list too long to keep in
    # memory would be read again for every row.
    member = audiences_reached(principal).where(AudienceMember.audience_id == audience_id)
    return or_(audience_id.is_(None), member.correlate_except(AudienceMember, Audience).exists())


def content_visible(
    principal: Principal,
    scope: CTE,
    project_id: ColumnElement[uuid.UUID],
    level_rank: ColumnElement[int],
    *,
    audience_id: ColumnElement[uuid.UUID | None] | None = None,
) -> ColumnElement[bool]:
    """Join condition between a content table and :func:`access_scope_cte`.

    Pass ``audience_id`` when the table has one: :func:`audience_visible` is
    then part of the condition.
    """
    target = ContentTarget(principal, scope, project_id, level_rank, audience_id)
    predicates = [project_id == scope.c.project_id, level_rank <= scope.c.clearance_rank]
    if audience_id is not None:
        predicates.append(audience_visible(principal, audience_id))
    for policy in registry.scope_policies:
        predicate = policy(target)
        if predicate is not None:
            predicates.append(predicate)
    return and_(*predicates)


def clearance_in_project(
    user_id: ColumnElement[uuid.UUID],
    workspace_id: ColumnElement[uuid.UUID],
    project_id: ColumnElement[uuid.UUID],
) -> ColumnElement[int | None]:
    """The clearance with which a person reads the project now, as if they asked for it signed
    in with two-step verification if they have it; NULL when they do not reach it."""
    verified = select(User.id).where(
        or_(User.two_step_enabled_at.is_not(None), User.password_hash.is_(None))
    )
    return (
        _reachable_projects(select(_CLEARANCE))
        .where(
            WorkspaceMember.user_id == user_id,
            WorkspaceMember.workspace_id == workspace_id,
            Project.id == project_id,
            or_(
                WorkspaceMember.workspace_id.not_in(_REQUIRING_TWO_STEP),
                WorkspaceMember.user_id.in_(verified),
            ),
        )
        .correlate_except(WorkspaceMember, Project, ProjectMember)
        .scalar_subquery()
    )


def content_visible_in(
    principal: Principal,
    scope: CTE,
    holder: ScalarSelect[uuid.UUID],
    project_id: ColumnElement[uuid.UUID],
    level_rank: ColumnElement[int],
    *,
    audience_id: ColumnElement[uuid.UUID | None] | None = None,
) -> ColumnElement[bool]:
    """:func:`content_visible` for content known to be all in one project, ``holder``: the rows
    of a database, which a foreign key keeps in its project. A predicate, not a join
    condition: whether the project is reached, and up to which level, is read once for the
    statement, where the join asks the scope about every row."""
    if registry.scope_policies:
        # A policy is written against the join.
        joined = content_visible(principal, scope, project_id, level_rank, audience_id=audience_id)
        return exists(select(1).select_from(scope).where(joined))
    clearance = select(scope.c.clearance_rank).where(scope.c.project_id == holder)
    predicates = [level_rank <= clearance.scalar_subquery()]
    if audience_id is not None:
        predicates.append(audience_visible(principal, audience_id))
    return and_(*predicates)


def limited_reach(workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID] | None = None) -> Select:
    """``SELECT user_id, project_id, clearance_rank`` of the people limited to some projects,
    among ``user_ids`` or all: the only ones who may read a project and not one that is open
    to the workspace. Projects in the trash count, as they come back with their people."""
    stmt = _reachable_projects(
        select(
            WorkspaceMember.user_id,
            Project.id.label("project_id"),
            _CLEARANCE.label("clearance_rank"),
        ),
        include_trashed_projects=True,
    ).where(
        WorkspaceMember.workspace_id == workspace_id, ~WorkspaceMember.all_projects, ~_IS_MANAGER
    )
    return stmt if user_ids is None else stmt.where(matches_ids(WorkspaceMember.user_id, user_ids))


def workspace_access_overview(workspace_id: uuid.UUID) -> Select:
    """``SELECT user_id, project_id, role, clearance_rank`` for every member with access,
    and what they were given in the project itself: ``added`` and ``own_role``."""
    return _reachable_projects(
        select(
            WorkspaceMember.user_id,
            Project.id.label("project_id"),
            _PROJECT_ROLE.label("role"),
            _CLEARANCE.label("clearance_rank"),
            ProjectMember.id.is_not(None).label("added"),
            ProjectMember.role.label("own_role"),
        )
    ).where(WorkspaceMember.workspace_id == workspace_id)


# --- Lookups ----------------------------------------------------------------


async def list_workspace_access(
    session: AsyncSession,
    principal: Principal,
    *,
    guests: bool = False,
    workspace_id: uuid.UUID | None = None,
) -> list[WorkspaceAccess]:
    rows = await session.execute(
        workspace_scope(principal, workspace_id=workspace_id, guests=guests).add_columns(
            WorkspaceMember.duties
        )
    )
    return [_workspace_access(principal, row) for row in rows]


def _workspace_access(principal: Principal, row: Row) -> WorkspaceAccess:
    return WorkspaceAccess(
        principal.user_id,
        row.workspace_id,
        row.role,
        row.clearance_rank,
        frozenset(Duty(duty) for duty in row.duties if principal.token_id is None),
    )


async def get_workspace_access(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, *, guests: bool = False
) -> WorkspaceAccess | None:
    found = await list_workspace_access(
        session, principal, guests=guests, workspace_id=workspace_id
    )
    return found[0] if found else None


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


async def workspaces_requiring_two_step(
    session: AsyncSession, principal: Principal
) -> list[uuid.UUID]:
    """Workspaces out of reach only because the credential does not satisfy their requirement."""
    if principal.two_step_verified:
        return []
    verified = dataclasses.replace(principal, two_step_verified=True)
    reachable = workspace_scope(verified, guests=True).subquery()
    rows = await session.scalars(
        select(reachable.c.workspace_id).where(reachable.c.workspace_id.in_(_REQUIRING_TWO_STEP))
    )
    return list(rows)


async def _explain_held(
    session: AsyncSession,
    principal: Principal,
    *,
    project_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    guests: bool = False,
) -> None:
    """Raise 403 when the target would be reachable once the credential satisfies two-step, or
    if the workspace let the person connect applications."""
    if principal.two_step_verified and not _is_app(principal):
        return
    # As a session of the person with the other limits of the credential.
    verified = dataclasses.replace(principal, two_step_verified=True, token_id=None)
    if project_id is not None:
        access = await get_project_access(session, verified, project_id)
    else:
        assert workspace_id is not None
        access = await get_workspace_access(session, verified, workspace_id, guests=guests)
    if access is not None and _is_app(principal):
        order = case(_ROLE_ORDER, value=cast(WorkspaceMember.role, String))
        connects = await session.scalar(
            select(
                order >= role_needed(Action.CONNECT_APPS, access.workspace_id, principal.user_id)
            ).where(
                WorkspaceMember.workspace_id == access.workspace_id,
                WorkspaceMember.user_id == principal.user_id,
            )
        )
        if not connects:
            raise await not_allowed(session, access.workspace_id, Action.CONNECT_APPS)
    if access is not None and not principal.two_step_verified:
        raise _forbidden(
            "workspace.two_step_required",
            "This workspace requires two-step verification: set it up in your account settings",
            workspace_id=access.workspace_id,
        )


async def is_instance_admin(session: AsyncSession, principal: Principal) -> bool:
    user_id = await session.scalar(
        select(User.id).where(User.id == principal.user_id, User.is_instance_admin, User.is_active)
    )
    return user_id is not None


# --- Reverse lookups --------------------------------------------------------


def workspace_members_with_access(
    workspace_id: uuid.UUID, *, guests: bool = False, verified_users: Select | None = None
) -> Select:
    """``SELECT user_id, role`` for active workspace members with active accounts.

    When supplied, ``verified_users`` limits membership in workspaces that require two-step.
    """
    stmt = select(WorkspaceMember.user_id, WorkspaceMember.role).where(
        HAS_ACCESS, WorkspaceMember.workspace_id == workspace_id
    )
    if verified_users is not None:
        stmt = stmt.where(
            or_(
                WorkspaceMember.workspace_id.not_in(_REQUIRING_TWO_STEP),
                WorkspaceMember.user_id.in_(verified_users),
            )
        )
    return stmt if guests else stmt.where(_NOT_GUEST)


async def members_with_access(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_ids: Collection[uuid.UUID],
    *,
    guests: bool = False,
) -> set[uuid.UUID]:
    """The users among ``user_ids`` whose membership of the workspace gives access.

    Guests are left out unless ``guests``.
    """
    if not user_ids:
        return set()
    stmt = workspace_members_with_access(workspace_id, guests=guests).where(
        active_workspace(WorkspaceMember.workspace_id),
        WorkspaceMember.user_id.in_(user_ids),
    )
    return set(await session.scalars(stmt))


async def guests_with_access(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    level_rank: int,
    user_ids: Collection[uuid.UUID],
) -> set[uuid.UUID]:
    """The users among ``user_ids`` who are guests of the workspace, with access and a
    clearance up to ``level_rank``."""
    if not user_ids:
        return set()
    rows = await session.scalars(
        select(WorkspaceMember.user_id).where(
            HAS_ACCESS,
            active_workspace(WorkspaceMember.workspace_id),
            WorkspaceMember.role == Role.GUEST,
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.clearance_rank >= level_rank,
            WorkspaceMember.user_id.in_(user_ids),
        )
    )
    return set(rows)


async def requires_two_step(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    """Whether the workspace requires two-step verification from every credential."""
    required = await session.scalar(
        select(Workspace.id)
        .where(Workspace.id == workspace_id)
        .where(Workspace.id.in_(_REQUIRING_TWO_STEP))
    )
    return required is not None


async def readers_of(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    level_rank: int,
    user_ids: Collection[uuid.UUID],
    *,
    two_step_verified: bool = False,
) -> set[uuid.UUID]:
    """The users among ``user_ids`` who see content of the project at this level;
    ``two_step_verified`` as they see it signed in with two-step verification."""
    if not user_ids:
        return set()
    if registry.scope_policies:
        # A policy is written against the scope of one principal: ask for each user.
        readers = set()
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=two_step_verified)
            scope = access_scope_cte(principal, project_id=project_id)
            visible = content_visible(principal, scope, literal(project_id), literal(level_rank))
            if await session.scalar(select(scope.c.project_id).where(visible)) is not None:
                readers.add(user_id)
        return readers
    overview = workspace_access_overview(workspace_id).subquery()
    rows = await session.scalars(
        select(overview.c.user_id).where(
            overview.c.project_id == project_id,
            overview.c.clearance_rank >= level_rank,
            overview.c.user_id.in_(user_ids),
        )
    )
    return set(rows)


# --- Checks -----------------------------------------------------------------


def _forbidden(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, code, detail, params=params)


def ensure_role(access: WorkspaceAccess | ProjectAccess, minimum: Role) -> None:
    if not access.role.at_least(minimum):
        raise _forbidden(
            "permission.role_required",
            f"This action requires the {minimum.value} role",
            role=minimum.value,
        )


def has_duty(access: WorkspaceAccess, duty: Duty) -> bool:
    """Whether they look after this part of the administration: every admin does."""
    return access.role.at_least(Role.ADMIN) or duty in access.duties


def ensure_duty(access: WorkspaceAccess, duty: Duty) -> None:
    if not has_duty(access, duty):
        raise _forbidden(
            "permission.duty_required",
            f"This action requires an admin, or the duty: {duty.value}",
            duty=duty.value,
        )


async def require_workspace_access(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
) -> WorkspaceAccess:
    """The caller's access to the workspace. Guests count only with the minimum ``GUEST``."""
    guests = minimum is Role.GUEST
    access = await get_workspace_access(session, principal, workspace_id, guests=guests)
    if access is None:
        await _explain_held(session, principal, workspace_id=workspace_id, guests=guests)
        raise ApiError(status.HTTP_404_NOT_FOUND, "workspace.not_found", "Workspace not found")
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
        await _explain_held(session, principal, project_id=project_id)
        raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
    ensure_role(access, minimum)
    return access


def ensure_can_assign_level(access: WorkspaceAccess | ProjectAccess, level_rank: int) -> None:
    if level_rank > access.clearance_rank:
        raise _forbidden(
            "permission.level_above_clearance",
            "You cannot assign a confidentiality level above your own clearance",
            level_rank=level_rank,
        )


def ensure_browser_session(principal: Principal) -> None:
    """Refuse a personal access token: what grants privileges or weakens protection."""
    if principal.token_id is not None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )


def ensure_can_grant(
    access: WorkspaceAccess, *, role: Role | None = None, clearance_rank: int | None = None
) -> None:
    """Check the role and clearance ``access`` is about to give to another member.

    The owner role carries unlimited clearance, so a token whose level is capped
    cannot grant it either.
    """
    if role is Role.ADMIN and access.role is not Role.OWNER:
        raise _forbidden("permission.owner_only", "Only an owner can grant the admin role")
    if role is Role.OWNER:
        if access.role is not Role.OWNER:
            raise _forbidden("permission.owner_only", "Only an owner can grant the owner role")
        if access.clearance_rank < UNLIMITED_CLEARANCE:
            raise _forbidden(
                "permission.clearance_above_own",
                "You cannot grant the owner role: its clearance is above your own",
            )
    if clearance_rank is not None and clearance_rank > access.clearance_rank:
        raise _forbidden(
            "permission.clearance_above_own",
            "You cannot grant a clearance above your own",
            clearance_rank=clearance_rank,
        )


def ensure_can_modify_member(access: WorkspaceAccess, target_role: Role) -> None:
    if target_role is Role.OWNER and access.role is not Role.OWNER:
        raise _forbidden("permission.owner_only", "Only an owner can modify an owner")


async def ensure_can_create_workspace(session: AsyncSession, principal: Principal) -> None:
    if principal.workspace_id is not None or principal.project_ids is not None:
        raise _forbidden(
            "permission.token_limited",
            "A token limited to a workspace or to projects cannot create workspaces",
        )
    settings = await instance_settings.get_settings(session)
    if settings.workspace_creation == "instance_admins" and not await is_instance_admin(
        session, principal
    ):
        raise _forbidden(
            "workspace.creation_restricted",
            "Only instance admins can create workspaces on this instance",
        )


# --- FastAPI dependencies ---------------------------------------------------


def require_workspace_role(
    minimum: Role = Role.VIEWER,
) -> Callable[..., Awaitable[WorkspaceAccess]]:
    """Dependency for routes with a ``workspace_id`` path parameter.

    Guests pass only with ``Role.GUEST``: every other route answers them 404.
    """

    @declares(403, 404)
    async def dependency(
        workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> WorkspaceAccess:
        return await require_workspace_access(session, principal, workspace_id, minimum)

    dependency.minimum = minimum  # type: ignore[attr-defined]
    return dependency


def require_duty(duty: Duty) -> Callable[..., Awaitable[WorkspaceAccess]]:
    """Dependency for the routes of a part of the administration (``Duty``), with a
    ``workspace_id`` path parameter: admins, and the members who have the duty."""

    @declares(403, 404)
    async def dependency(
        workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> WorkspaceAccess:
        access = await require_workspace_access(session, principal, workspace_id)
        ensure_duty(access, duty)
        return access

    dependency.duty = duty  # type: ignore[attr-defined]
    return dependency


def require_may(action: Action) -> Callable[..., Awaitable[WorkspaceAccess]]:
    """Dependency for the routes of a workspace that need :func:`ensure_may`: who may not is told
    so before anything is said of what they sent."""

    @declares(403, 404)
    async def dependency(
        workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> WorkspaceAccess:
        access = await require_workspace_access(session, principal, workspace_id)
        await ensure_may(session, access, action)
        return access

    return dependency


def require_project_role(minimum: Role = Role.VIEWER) -> Callable[..., Awaitable[ProjectAccess]]:
    """Dependency for routes with a ``project_id`` path parameter."""

    @declares(403, 404)
    async def dependency(
        project_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> ProjectAccess:
        return await require_project_access(session, principal, project_id, minimum)

    dependency.minimum = minimum  # type: ignore[attr-defined]
    return dependency


@declares(403)
async def require_instance_admin(principal: SessionPrincipalDep, session: SessionDep) -> Principal:
    """Dependency for operator endpoints. A token is not enough: it needs a browser session."""
    if not await is_instance_admin(session, principal):
        raise _forbidden(
            "permission.instance_admin_required", "This action requires an instance admin"
        )
    return principal
