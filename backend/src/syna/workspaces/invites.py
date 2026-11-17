"""Invites: how people join a workspace.

An invite is created by an owner or admin for an email, with the role, the
clearance and optionally the projects the person gets on acceptance. Its token
is returned once, with the invitation link ``<public base URL>/invite/<token>``,
and stored hashed. Since it cannot be shown again, a pending invite can get a
new link instead, which invalidates the previous one. The public endpoints that inspect and
accept an invite live in ``syna.auth.router``; this module holds the logic and
the endpoints that manage the invites of a workspace.
"""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, mail, permissions
from syna.auth.models import User
from syna.auth.principal import Principal, PrincipalDep
from syna.config import get_settings
from syna.db import SessionDep
from syna.errors import ApiError, raise_on_unique, responses
from syna.permissions import WorkspaceAccess, require_workspace_role
from syna.security import hash_token, new_token
from syna.workspaces import service
from syna.workspaces.models import (
    Invite,
    Project,
    ProjectMember,
    Role,
    Workspace,
    WorkspaceKind,
    WorkspaceMember,
)
from syna.workspaces.schemas import (
    InviteBulkCreate,
    InviteBulkResult,
    InviteCreate,
    InviteCreated,
    InviteOut,
    InviteProject,
    InviteSkipped,
)

_PENDING = (Invite.accepted_at.is_(None), Invite.expires_at > func.now())

# Whether an invitation still grants something at acceptance, registered by the domains that
# add to what it grants (``syna.messaging.guests`` for the channels of a guest).
AcceptanceCheck = Callable[[AsyncSession, Invite], Awaitable[bool]]
_acceptance_checks: list[AcceptanceCheck] = []


def check_on_acceptance(check: AcceptanceCheck) -> None:
    _acceptance_checks.append(check)


async def still_grants(session: AsyncSession, invite: Invite) -> bool:
    """False when what the invitation was for has gone since: it is no longer valid."""
    for check in _acceptance_checks:
        if not await check(session, invite):
            return False
    return True


def invite_link(token: str) -> str:
    """The page where the invited person accepts: ``<public base URL>/invite/<token>``."""
    return f"{get_settings().public_base_url.rstrip('/')}/invite/{token}"


def invitation_email(
    invite: Invite, workspace: Workspace, inviter_name: str | None, link: str
) -> mail.Email:
    """The invitation by e-mail, when SMTP is configured: the same link as the copyable one."""
    who = inviter_name or "Someone"
    if invite.role is Role.GUEST:
        subject = f"{who} invited you to conversations in {workspace.name} on Syna"
        what = f"{who} invited you to take part in some conversations of {workspace.name}."
    else:
        subject = f"{who} invited you to {workspace.name} on Syna"
        what = f"{who} invited you to join the workspace {workspace.name}."
    return mail.compose(
        invite.email,
        subject,
        title=f"Join {workspace.name}",
        paragraphs=[what, "Accept with the button below, or open the link in your browser."],
        action=("Accept the invitation", link),
        footer=(
            f"The link works until {invite.expires_at:%d %B %Y}. "
            "If you did not expect this e-mail, you can ignore it."
        ),
    )


def _already_member() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "invite.already_member",
        "You are already a member of this workspace",
    )


def _invite_out(invite: Invite, invited_by_name: str | None) -> InviteOut:
    return InviteOut(
        id=invite.id,
        email=invite.email,
        role=invite.role,
        clearance_rank=invite.clearance_rank,
        projects=[InviteProject.model_validate(entry) for entry in invite.project_memberships],
        conversation_ids=[uuid.UUID(value) for value in invite.conversation_ids],
        invited_by_name=invited_by_name,
        created_at=invite.created_at,
        expires_at=invite.expires_at,
    )


async def create_invites(
    session: AsyncSession,
    actor: WorkspaceAccess,
    *,
    emails: list[str],
    role: Role,
    clearance_rank: int,
    projects: list[InviteProject],
    conversation_ids: list[uuid.UUID] | None = None,
    private_conversation_ids: Sequence[uuid.UUID] = (),
) -> InviteBulkResult:
    """Invite each email with the same role, clearance and projects.

    Emails that already belong to a member are skipped. A new invite replaces
    the pending ones of the same email. Guests are invited to conversations
    (``conversation_ids``, checked by ``syna.messaging.guests``), never to projects.
    """
    if (role is Role.GUEST) != (conversation_ids is not None) or (role is Role.GUEST and projects):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.guest_role",
            "Guests are invited to conversations, not to projects: use the guest invitation",
        )
    # Invites of a workspace are created one transaction at a time, so a replaced
    # pending invite is always seen and deleted by the next one.
    workspace = await session.scalar(
        select(Workspace).where(Workspace.id == actor.workspace_id).with_for_update(key_share=True)
    )
    if workspace is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "workspace.not_found", "Workspace not found")
    if workspace.kind is WorkspaceKind.PERSONAL:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "workspace.personal",
            "A personal workspace cannot have other members",
        )
    permissions.ensure_can_grant(actor, role=role, clearance_rank=clearance_rank)
    await service.ensure_level_exists(session, actor.workspace_id, clearance_rank)
    project_ids = {entry.project_id for entry in projects}
    if len(project_ids) != len(projects):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.duplicate_project",
            "A project is listed twice",
        )
    known = await session.scalars(
        select(Project.id).where(
            Project.workspace_id == actor.workspace_id, Project.id.in_(project_ids)
        )
    )
    if set(known) != project_ids:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.unknown_project",
            "A project does not belong to this workspace",
        )

    emails = list(dict.fromkeys(emails))
    members = set(
        await session.scalars(
            select(User.email)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(WorkspaceMember.workspace_id == actor.workspace_id, User.email.in_(emails))
        )
    )
    inviter_name = await session.scalar(select(User.name).where(User.id == actor.user_id))
    expires_at = datetime.now(UTC) + timedelta(days=get_settings().invite_lifetime_days)
    result = InviteBulkResult(invites=[], skipped=[])
    for email in emails:
        if email in members:
            result.skipped.append(InviteSkipped(email=email, reason="already_member"))
            continue
        await session.execute(
            delete(Invite).where(
                Invite.workspace_id == actor.workspace_id, Invite.email == email, *_PENDING
            )
        )
        token = new_token()
        invite = Invite(
            workspace_id=actor.workspace_id,
            email=email,
            role=role,
            clearance_rank=clearance_rank,
            project_memberships=[entry.model_dump(mode="json") for entry in projects],
            conversation_ids=[str(value) for value in conversation_ids or ()],
            private_conversation_ids=[str(value) for value in private_conversation_ids],
            token_hash=hash_token(token),
            invited_by_id=actor.user_id,
            expires_at=expires_at,
        )
        session.add(invite)
        await session.flush()
        await events.emit(
            session,
            "invite.create",
            workspace_id=actor.workspace_id,
            target_type="invite",
            target_id=invite.id,
            metadata={
                "email": email,
                "role": role,
                "clearance_rank": clearance_rank,
                "project_ids": sorted(str(project_id) for project_id in project_ids),
                # Guests: how many channels they join, never which.
                **({"channels": len(conversation_ids)} if conversation_ids is not None else {}),
            },
        )
        link = invite_link(token)
        emailed = await mail.enqueue(
            session, invitation_email(invite, workspace, inviter_name, link)
        )
        result.invites.append(
            InviteCreated(
                **_invite_out(invite, inviter_name).model_dump(),
                token=token,
                link=link,
                emailed=emailed,
            )
        )
    return result


async def list_pending_invites(session: AsyncSession, workspace_id: uuid.UUID) -> list[InviteOut]:
    rows = await session.execute(
        select(Invite, User.name)
        .outerjoin(User, User.id == Invite.invited_by_id)
        .where(Invite.workspace_id == workspace_id, *_PENDING)
        .order_by(Invite.created_at.desc(), Invite.id)
    )
    return [_invite_out(invite, invited_by_name) for invite, invited_by_name in rows]


async def delete_invite(
    session: AsyncSession, workspace_id: uuid.UUID, invite_id: uuid.UUID
) -> None:
    # Locked like an acceptance does: an invite accepted meanwhile is no longer pending.
    invite = await session.scalar(
        select(Invite)
        .where(Invite.id == invite_id, Invite.workspace_id == workspace_id, *_PENDING)
        .with_for_update()
    )
    if invite is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "invite.not_found", "Invite not found")
    await session.delete(invite)
    await session.flush()
    await events.emit(
        session,
        "invite.revoke",
        workspace_id=workspace_id,
        target_type="invite",
        target_id=invite_id,
        metadata={"email": invite.email},
    )


async def regenerate_invite(
    session: AsyncSession, actor: WorkspaceAccess, invite_id: uuid.UUID, principal: Principal
) -> InviteCreated:
    """Give a pending invite a new token and a new expiry; the previous link stops working.

    The caller must be able to grant what the invite grants, as when creating it.
    """
    # Locked like an acceptance does: an invite accepted meanwhile is no longer pending.
    invite = await session.scalar(
        select(Invite)
        .where(Invite.id == invite_id, Invite.workspace_id == actor.workspace_id, *_PENDING)
        .with_for_update()
    )
    if invite is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "invite.not_found", "Invite not found")
    permissions.ensure_can_grant(actor, role=invite.role, clearance_rank=invite.clearance_rank)
    _ensure_session_for(principal, invite.role, invite.clearance_rank, invite.project_memberships)
    token = new_token()
    invite.token_hash = hash_token(token)
    invite.expires_at = datetime.now(UTC) + timedelta(days=get_settings().invite_lifetime_days)
    await session.flush()
    await events.emit(
        session,
        "invite.regenerate",
        workspace_id=actor.workspace_id,
        target_type="invite",
        target_id=invite.id,
        metadata={"email": invite.email},
    )
    inviter_name = (
        await session.scalar(select(User.name).where(User.id == invite.invited_by_id))
        if invite.invited_by_id
        else None
    )
    link = invite_link(token)
    workspace = await session.get_one(Workspace, invite.workspace_id)
    emailed = await mail.enqueue(session, invitation_email(invite, workspace, inviter_name, link))
    return InviteCreated(
        **_invite_out(invite, inviter_name).model_dump(), token=token, link=link, emailed=emailed
    )


async def get_pending_invite(session: AsyncSession, token: str, *, lock: bool = False) -> Invite:
    """The invite for this token if it can still be accepted, otherwise 404: also when what
    it was for has gone since (:func:`still_grants`), before any account is created."""
    stmt = select(Invite).where(Invite.token_hash == hash_token(token), *_PENDING)
    if lock:
        stmt = stmt.with_for_update()
    invite = await session.scalar(stmt)
    if invite is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "invite.not_found", "Invite not found or no longer valid"
        )
    if not await still_grants(session, invite):
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "invite.not_found", "This invitation is no longer valid"
        )
    return invite


async def accept_invite(session: AsyncSession, invite: Invite, user: User) -> None:
    """Make ``user`` a member with what the invite grants. The invite is for one email only."""
    if user.email != invite.email.lower():
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "invite.email_mismatch",
            "This invite was sent to a different email address",
        )
    already_member = await session.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == invite.workspace_id, WorkspaceMember.user_id == user.id
        )
    )
    if already_member is not None:
        raise _already_member()
    session.add(
        WorkspaceMember(
            workspace_id=invite.workspace_id,
            user_id=user.id,
            role=invite.role,
            clearance_rank=invite.clearance_rank,
        )
    )
    # Two invites of the same person can be accepted at the same time.
    with raise_on_unique({"uq_workspace_members_workspace_id_user_id": _already_member}):
        await session.flush()
    # Projects deleted since the invite was sent are skipped.
    granted = {
        uuid.UUID(entry["project_id"]): Role(entry["role"]) if entry["role"] else None
        for entry in invite.project_memberships
    }
    existing = await session.scalars(
        select(Project.id).where(
            Project.workspace_id == invite.workspace_id, Project.id.in_(granted)
        )
    )
    session.add_all(
        ProjectMember(
            workspace_id=invite.workspace_id,
            project_id=project_id,
            user_id=user.id,
            role=granted[project_id],
        )
        for project_id in existing
    )
    invite.accepted_at = datetime.now(UTC)
    await session.flush()
    await events.emit(
        session,
        "invite.accept",
        workspace_id=invite.workspace_id,
        actor_user_id=user.id,
        target_type="invite",
        target_id=invite.id,
        metadata={
            "email": user.email,
            "role": invite.role,
            "clearance_rank": invite.clearance_rank,
        },
    )


# --- Endpoints for owners and admins ----------------------------------------

router = APIRouter(prefix="/workspaces/{workspace_id}/invites", tags=["invites"])

AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


@router.get("")
async def list_invites(access: AsAdmin, session: SessionDep) -> list[InviteOut]:
    """Invites that are still waiting to be accepted."""
    return await list_pending_invites(session, access.workspace_id)


def _ensure_session_for(
    principal: Principal, role: Role, clearance_rank: int, projects: Sequence[object]
) -> None:
    """An invite beyond the minimum needs a browser session: an admin or owner role, a
    clearance above the lowest, or any project (a membership gives access to it)."""
    if role in (Role.ADMIN, Role.OWNER) or clearance_rank > 0 or projects:
        permissions.ensure_browser_session(principal)


@router.post("", status_code=status.HTTP_201_CREATED, responses=responses(409))
async def create_invite(
    payload: InviteCreate, access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> InviteCreated:
    """Invite an email to the workspace. The response carries the invitation link, shown once.

    Inviting an admin or owner, above the lowest clearance or into projects needs a
    browser session.
    """
    _ensure_session_for(principal, payload.role, payload.clearance_rank, payload.projects)
    result = await create_invites(
        session,
        access,
        emails=[payload.email],
        role=payload.role,
        clearance_rank=payload.clearance_rank,
        projects=payload.projects,
    )
    if result.skipped:
        raise ApiError(
            status.HTTP_409_CONFLICT, "member.already_member", "This user is already a member"
        )
    await session.commit()
    return result.invites[0]


@router.post("/bulk", status_code=status.HTTP_201_CREATED, responses=responses(409))
async def create_invites_in_bulk(
    payload: InviteBulkCreate, access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> InviteBulkResult:
    """Invite several emails at once with the same role, clearance and projects."""
    _ensure_session_for(principal, payload.role, payload.clearance_rank, payload.projects)
    result = await create_invites(
        session,
        access,
        emails=payload.emails,
        role=payload.role,
        clearance_rank=payload.clearance_rank,
        projects=payload.projects,
    )
    await session.commit()
    return result


@router.delete("/{invite_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404))
async def revoke_invite(invite_id: uuid.UUID, access: AsAdmin, session: SessionDep) -> None:
    await delete_invite(session, access.workspace_id, invite_id)
    await session.commit()


@router.post("/{invite_id}/regenerate", responses=responses(404))
async def regenerate_invite_link(
    invite_id: uuid.UUID, access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> InviteCreated:
    """Replace the link of a pending invite, for example when it was lost.

    The previous link stops working; the new one is shown once and the invite
    gets a new expiry. A new link of an invite beyond the minimum needs a
    browser session, like creating it.
    """
    invite = await regenerate_invite(session, access, invite_id, principal)
    await session.commit()
    return invite
