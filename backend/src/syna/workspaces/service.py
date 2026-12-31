"""Workspaces, members, levels and projects.

Functions add and flush; the caller commits. Access decisions are delegated to
``syna.permissions``; only the rules that depend on stored data (unique names,
the last owner) live here. Every change emits its audit event.
"""

import re
import secrets
import unicodedata
import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from fastapi import status
from sqlalchemy import ColumnElement, Select, and_, delete, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from syna import events, permissions
from syna.audiences.models import AudienceMember
from syna.auth.models import PersonalAccessToken, User
from syna.auth.token_locks import lock_token_owner_for_change, lock_tokens_for_change
from syna.db import matches_ids
from syna.errors import ApiError, raise_on_unique, unique_constraint
from syna.permissions import Principal, ProjectAccess, WorkspaceAccess
from syna.skills.models import Skill
from syna.workspaces import access, ends, people
from syna.workspaces import duties as people_duty
from syna.workspaces.access import SAME, Same
from syna.workspaces.models import (
    Action,
    ConfidentialityLevel,
    Duty,
    FactReviewMode,
    Group,
    GroupMember,
    GroupProject,
    MembershipStatus,
    Project,
    ProjectMember,
    ProjectVisibility,
    Role,
    Workspace,
    WorkspaceKind,
    WorkspaceMember,
)
from syna.workspaces.schemas import (
    AccessGrant,
    AccessGroup,
    AccessMember,
    AccessOverview,
    AccessPlace,
    AccessProject,
    AudienceGain,
    ContentMoveChange,
    MemberOut,
    MemberProject,
    MemberReach,
    ProjectMemberOut,
    ProjectOut,
    ProjectPageDisplay,
    ProjectVisibilityChange,
    Seats,
    WorkspaceOut,
    WorkspacePageDisplay,
)
from syna.workspaces.settings import get_settings

# (name, rank, color)
DEFAULT_LEVELS = (
    ("Public", 0, "#16a34a"),
    ("Internal", 10, "#2563eb"),
    ("Restricted", 20, "#d97706"),
    ("Confidential", 30, "#dc2626"),
)
DEFAULT_PROJECT_NAME = "General"
DEFAULT_PROJECT_LEVEL_RANK = 10

_SLUG_MAX_LENGTH = 63
# Derived slugs taken by concurrent requests before giving up.
_SLUG_ATTEMPTS = 3


def _conflict(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, detail, params=params)


def _not_found(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, code, detail)


def _slug_taken(target: str) -> ApiError:
    return _conflict(f"{target}.slug_taken", "This slug is already in use")


def _level_rank_taken() -> ApiError:
    return _conflict("level.rank_taken", "A level with this rank already exists")


def _level_name_taken() -> ApiError:
    return _conflict("level.name_taken", "A level with this name already exists")


async def lock_workspace_of(session: AsyncSession, content: Select[tuple[uuid.UUID]]) -> bool:
    """Lock ``FOR SHARE`` the active workspace that ``content`` (a select of one workspace id)
    belongs to. Return False when the content is gone or its workspace is inactive.

    The first step of a job that writes the memory items of some content (a mirror), before
    it locks that content: the removal of a workspace locks it ``FOR UPDATE`` before it
    deletes the content and its items, so one waits for the other instead of each holding a
    row the other needs next.
    """
    locked = await session.scalar(
        select(Workspace.id)
        .where(Workspace.id == content.scalar_subquery(), Workspace.trashed_at.is_(None))
        .with_for_update(read=True)
    )
    return locked is not None


def slugify(value: str, fallback: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value.lower()).strip("-")
    return slug[:_SLUG_MAX_LENGTH].strip("-") or fallback


async def _slug_in_use(
    session: AsyncSession,
    column: InstrumentedAttribute[str],
    slug: str,
    *scope: ColumnElement[bool],
) -> bool:
    return await session.scalar(select(column).where(column == slug, *scope).limit(1)) is not None


async def _resolve_slug(
    session: AsyncSession,
    column: InstrumentedAttribute[str],
    *scope: ColumnElement[bool],
    requested: str | None,
    name: str,
    fallback: str,
    target: str,
) -> str:
    """Use the requested slug if it is free, otherwise derive a free one from the name."""
    if requested is not None:
        if await _slug_in_use(session, column, requested, *scope):
            raise _slug_taken(target)
        return requested
    base = slugify(name, fallback)
    slug = base
    while await _slug_in_use(session, column, slug, *scope):
        slug = f"{base[: _SLUG_MAX_LENGTH - 5]}-{secrets.token_hex(2)}"
    return slug


async def _add_with_slug(
    session: AsyncSession,
    row: Workspace | Project,
    column: InstrumentedAttribute[str],
    *scope: ColumnElement[bool],
    requested: str | None,
    name: str,
    fallback: str,
    target: str,
    constraint: str,
) -> None:
    """Insert ``row`` with a free slug.

    A concurrent request can take the slug between the check and the insert: a
    requested slug is then a conflict, a derived one is derived again.
    """
    for attempt in range(_SLUG_ATTEMPTS):
        row.slug = await _resolve_slug(
            session,
            column,
            *scope,
            requested=requested,
            name=name,
            fallback=fallback,
            target=target,
        )
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
            return
        except IntegrityError as exc:
            if unique_constraint(exc) != constraint:
                raise
            if requested is not None:
                raise _slug_taken(target) from exc
            if attempt == _SLUG_ATTEMPTS - 1:
                raise


# --- Workspaces -------------------------------------------------------------


async def create_workspace(
    session: AsyncSession,
    *,
    name: str,
    kind: WorkspaceKind,
    owner_id: uuid.UUID,
    slug: str | None = None,
    time_zone: str | None = None,
) -> Workspace:
    """Create a workspace with the default levels, its owner and the default project."""
    workspace = Workspace(name=name, kind=kind)
    if time_zone:
        workspace.settings = {"time_zone": time_zone}
    await _add_with_slug(
        session,
        workspace,
        Workspace.slug,
        requested=slug,
        name=name,
        fallback="workspace",
        target="workspace",
        constraint="uq_workspaces_slug",
    )
    session.add_all(
        ConfidentialityLevel(workspace_id=workspace.id, name=level, rank=rank, color=color)
        for level, rank, color in DEFAULT_LEVELS
    )
    await session.flush()
    await access.join(
        session,
        workspace.id,
        owner_id,
        role=Role.OWNER,
        clearance_rank=max(rank for _, rank, _ in DEFAULT_LEVELS),
    )
    session.add(
        Project(
            workspace_id=workspace.id,
            name=DEFAULT_PROJECT_NAME,
            slug=slugify(DEFAULT_PROJECT_NAME, "project"),
            visibility=ProjectVisibility.WORKSPACE,
            default_level_rank=DEFAULT_PROJECT_LEVEL_RANK,
            is_default=True,
        )
    )
    await session.flush()
    await events.emit(
        session,
        "workspace.create",
        workspace_id=workspace.id,
        actor_user_id=owner_id,
        target_type="workspace",
        target_id=workspace.id,
        metadata={"name": name, "kind": kind},
    )
    return workspace


async def list_workspaces(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None = None
) -> list[WorkspaceOut]:
    """The caller's workspaces, or this one, the ones where they are a guest included."""
    found = {
        entry.workspace_id: entry
        for entry in await permissions.list_workspace_access(
            session, principal, guests=True, workspace_id=workspace_id
        )
    }
    actions = list(Action)
    rows = await session.execute(
        select(
            Workspace,
            *(
                permissions.role_needed(action, Workspace.id, principal.user_id)
                for action in actions
            ),
        )
        .where(matches_ids(Workspace.id, found.keys()))
        .order_by(Workspace.created_at, Workspace.id)
    )
    return [
        _workspace_out(
            workspace, found[workspace.id], dict(zip(actions, map(_role_of, needed), strict=True))
        )
        for workspace, *needed in rows
    ]


async def read_workspace(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> WorkspaceOut:
    """One the caller was found to be in."""
    [found] = await list_workspaces(session, principal, workspace_id)
    return found


def _role_of(order: int) -> Role | None:
    return next((role for role in Role if role.order == order), None)


def page_display_defaults(owner: Workspace | Project) -> dict[str, bool | None]:
    return {
        field: getattr(owner, f"default_{field}") for field in WorkspacePageDisplay.model_fields
    }


async def _update_page_display(
    session: AsyncSession,
    owner: Workspace | Project,
    display: WorkspacePageDisplay | ProjectPageDisplay,
) -> None:
    changes = {}
    for field, value in display.model_dump(exclude_unset=True).items():
        column = f"default_{field}"
        previous = getattr(owner, column)
        if previous != value:
            setattr(owner, column, value)
            changes[field] = {"from": previous, "to": value}
    if changes:
        is_workspace = isinstance(owner, Workspace)
        target = "workspace" if is_workspace else "project"
        await events.emit(
            session,
            f"{target}.change_page_display",
            workspace_id=owner.id if is_workspace else owner.workspace_id,
            target_type=target,
            target_id=owner.id,
            metadata={"changes": changes},
        )


def _workspace_out(
    workspace: Workspace, found: WorkspaceAccess, role_needed: dict[Action, Role | None]
) -> WorkspaceOut:
    from syna.messaging import calls
    from syna.workspaces import settings

    role = found.role
    return WorkspaceOut(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        kind=workspace.kind,
        icon=workspace.icon,
        role=role,
        clearance_rank=found.clearance_rank,
        duties=sorted(found.duties),
        role_needed=role_needed,
        is_sample=workspace.is_sample,
        page_display=WorkspacePageDisplay(**page_display_defaults(workspace)),
        time_zone=get_settings(workspace).time_zone,
        index_direct_messages=(
            None if role is Role.GUEST else settings.get_settings(workspace).index_direct_messages
        ),
        guests=None if role is Role.GUEST else settings.get_settings(workspace).guests,
        calls=calls.effective_mode(settings.get_settings(workspace)),
        call_room_host=calls.template_host(settings.get_settings(workspace)),
    )


async def get_workspace(
    session: AsyncSession, workspace_id: uuid.UUID, *, lock: bool = False
) -> Workspace:
    """``lock``: to change its settings, one document that each change writes whole. They are
    read again, and nobody else changes them until the transaction ends."""
    workspace = await session.get(
        Workspace,
        workspace_id,
        with_for_update={"key_share": True} if lock else None,
        populate_existing=lock,
    )
    if workspace is None:
        raise _not_found("workspace.not_found", "Workspace not found")
    return workspace


async def update_workspace(
    session: AsyncSession,
    workspace: Workspace,
    *,
    name: str | None,
    slug: str | None,
    icon: str | None = None,
    icon_set: bool = False,
    page_display: WorkspacePageDisplay | None = None,
) -> None:
    if page_display is not None:
        await session.refresh(workspace, with_for_update=True)
        await _update_page_display(session, workspace, page_display)
    changes = {}
    if icon_set and icon != workspace.icon:
        changes["icon"] = {"from": workspace.icon, "to": icon}
        workspace.icon = icon
    if name is not None and name != workspace.name:
        changes["name"] = {"from": workspace.name, "to": name}
        workspace.name = name
    if slug is not None and slug != workspace.slug:
        if await _slug_in_use(session, Workspace.slug, slug):
            raise _slug_taken("workspace")
        changes["slug"] = {"from": workspace.slug, "to": slug}
        workspace.slug = slug
    with raise_on_unique({"uq_workspaces_slug": lambda: _slug_taken("workspace")}):
        await session.flush()
    if changes:
        await events.emit(
            session,
            "workspace.update",
            workspace_id=workspace.id,
            target_type="workspace",
            target_id=workspace.id,
            metadata={"changes": changes},
        )


# --- Levels -----------------------------------------------------------------


async def list_levels(session: AsyncSession, workspace_id: uuid.UUID) -> list[ConfidentialityLevel]:
    levels = await session.scalars(
        select(ConfidentialityLevel)
        .where(ConfidentialityLevel.workspace_id == workspace_id)
        .order_by(ConfidentialityLevel.rank)
    )
    return list(levels)


async def ensure_level_exists(session: AsyncSession, workspace_id: uuid.UUID, rank: int) -> None:
    level_id = await session.scalar(
        select(ConfidentialityLevel.id).where(
            ConfidentialityLevel.workspace_id == workspace_id, ConfidentialityLevel.rank == rank
        )
    )
    if level_id is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "level.not_found",
            f"No confidentiality level has rank {rank}",
            params={"rank": rank},
        )


async def _ensure_level_name_free(
    session: AsyncSession, workspace_id: uuid.UUID, name: str, *, except_id: uuid.UUID | None = None
) -> None:
    stmt = select(ConfidentialityLevel.id).where(
        ConfidentialityLevel.workspace_id == workspace_id, ConfidentialityLevel.name == name
    )
    if except_id is not None:
        stmt = stmt.where(ConfidentialityLevel.id != except_id)
    if await session.scalar(stmt) is not None:
        raise _level_name_taken()


async def create_level(
    session: AsyncSession, workspace_id: uuid.UUID, *, name: str, rank: int, color: str
) -> ConfidentialityLevel:
    rank_taken = await session.scalar(
        select(ConfidentialityLevel.id).where(
            ConfidentialityLevel.workspace_id == workspace_id, ConfidentialityLevel.rank == rank
        )
    )
    if rank_taken is not None:
        raise _level_rank_taken()
    await _ensure_level_name_free(session, workspace_id, name)
    level = ConfidentialityLevel(workspace_id=workspace_id, name=name, rank=rank, color=color)
    session.add(level)
    with raise_on_unique(
        {
            "uq_confidentiality_levels_workspace_id_rank": _level_rank_taken,
            "uq_confidentiality_levels_workspace_id_name": _level_name_taken,
        }
    ):
        await session.flush()
    await events.emit(
        session,
        "level.create",
        workspace_id=workspace_id,
        target_type="level",
        target_id=level.id,
        metadata={"name": name, "rank": rank},
    )
    return level


async def update_level(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    level_id: uuid.UUID,
    *,
    name: str | None,
    color: str | None,
) -> ConfidentialityLevel:
    level = await session.scalar(
        select(ConfidentialityLevel).where(
            ConfidentialityLevel.id == level_id, ConfidentialityLevel.workspace_id == workspace_id
        )
    )
    if level is None:
        raise _not_found("level.not_found", "Level not found")
    changes = {}
    if name is not None and name != level.name:
        await _ensure_level_name_free(session, workspace_id, name, except_id=level.id)
        changes["name"] = {"from": level.name, "to": name}
        level.name = name
    if color is not None and color != level.color:
        changes["color"] = {"from": level.color, "to": color}
        level.color = color
    if changes:
        with raise_on_unique({"uq_confidentiality_levels_workspace_id_name": _level_name_taken}):
            await session.flush()
        await events.emit(
            session,
            "level.update",
            workspace_id=workspace_id,
            target_type="level",
            target_id=level.id,
            metadata={"rank": level.rank, "changes": changes},
        )
    return level


# --- Workspace members ------------------------------------------------------


def _effective_clearance(member: WorkspaceMember) -> int:
    return permissions.UNLIMITED_CLEARANCE if member.role is Role.OWNER else member.clearance_rank


def _member_out(member: WorkspaceMember, user: User) -> MemberOut:
    return MemberOut(
        user_id=user.id,
        email=user.email,
        name=user.name,
        # Who has no access shows initials, as the photo is served only to who sees them.
        avatar_url=user.avatar_url
        if user.is_active and member.status is MembershipStatus.ACTIVE
        else None,
        role=member.role,
        clearance_rank=_effective_clearance(member),
        status=member.status,
        account_active=user.is_active,
        all_projects=member.all_projects,
        is_external=member.is_external,
        joined_at=member.created_at,
    )


async def list_members(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[MemberOut]:
    """The members the caller may know of."""
    known = await people.seen(session, principal, workspace_id)
    rows = await session.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            people.among(WorkspaceMember.user_id, known),
        )
        .order_by(User.name, User.id)
    )
    return [_member_out(member, user) for member, user in rows]


async def _lock_member(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[WorkspaceMember, bool]:
    """Lock the member together with the owners of the workspace.

    Returns the member and whether they are the last owner able to act: an owner
    with an active membership and an active account while no other owner has
    both. Locking the owners makes the last-owner rule hold under concurrent changes.
    A stay that has ended is closed first, with what goes with it, when the job did not yet:
    no change makes one stay of it and the next.
    """
    await lock_token_owner_for_change(session, user_id)
    ended = await session.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
            ~access.not_ended(WorkspaceMember.ends_at),
        )
    )
    if ended is not None:
        await access.end(session, workspace_id, [user_id])
    rows = (
        await session.execute(
            select(WorkspaceMember, User.is_active)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                or_(WorkspaceMember.role == Role.OWNER, WorkspaceMember.user_id == user_id),
            )
            .order_by(WorkspaceMember.id)
            .with_for_update(of=WorkspaceMember)
            .execution_options(populate_existing=True)
        )
    ).all()
    found = next(((row, active) for row, active in rows if row.user_id == user_id), None)
    if found is None:
        raise _not_found("member.not_found", "Member not found")

    def is_acting_owner(row: WorkspaceMember, account_active: bool) -> bool:
        return row.role is Role.OWNER and row.status is MembershipStatus.ACTIVE and account_active

    member = found[0]
    is_last_owner = is_acting_owner(*found) and not any(
        is_acting_owner(row, active) for row, active in rows if row.user_id != user_id
    )
    return member, is_last_owner


async def _revoke_workspace_tokens(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> int:
    """Revoke the tokens of a user bound to a workspace: scoped to it or limited to its projects.

    They stay dead if the member comes back. Other credentials of the user lose
    the workspace anyway, since access is computed on every request.
    """
    in_workspace = (
        select(Project.id)
        .where(
            Project.workspace_id == workspace_id,
            Project.id == PersonalAccessToken.project_ids.any_(),
        )
        .exists()
    )
    token_ids = await lock_tokens_for_change(
        session,
        select(PersonalAccessToken.id).where(
            PersonalAccessToken.user_id == user_id,
            or_(PersonalAccessToken.workspace_id == workspace_id, in_workspace),
        ),
    )
    revoked = (
        await session.execute(
            delete(PersonalAccessToken)
            .where(PersonalAccessToken.id.in_(list(token_ids)))
            .returning(PersonalAccessToken.id, PersonalAccessToken.name)
        )
    ).all()
    for token_id, name in revoked:
        await events.emit(
            session,
            "token.revoke",
            workspace_id=workspace_id,
            target_type="token",
            target_id=token_id,
            metadata={"name": name, "user_id": user_id},
        )
    return len(revoked)


async def _on_end_of_stay(session: AsyncSession, event: events.Event) -> None:
    await _revoke_workspace_tokens(session, event.workspace_id, uuid.UUID(str(event.target_id)))


events.subscribe(_on_end_of_stay, actions=["member.end_stay"])


async def update_member(
    session: AsyncSession,
    actor: WorkspaceAccess,
    user_id: uuid.UUID,
    *,
    role: Role | None,
    clearance_rank: int | None,
    status: MembershipStatus | None,
    all_projects: bool | None = None,
    projects: list[MemberProject] | None = None,
    before: MemberReach | None = None,
    ends_on: date | Same | None = SAME,
    is_external: bool | None = None,
    duties: Collection[Duty] | None = None,
    principal: Principal | None = None,
) -> MemberOut:
    """For admins, and within its limits for who looks after the people
    (``syna.workspaces.duties``). ``principal``: the caller, who needs a browser session to
    make someone an admin or owner, to give duties, to raise their clearance, to reactivate
    them, to change their projects, until when they are here or whether they are external (None
    from the command line)."""
    member, is_last_owner = await _lock_member(session, actor.workspace_id, user_id)
    reached = None
    if not actor.role.at_least(Role.ADMIN):
        permissions.ensure_duty(actor, Duty.PEOPLE)
        if (
            any(value is not None for value in (all_projects, projects, is_external, duties))
            or ends_on is not SAME
        ):
            raise people_duty.refused(
                "duty.people_only",
                "You choose whether a person reads or writes, their clearance, and suspend them",
            )
        people_duty.ensure_may_change(
            actor, member, role=role, clearance_rank=clearance_rank, status=status
        )
        reached = await people_duty.reach(session, actor.workspace_id, user_id)
        await people_duty.ensure_lasting_within(
            session, actor, [user_id], role=role, clearance_rank=clearance_rank
        )
    permissions.ensure_can_modify_member(actor, member.role)
    permissions.ensure_can_grant(
        actor, role=None if role is member.given_role else role, clearance_rank=clearance_rank
    )
    had_duties = set(member.duties)
    changing_duties = duties is not None and set(duties) != had_duties
    if changing_duties and actor.role is not Role.OWNER:
        raise people_duty.refused("permission.owner_only", "Only an owner gives duties")
    promoting = role in (Role.ADMIN, Role.OWNER) and role is not member.given_role
    raising = clearance_rank is not None and clearance_rank > member.given_clearance_rank
    reactivating = status is MembershipStatus.ACTIVE and member.status is not status
    opening = all_projects is True and not member.all_projects
    if principal is not None and (
        promoting
        or raising
        or reactivating
        or opening
        or projects is not None
        or ends_on is not SAME
        or is_external is not None
        or changing_duties
    ):
        permissions.ensure_browser_session(principal)
    if role is not None and role is not member.role and Role.GUEST in (role, member.role):
        # Becoming a guest goes through an invitation to conversations, and a guest becomes
        # a member through the conversion, which states what they gain.
        raise _conflict(
            "member.guest_role",
            "Guests are invited to conversations and become members through the conversion",
        )
    if before is not None and before.all_projects is not member.all_projects:
        raise _projects_changed()
    if member.role is Role.GUEST and (projects is not None or all_projects is not None):
        raise _conflict("member.guest_role", "A guest reaches no project: make them a member first")
    user = await session.get_one(User, user_id)
    zone = ends.zone_of(await get_workspace(session, actor.workspace_id))
    ends_at = SAME if isinstance(ends_on, Same) else ends.moved(member.ends_at, ends_on, zone)
    if ends_at == member.ends_at:
        ends_at = SAME
    if user_id == actor.user_id and (raising or opening or ends_at is not SAME):
        ensure_not_oneself(actor.role)
    final_role = role or member.given_role
    if ends_on is SAME:
        stays_until = member.ends_at
    else:
        stays_until = ends_at if isinstance(ends_at, datetime) else ends_on
    if final_role is Role.OWNER and stays_until is not None:
        raise _conflict(
            "member.owner_end", "An owner stays without an end: take the end or the role away"
        )
    external = member.is_external if is_external is None else is_external
    everywhere = member.all_projects if all_projects is None else all_projects
    if external and (everywhere or final_role not in (Role.EDITOR, Role.VIEWER)):
        raise _conflict(
            "member.external_limited",
            "An external person reads or writes, and only in the projects chosen for them",
        )
    keeps = had_duties if duties is None else set(duties)
    if keeps and external:
        raise _conflict("member.external_duty", "An external person cannot have a duty")
    if duties and final_role not in (Role.EDITOR, Role.VIEWER):
        raise _conflict("member.duty_role", "Duties are for editors and viewers: admins have all")
    if external and not member.is_external:
        await _ensure_not_responsible(session, member)

    async def record(action: str, old: object, new: object, **extra: object) -> None:
        await events.emit(
            session,
            action,
            workspace_id=actor.workspace_id,
            target_type="user",
            target_id=user_id,
            metadata={"email": user.email, "from": old, "to": new, **extra},
        )

    if clearance_rank is not None and clearance_rank != member.given_clearance_rank:
        await ensure_level_exists(session, actor.workspace_id, clearance_rank)
        previous = member.given_clearance_rank
        await access.give(session, member, clearance_rank=clearance_rank)
        await record("member.change_clearance", previous, clearance_rank)
    if role is not None and role is not member.given_role:
        if is_last_owner:
            raise _conflict(
                "member.last_owner",
                "The last owner of a workspace cannot be demoted",
                action="demote",
            )
        # Changed before it is announced: who reads restricted rows follows the new role.
        previous = member.given_role
        await access.give(session, member, role=role)
        await record("member.change_role", previous, role)
    if status is not None and status is not member.status:
        if is_last_owner:
            raise _conflict(
                "member.last_owner",
                "The last owner of a workspace cannot be suspended",
                action="suspend",
            )
        extra = {}
        if status is MembershipStatus.SUSPENDED:
            extra["revoked_tokens"] = await _revoke_workspace_tokens(
                session, actor.workspace_id, user_id
            )
        previous = member.status
        await access.give(session, member, status=status)
        await record("member.change_status", previous, status, **extra)
    if projects is not None:
        await _replace_projects(session, actor, user, projects, before)
    if everywhere is not member.all_projects or external is not member.is_external:
        # Changed before it is announced: who hears of it reads the access as it is now.
        previous, before_external = member.all_projects, member.is_external
        await access.give(session, member, all_projects=everywhere, is_external=external)
        await record(
            "member.change_projects",
            "all" if previous else "some",
            "all" if everywhere else "some",
            **({} if external is before_external else {"external": external}),
        )
    if not isinstance(ends_at, Same):
        previous_day = ends.last_day(member.ends_at, zone)
        await access.give(session, member, ends_at=ends_at)
        await record("member.change_end", previous_day, ends_on)
    if changing_duties and final_role in (Role.EDITOR, Role.VIEWER):
        await access.give(session, member, duties=duties)
    if set(member.duties) != had_duties:
        await record("member.change_duties", sorted(had_duties), list(member.duties))
    if Duty.PEOPLE in had_duties and (
        status is MembershipStatus.SUSPENDED
        or (Duty.PEOPLE not in member.duties and not final_role.at_least(Role.ADMIN))
    ):
        from syna.workspaces import invites

        await invites.close_links_of(session, actor.workspace_id, user_id)
    if reached is not None:
        await people_duty.ensure_gained_within(session, actor, {user_id: reached})
    await access.announce(session, actor.workspace_id, [user_id])
    return _member_out(member, user)


def ensure_not_oneself(role: Role) -> None:
    """Nobody but an owner gives themselves more, or until later, than others gave them: also
    what they have by a group today is not theirs to keep."""
    if role is not Role.OWNER:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "access.not_yourself",
            "Somebody else has to change your own access",
        )


async def _ensure_not_responsible(session: AsyncSession, member: WorkspaceMember) -> None:
    responsible = await session.scalar(
        select(GroupMember.id)
        .where(
            GroupMember.workspace_id == member.workspace_id,
            GroupMember.user_id == member.user_id,
            GroupMember.is_responsible,
            access.not_ended(GroupMember.ends_at),
        )
        .limit(1)
    )
    if responsible is not None:
        raise _conflict(
            "member.external_responsible",
            "They are responsible for a group: choose somebody else for it first",
        )


def _projects_changed() -> ApiError:
    return _conflict(
        "member.projects_changed", "The projects of this person have changed: look again"
    )


async def _replace_projects(
    session: AsyncSession,
    actor: WorkspaceAccess,
    user: User,
    projects: list[MemberProject],
    before: MemberReach | None,
) -> None:
    """Leave the person added to exactly these projects, each change recorded as its own.

    ``before``: what the caller started from; others in their place are refused, so that
    access somebody took away meanwhile does not come back."""
    wanted = {entry.project_id: entry.role for entry in projects}
    days = {e.project_id: e.ends_on for e in projects if "ends_on" in e.model_fields_set}
    zone = ends.zone_of(await get_workspace(session, actor.workspace_id))
    rows = await session.execute(
        select(Project.id, Project.visibility)
        .where(
            Project.workspace_id == actor.workspace_id,
            Project.id.in_(wanted),
            Project.trashed_at.is_(None),
        )
        .with_for_update(read=True)
    )
    known = {row.id: row.visibility for row in rows}
    if known.keys() != wanted.keys() or len(wanted) != len(projects):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "member.unknown_project",
            "A project is listed twice or does not belong to this workspace",
        )
    # A project in the trash keeps its people for when it comes back.
    current = {
        row.project_id: row
        for row in await session.scalars(
            select(ProjectMember)
            .join(Project, Project.id == ProjectMember.project_id)
            .where(
                ProjectMember.workspace_id == actor.workspace_id,
                ProjectMember.user_id == user.id,
                access.added_by_hand(),
                Project.trashed_at.is_(None),
            )
            .with_for_update(of=ProjectMember)
        )
    }
    if before is not None and (
        {entry.project_id: entry.role for entry in before.projects}
        != {project_id: row.given_role for project_id, row in current.items()}
        or any(
            entry.ends_on != ends.last_day(current[entry.project_id].ends_at, zone)
            for entry in before.projects
            if "ends_on" in entry.model_fields_set
        )
    ):
        raise _projects_changed()
    until = {
        project_id: ends.moved(row.ends_at if (row := current.get(project_id)) else None, day, zone)
        for project_id, day in days.items()
    }
    if user.id == actor.user_id and any(
        (row := current.get(project_id)) is None
        or (project_id in until and until[project_id] != row.ends_at)
        for project_id in wanted
    ):
        ensure_not_oneself(actor.role)
    # Chosen because everybody opened it: private now, it is a different thing to give.
    if before is not None and any(
        known.get(project_id) is ProjectVisibility.PRIVATE and project_id not in current
        for project_id in before.open_projects
    ):
        raise _projects_changed()
    for project_id in sorted(wanted.keys() | current.keys()):
        there = ProjectAccess(
            actor.user_id, actor.workspace_id, project_id, actor.role, actor.clearance_rank
        )
        row = current.get(project_id)
        ends_at = until.get(project_id)
        if row is None:
            role = wanted[project_id]
            await access.add_to_projects(
                session, actor.workspace_id, user.id, {project_id: role}, ends_at=ends_at
            )
            await _record_project_member(
                session,
                "project_member.add",
                there,
                user,
                role=role,
                **({"ends_on": days[project_id]} if ends_at else {}),
            )
        elif project_id not in wanted:
            role = row.given_role
            await access.take_from_projects(session, actor.workspace_id, user.id, [project_id])
            await _record_project_member(session, "project_member.remove", there, user, role=role)
        elif row.given_role is not wanted[project_id]:
            previous, role = row.given_role, wanted[project_id]
            await access.add_to_projects(session, actor.workspace_id, user.id, {project_id: role})
            await _record_project_member(
                session,
                "project_member.change_role",
                there,
                user,
                **{"from": previous, "to": role},
            )
        if row is not None and project_id in until and until[project_id] != row.ends_at:
            await _move_end(session, there, user, row, until[project_id], zone)


async def _move_end(
    session: AsyncSession,
    there: ProjectAccess,
    user: User,
    member: ProjectMember,
    ends_at: datetime | None,
    zone: ZoneInfo,
) -> None:
    """Change until when somebody added by hand is in a project."""
    # Their role as it is now: another part of the same change may have lowered it.
    await session.refresh(member)
    previous = ends.last_day(member.ends_at, zone)
    await access.add_to_projects(
        session,
        there.workspace_id,
        user.id,
        {there.project_id: member.given_role},
        ends_at=ends_at,
    )
    await session.refresh(member)
    await _record_project_member(
        session,
        "project_member.change_end",
        there,
        user,
        **{"from": previous, "to": ends.last_day(ends_at, zone)},
    )


async def remove_member(session: AsyncSession, actor: WorkspaceAccess, user_id: uuid.UUID) -> None:
    """Remove a member. Anyone may remove themselves (leave the workspace)."""
    member, is_last_owner = await _lock_member(session, actor.workspace_id, user_id)
    if user_id != actor.user_id:
        permissions.ensure_role(actor, Role.ADMIN)
        permissions.ensure_can_modify_member(actor, member.role)
    if is_last_owner:
        raise _conflict(
            "member.last_owner", "The last owner of a workspace cannot be removed", action="remove"
        )
    user = await session.get_one(User, user_id)
    role = member.role
    if Duty.PEOPLE in member.duties:
        from syna.workspaces import invites

        await invites.close_links_of(session, actor.workspace_id, user_id)
    # Project memberships go with it (composite foreign key, ON DELETE CASCADE).
    await access.leave(session, member)
    revoked = await _revoke_workspace_tokens(session, actor.workspace_id, user_id)
    await session.flush()
    await events.emit(
        session,
        "member.remove",
        workspace_id=actor.workspace_id,
        target_type="user",
        target_id=user_id,
        metadata={"email": user.email, "role": role, "revoked_tokens": revoked},
    )


async def access_overview(session: AsyncSession, caller: WorkspaceAccess) -> AccessOverview:
    """Every member with the projects they reach, as computed by ``syna.permissions``, and
    where each comes from: given by hand, a group, or open to the workspace. Who is not an
    admin is told of the projects they reach themselves, and of no other."""
    workspace_id = caller.workspace_id
    zone = ends.zone_of(await get_workspace(session, workspace_id))
    projects = (
        await session.scalars(
            select(Project)
            .where(Project.workspace_id == workspace_id, Project.trashed_at.is_(None))
            .order_by(Project.is_default.desc(), Project.name, Project.id)
        )
    ).all()
    if not caller.role.at_least(Role.ADMIN):
        own = await people_duty.own_projects(session, caller)
        projects = [project for project in projects if project.id in own]
    shown = {project.id for project in projects}
    members = await session.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(User.name, User.id)
    )
    found = await session.scalars(
        select(Group)
        .where(Group.workspace_id == workspace_id)
        .order_by(func.lower(func.coalesce(Group.title, Group.name)), Group.id)
    )
    opened: dict[uuid.UUID, dict[uuid.UUID, Role]] = defaultdict(dict)
    for group_id, project_id, role in await session.execute(
        select(GroupProject.group_id, GroupProject.project_id, GroupProject.role)
        .join(Project, Project.id == GroupProject.project_id)
        .where(GroupProject.workspace_id == workspace_id, Project.trashed_at.is_(None))
    ):
        if project_id in shown:
            opened[group_id][project_id] = role
    groups = [
        AccessGroup(
            id=group.id,
            name=group.title or group.name,
            role=group.role,
            clearance_rank=group.clearance_rank,
            projects=opened[group.id],
        )
        for group in found
    ]
    places: dict[uuid.UUID, dict[uuid.UUID, AccessPlace]] = defaultdict(dict)
    for place in await session.scalars(
        select(GroupMember).where(
            GroupMember.workspace_id == workspace_id, access.not_ended(GroupMember.ends_at)
        )
    ):
        places[place.user_id][place.group_id] = AccessPlace(
            group_id=place.group_id,
            is_responsible=place.is_responsible,
            ends_on=ends.last_day(place.ends_at, zone),
        )
    adder = aliased(User)
    by_hand = {
        (row.user_id, row.project_id): row
        for row in await session.execute(
            select(
                ProjectMember.user_id,
                ProjectMember.project_id,
                ProjectMember.given_role,
                ProjectMember.ends_at,
                adder.name.label("added_by"),
            )
            .outerjoin(adder, adder.id == ProjectMember.added_by_id)
            .where(ProjectMember.workspace_id == workspace_id, access.added_by_hand())
        )
    }
    grants: dict[uuid.UUID, list[AccessGrant]] = defaultdict(list)
    for row in await session.execute(permissions.workspace_access_overview(workspace_id)):
        if row.project_id not in shown:
            continue
        hand = by_hand.get((row.user_id, row.project_id))
        mine = places[row.user_id]
        grants[row.user_id].append(
            AccessGrant(
                project_id=row.project_id,
                role=row.role,
                added=hand is not None,
                own_role=hand.given_role if hand else None,
                ends_on=ends.last_day(hand.ends_at, zone) if hand else None,
                added_by=hand.added_by if hand else None,
                group_ids=[g.id for g in groups if g.id in mine and row.project_id in g.projects],
            )
        )
    members = members.all()
    guests = sum(1 for member, _ in members if member.role is Role.GUEST)
    return AccessOverview(
        seats=Seats(members=len(members) - guests, guests=guests),
        projects=[AccessProject.model_validate(p, from_attributes=True) for p in projects],
        groups=groups,
        members=[
            AccessMember(
                user_id=user.id,
                email=user.email,
                name=user.name,
                role=member.role,
                clearance_rank=_effective_clearance(member),
                status=member.status,
                account_active=user.is_active,
                all_projects=member.all_projects,
                given_role=member.given_role,
                given_clearance_rank=permissions.UNLIMITED_CLEARANCE
                if member.given_role is Role.OWNER
                else member.given_clearance_rank,
                is_external=member.is_external,
                ends_on=ends.last_day(member.ends_at, zone),
                duties=[Duty(duty) for duty in member.duties],
                groups=[places[user.id][g.id] for g in groups if g.id in places[user.id]],
                projects=grants[user.id],
            )
            for member, user in members
        ],
    )


# --- Projects ---------------------------------------------------------------


def project_out(project: Project, role: Role) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        workspace_id=project.workspace_id,
        name=project.name,
        slug=project.slug,
        icon=project.icon,
        visibility=project.visibility,
        default_level_rank=project.default_level_rank,
        fact_review_mode=project.fact_review_mode,
        verification_days=project.verification_days,
        verification_reset_on_edit=project.verification_reset_on_edit,
        is_default=project.is_default,
        archived=project.archived_at is not None,
        page_display=ProjectPageDisplay(**page_display_defaults(project)),
        role=role,
    )


async def list_projects(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None
) -> list[ProjectOut]:
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    rows = await session.execute(
        select(Project, scope.c.role)
        .join(scope, scope.c.project_id == Project.id)
        .order_by(Project.is_default.desc(), Project.name, Project.id)
    )
    return [project_out(project, role) for project, role in rows]


async def create_project(
    session: AsyncSession,
    actor: WorkspaceAccess,
    *,
    name: str,
    slug: str | None,
    visibility: ProjectVisibility,
    default_level_rank: int,
    fact_review_mode: FactReviewMode,
    icon: str | None = None,
    include_name_in_audit: bool = True,
    by_system: bool = False,
    project_id: uuid.UUID | None = None,
) -> Project:
    """Create a project, for who the workspace lets (``Action.CREATE_PROJECTS``): who is not an
    admin of the workspace administers the project. ``by_system``: one the server needs, whose
    creation nobody asked for as such. ``project_id``: the id it has, one that comes from what
    it is made for (an import that starts again finds it)."""
    if not by_system:
        await permissions.ensure_may(session, actor, Action.CREATE_PROJECTS)
    await ensure_level_exists(session, actor.workspace_id, default_level_rank)
    permissions.ensure_can_assign_level(actor, default_level_rank)
    project = Project(
        **({"id": project_id} if project_id else {}),
        workspace_id=actor.workspace_id,
        name=name,
        icon=icon,
        visibility=visibility,
        default_level_rank=default_level_rank,
        fact_review_mode=fact_review_mode,
    )
    await _add_with_slug(
        session,
        project,
        Project.slug,
        Project.workspace_id == actor.workspace_id,
        requested=slug,
        name=name,
        fallback="project",
        target="project",
        constraint="uq_projects_workspace_id_slug",
    )
    if not by_system and not actor.role.at_least(Role.ADMIN):
        await access.add_to_projects(
            session, actor.workspace_id, actor.user_id, {project.id: Role.ADMIN}
        )
    await events.emit(
        session,
        "project.create",
        workspace_id=actor.workspace_id,
        target_type="project",
        target_id=project.id,
        metadata={
            **({"name": name} if include_name_in_audit else {}),
            "visibility": visibility,
            "default_level_rank": default_level_rank,
        },
    )
    return project


async def set_default_project(session: AsyncSession, project: Project) -> None:
    """Set the default while holding the workspace write lock."""
    if project.is_default:
        return
    # Its row too: it is archived holding only that one.
    await session.refresh(project, with_for_update={"key_share": True})
    if project.archived_at is not None:
        raise _conflict(
            "project.archived_not_default",
            "An archived project cannot receive new captures: take it out of the archive first",
        )
    await session.execute(
        update(Project)
        .where(Project.workspace_id == project.workspace_id, Project.is_default)
        .values(is_default=False, updated_at=Project.updated_at)
    )
    project.is_default = True
    await session.flush()
    await events.emit(
        session,
        "project.make_default",
        workspace_id=project.workspace_id,
        target_type="project",
        target_id=project.id,
    )


async def _visibility_gain(session: AsyncSession, project: Project) -> list[AudienceGain]:
    """Active members of the workspace who do not reach the project now, by role and
    clearance: those a ``workspace`` visibility lets in."""
    overview = permissions.workspace_access_overview(project.workspace_id).subquery()
    reaching = select(overview.c.user_id).where(overview.c.project_id == project.id)
    rows = await session.execute(
        select(WorkspaceMember.role, WorkspaceMember.clearance_rank, func.count())
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == project.workspace_id,
            permissions.HAS_ACCESS,
            # Limited to the projects they are added to: opening one changes nothing for them.
            WorkspaceMember.all_projects,
            WorkspaceMember.role != Role.GUEST,
            WorkspaceMember.user_id.not_in(reaching),
        )
        .group_by(WorkspaceMember.role, WorkspaceMember.clearance_rank)
        .order_by(WorkspaceMember.role, WorkspaceMember.clearance_rank.desc())
    )
    return [AudienceGain(role=role, clearance_rank=rank, count=count) for role, rank, count in rows]


async def move_change(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    level_ranks: Collection[int],
    items: int,
    *,
    audience_levels: Mapping[uuid.UUID, Collection[int]] | None = None,
) -> ContentMoveChange:
    """Who would read content at ``level_ranks`` once moved from ``source_id`` to
    ``target_id`` and does not read it now, counted by role and clearance."""
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    rows = (
        await session.execute(
            select(
                overview.c.user_id,
                overview.c.project_id,
                overview.c.role,
                overview.c.clearance_rank,
            ).where(overview.c.project_id.in_((source_id, target_id)))
        )
    ).all()
    before = {row.user_id: row.clearance_rank for row in rows if row.project_id == source_id}
    restricted_levels: dict[uuid.UUID, set[int]] = defaultdict(set)
    if audience_levels:
        memberships = await session.execute(
            select(AudienceMember.user_id, AudienceMember.audience_id).where(
                AudienceMember.workspace_id == workspace_id,
                AudienceMember.audience_id.in_(audience_levels),
            )
        )
        for user_id, audience_id in memberships:
            restricted_levels[user_id].update(audience_levels[audience_id])
    gained: Counter[tuple[Role, int]] = Counter()
    for row in rows:
        if row.project_id != target_id or source_id == target_id:
            continue
        floor = before.get(row.user_id, -1)
        if any(
            floor < rank <= row.clearance_rank
            for ranks in (level_ranks, restricted_levels.get(row.user_id, ()))
            for rank in ranks
        ):
            gained[(row.role, row.clearance_rank)] += 1
    visibility = dict(
        (
            await session.execute(
                select(Project.id, Project.visibility).where(Project.id.in_((source_id, target_id)))
            )
        ).all()
    )
    opens = (
        visibility.get(source_id) is ProjectVisibility.PRIVATE
        and visibility.get(target_id) is ProjectVisibility.WORKSPACE
    )
    total = sum(gained.values())
    return ContentMoveChange(
        from_project_id=source_id,
        to_project_id=target_id,
        items=items,
        gained_total=total,
        gained_access=[
            AudienceGain(role=role, clearance_rank=rank, count=count)
            for (role, rank), count in sorted(
                gained.items(), key=lambda entry: (entry[0][0], -entry[0][1])
            )
        ],
        widening=source_id != target_id and (total > 0 or opens),
    )


def ensure_widening_confirmed(
    principal: Principal, change: ContentMoveChange | None, confirmed: bool, code: str
) -> None:
    """A move that widens who reads the content needs ``confirmed`` (409 ``code`` with the
    preview in ``params.move_change``) and a person at a browser: never a token nor work
    done in the background (an automation rule, a sync)."""
    if change is None or not change.widening:
        return
    if not confirmed:
        raise _conflict(
            code,
            "Moving it there lets more people read it: preview the move, then confirm it",
            move_change=change.model_dump(mode="json"),
        )
    permissions.ensure_browser_session(principal)
    if principal.session_id is None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )


async def update_project(
    session: AsyncSession,
    actor: ProjectAccess,
    *,
    name: str | None,
    visibility: ProjectVisibility | None,
    default_level_rank: int | None,
    fact_review_mode: FactReviewMode | None,
    icon: str | None = None,
    icon_set: bool = False,
    page_display: ProjectPageDisplay | None = None,
    verification_days: int | None = None,
    verification_reset_on_edit: bool | None = None,
    archived: bool | None = None,
    confirm_widening: bool = False,
    dry_run: bool = False,
    principal: Principal | None = None,
) -> tuple[Project, ProjectVisibilityChange | None, bool]:
    """Change a project; returns it, the visibility change and whether anything was applied.

    Giving a ``private`` project the ``workspace`` visibility widens its audience:
    ``dry_run`` returns who would gain access, and applying it needs
    ``confirm_widening`` (409 ``project.widening_confirmation_required`` carries the
    preview). The audience is computed again under a lock when applying, and audited.
    """
    if visibility is not None and not dry_run:
        await access.hold_group_people(session, actor.project_id)
    project = await session.get_one(
        Project, actor.project_id, with_for_update=True, populate_existing=True
    )
    change = None
    if visibility is not None and visibility is not project.visibility:
        gained = (
            await _visibility_gain(session, project)
            if visibility is ProjectVisibility.WORKSPACE
            else []
        )
        change = ProjectVisibilityChange(
            from_visibility=project.visibility,
            to_visibility=visibility,
            gained_total=sum(group.count for group in gained),
            gained_access=gained,
        )
    if dry_run:
        return project, change, False
    # Even when nobody gains access now, everyone who joins the workspace later will.
    widening = change is not None and change.to_visibility is ProjectVisibility.WORKSPACE
    if widening and not confirm_widening:
        raise _conflict(
            "project.widening_confirmation_required",
            "Giving the project the workspace visibility lets more people in: preview it, "
            "then confirm",
            visibility_change=change.model_dump(mode="json"),
        )
    if widening and principal is not None:
        permissions.ensure_browser_session(principal)

    async def record(action: str, old: object, new: object, **extra: object) -> None:
        await events.emit(
            session,
            action,
            workspace_id=actor.workspace_id,
            target_type="project",
            target_id=project.id,
            metadata={"name": project.name, "from": old, "to": new, **extra},
        )

    if name is not None and name != project.name:
        await record("project.rename", project.name, name)
        project.name = name
    if icon_set and icon != project.icon:
        await record("project.change_icon", project.icon, icon)
        project.icon = icon
    if change is not None:
        previous = project.visibility
        project.visibility = visibility
        await session.flush()
        await record(
            "project.change_visibility",
            previous,
            visibility,
            gained_access=change.gained_total,
            gained_by_role_and_clearance=[
                group.model_dump(mode="json") for group in change.gained_access
            ],
        )
        # A group gives a place in the project to who does not reach it anyway.
        people = await access.hold_group_people(session, project.id)
        await access.settle(session, project.workspace_id, people, reason="group")
        if widening:
            from syna.pages import dependencies

            await dependencies.check_project(
                session, principal or Principal(user_id=actor.user_id), project
            )
    if default_level_rank is not None and default_level_rank != project.default_level_rank:
        await ensure_level_exists(session, actor.workspace_id, default_level_rank)
        permissions.ensure_can_assign_level(actor, default_level_rank)
        # A skill is never less confidential than its project's default, trashed ones too.
        raised = await session.scalars(
            update(Skill)
            .where(Skill.project_id == project.id, Skill.level_rank < default_level_rank)
            .values(level_rank=default_level_rank)
            .returning(Skill.id)
        )
        await record(
            "project.change_default_level",
            project.default_level_rank,
            default_level_rank,
            raised_skills=len(raised.all()),
        )
        project.default_level_rank = default_level_rank
    if fact_review_mode is not None and fact_review_mode is not project.fact_review_mode:
        await record("project.change_fact_review_mode", project.fact_review_mode, fact_review_mode)
        project.fact_review_mode = fact_review_mode
    if page_display is not None:
        await _update_page_display(session, project, page_display)
    if archived is not None and archived is not (project.archived_at is not None):
        if archived and project.is_default:
            raise _conflict(
                "project.default_not_archived",
                "The default project receives new captures: choose another one first",
            )
        await record("project.archive" if archived else "project.unarchive", not archived, archived)
        project.archived_at = datetime.now(UTC) if archived else None
    policy: dict[str, int | bool] = {}
    if verification_days is not None and verification_days != project.verification_days:
        policy["verification_days"] = verification_days
    if (
        verification_reset_on_edit is not None
        and verification_reset_on_edit != project.verification_reset_on_edit
    ):
        policy["verification_reset_on_edit"] = verification_reset_on_edit
    if policy:
        await events.emit(
            session,
            "project.change_verification_policy",
            workspace_id=actor.workspace_id,
            target_type="project",
            target_id=project.id,
            metadata=policy,
        )
        for field, value in policy.items():
            setattr(project, field, value)
    await session.flush()
    return project, change, True


# --- Project members --------------------------------------------------------


async def list_project_members(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    caller: Principal | None = None,
) -> list[ProjectMemberOut]:
    """Who was added to the project by hand or is let in by a group (or this person only).
    An external ``caller`` is told of whom they may know, and only of their own groups."""
    project = await session.get_one(Project, project_id)
    zone = ends.zone_of(await session.get_one(Workspace, project.workspace_id))
    known = await people.seen(session, caller, project.workspace_id) if caller else None
    groups: dict[uuid.UUID, list[str]] = defaultdict(list)
    theirs = select(GroupMember.group_id).where(
        GroupMember.user_id == (caller.asked_by_id or caller.user_id if caller else None),
        access.not_ended(GroupMember.ends_at),
    )
    for member_id, name in await session.execute(
        select(GroupMember.user_id, func.coalesce(Group.title, Group.name))
        .join(Group, Group.id == GroupMember.group_id)
        .join(GroupProject, GroupProject.group_id == Group.id)
        .where(
            GroupProject.project_id == project_id,
            access.not_ended(GroupMember.ends_at),
            true() if known is None else Group.id.in_(theirs),
        )
        .order_by(func.lower(func.coalesce(Group.title, Group.name)))
    ):
        groups[member_id].append(name)
    stmt = (
        select(ProjectMember, access.added_by_hand(), User, WorkspaceMember.all_projects)
        .join(User, User.id == ProjectMember.user_id)
        .join(
            WorkspaceMember,
            and_(
                WorkspaceMember.workspace_id == ProjectMember.workspace_id,
                WorkspaceMember.user_id == ProjectMember.user_id,
            ),
        )
        .where(
            ProjectMember.project_id == project_id,
            people.among(ProjectMember.user_id, known),
            or_(access.added_by_hand(), access.not_ended(ProjectMember.valid_until)),
        )
        .order_by(User.name, User.id)
    )
    if user_id is not None:
        stmt = stmt.where(ProjectMember.user_id == user_id)
    return [
        ProjectMemberOut(
            user_id=user.id,
            email=user.email,
            name=user.name,
            role=member.given_role if by_hand else member.role,
            all_projects=everywhere,
            by_hand=by_hand,
            ends_on=ends.last_day(member.ends_at, zone) if by_hand else None,
            groups=groups[user.id],
        )
        for member, by_hand, user, everywhere in await session.execute(stmt)
    ]


async def _project_member_out(
    session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID
) -> ProjectMemberOut:
    [member] = await list_project_members(session, project_id, user_id=user_id)
    return member


async def _lock_membership(session: AsyncSession, actor: ProjectAccess, user_id: uuid.UUID) -> None:
    """Lock the person's membership of the workspace before what they reach changes: what
    acts for them in a conversation (``syna.messaging.access.lock_person``) and a write of
    the assistant that must not gain readers (``syna.ask.proposals``) share-lock it first,
    so a change of what they reach waits for it, or it for the change."""
    await session.execute(
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.workspace_id == actor.workspace_id,
            WorkspaceMember.user_id == user_id,
        )
        .with_for_update(key_share=True)
    )


async def _get_project_member(
    session: AsyncSession, actor: ProjectAccess, user_id: uuid.UUID
) -> ProjectMember:
    """The member, after their membership of the workspace is locked (:func:`_lock_membership`)."""
    await _lock_membership(session, actor, user_id)
    project_id = actor.project_id
    member = await session.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
            access.added_by_hand(),
        )
    )
    if member is None:
        raise _not_found("project_member.not_found", "Project member not found")
    return member


def _project_member_exists() -> ApiError:
    return _conflict(
        "project_member.already_member", "This user is already a member of the project"
    )


async def _record_project_member(
    session: AsyncSession, action: str, actor: ProjectAccess, user: User, **metadata: object
) -> None:
    await events.emit(
        session,
        action,
        workspace_id=actor.workspace_id,
        target_type="project",
        target_id=actor.project_id,
        metadata={"user_id": user.id, "email": user.email, **metadata},
    )


async def _ensure_not_own(session: AsyncSession, actor: ProjectAccess, user_id: uuid.UUID) -> None:
    if user_id == actor.user_id:
        role = await session.scalar(
            select(WorkspaceMember.role).where(
                WorkspaceMember.workspace_id == actor.workspace_id,
                WorkspaceMember.user_id == user_id,
            )
        )
        ensure_not_oneself(role or Role.VIEWER)


async def add_project_member(
    session: AsyncSession,
    actor: ProjectAccess,
    user_id: uuid.UUID,
    role: Role | None,
    *,
    ends_on: date | None = None,
) -> ProjectMemberOut:
    await _lock_membership(session, actor, user_id)
    await _ensure_not_own(session, actor, user_id)
    zone = ends.zone_of(await get_workspace(session, actor.workspace_id))
    ends_at = ends.end_of(ends_on, zone)
    user = await session.scalar(
        select(User)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            WorkspaceMember.workspace_id == actor.workspace_id,
            User.id == user_id,
            # A guest reaches no project.
            WorkspaceMember.role != Role.GUEST,
        )
    )
    if user is None:
        raise _not_found(
            "project_member.not_workspace_member", "This user is not a member of the workspace"
        )
    already_member = await session.scalar(
        select(ProjectMember.id).where(
            ProjectMember.project_id == actor.project_id,
            ProjectMember.user_id == user_id,
            access.added_by_hand(),
        )
    )
    if already_member is not None:
        raise _project_member_exists()
    with raise_on_unique({"uq_project_members_project_id_user_id": _project_member_exists}):
        await access.add_to_projects(
            session, actor.workspace_id, user_id, {actor.project_id: role}, ends_at=ends_at
        )
    await _record_project_member(
        session,
        "project_member.add",
        actor,
        user,
        role=role,
        **({"ends_on": ends_on} if ends_on else {}),
    )
    await access.announce(session, actor.workspace_id, [user_id])
    return await _project_member_out(session, actor.project_id, user_id)


async def update_project_member(
    session: AsyncSession,
    actor: ProjectAccess,
    user_id: uuid.UUID,
    role: Role | Same | None,
    principal: Principal | None = None,
    *,
    ends_on: date | Same | None = SAME,
) -> ProjectMemberOut:
    """``principal``: the caller, who needs a browser session to give a higher role inside
    the project than the member has there now (None replaces it with the workspace role), and
    to change until when they are in it."""
    member = await _get_project_member(session, actor, user_id)
    if isinstance(role, Same):
        role = member.given_role
    user = await session.get_one(User, user_id)
    if principal is not None and role is not member.given_role:
        workspace_role = await session.scalar(
            select(WorkspaceMember.role).where(
                WorkspaceMember.workspace_id == actor.workspace_id,
                WorkspaceMember.user_id == user_id,
            )
        )
        before, after = member.given_role or workspace_role, role or workspace_role
        if after is not None and before is not None and not before.at_least(after):
            permissions.ensure_browser_session(principal)
    if role is not member.given_role:
        previous = member.given_role
        await access.add_to_projects(session, actor.workspace_id, user_id, {actor.project_id: role})
        await session.refresh(member)
        await _record_project_member(
            session, "project_member.change_role", actor, user, **{"from": previous, "to": role}
        )
        await access.announce(session, actor.workspace_id, [user_id])
    zone = ends.zone_of(await get_workspace(session, actor.workspace_id))
    if (
        not isinstance(ends_on, Same)
        and (ends_at := ends.moved(member.ends_at, ends_on, zone)) != member.ends_at
    ):
        await _ensure_not_own(session, actor, user_id)
        if principal is not None:
            permissions.ensure_browser_session(principal)
        await _move_end(session, actor, user, member, ends_at, zone)
        await access.announce(session, actor.workspace_id, [user_id])
    return await _project_member_out(session, actor.project_id, user_id)


async def remove_project_member(
    session: AsyncSession, actor: ProjectAccess, user_id: uuid.UUID
) -> None:
    member = await _get_project_member(session, actor, user_id)
    user = await session.get_one(User, user_id)
    role = member.given_role
    await access.take_from_projects(session, actor.workspace_id, user_id, [actor.project_id])
    await _record_project_member(session, "project_member.remove", actor, user, role=role)
    await access.announce(session, actor.workspace_id, [user_id])
