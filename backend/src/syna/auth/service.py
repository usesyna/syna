"""Accounts, browser sessions, invites and personal access tokens.

Functions add and flush; the caller commits.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import PersonalAccessToken, User, UserSession
from syna.config import get_settings
from syna.permissions import WorkspaceAccess
from syna.security import PAT_PREFIX, hash_password, hash_token, new_token, verify_password
from syna.workspaces import service as workspaces
from syna.workspaces.models import Invite, Role, Workspace, WorkspaceKind, WorkspaceMember

# Arbitrary constant: serializes concurrent first-time setups.
_SETUP_LOCK_KEY = 7962001


async def setup_required(session: AsyncSession) -> bool:
    return await session.scalar(select(User.id).limit(1)) is None


async def lock_setup(session: AsyncSession) -> None:
    """Hold a transaction-level lock so only one request can create the first account."""
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _SETUP_LOCK_KEY})


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == email))


async def create_user(
    session: AsyncSession,
    *,
    email: str,
    name: str,
    password: str,
    is_instance_admin: bool = False,
) -> User:
    """Create an account together with its personal workspace."""
    user = User(
        email=email,
        name=name,
        # argon2 is deliberately slow: keep it off the event loop.
        password_hash=await asyncio.to_thread(hash_password, password),
        is_instance_admin=is_instance_admin,
    )
    session.add(user)
    await session.flush()
    await workspaces.create_workspace(
        session, name=name, kind=WorkspaceKind.PERSONAL, owner_id=user.id
    )
    return user


async def authenticate(session: AsyncSession, email: str, password: str) -> User | None:
    user = await get_user_by_email(session, email)
    password_hash = user.password_hash if user else None
    if not await asyncio.to_thread(verify_password, password, password_hash):
        return None
    return user


# --- Browser sessions -------------------------------------------------------


async def create_session(session: AsyncSession, user_id: uuid.UUID) -> str:
    """Store a new session and return its token, the value of the cookie."""
    token = new_token()
    lifetime = timedelta(days=get_settings().session_lifetime_days)
    session.add(
        UserSession(
            user_id=user_id, token_hash=hash_token(token), expires_at=datetime.now(UTC) + lifetime
        )
    )
    await session.flush()
    return token


async def delete_session(session: AsyncSession, token: str) -> None:
    await session.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))


# --- Invites ----------------------------------------------------------------


async def create_invite(
    session: AsyncSession,
    actor: WorkspaceAccess,
    *,
    email: str,
    role: Role,
    clearance_rank: int,
) -> tuple[Invite, str]:
    """Create an invite and return it with its token, which is not stored."""
    workspace = await session.get_one(Workspace, actor.workspace_id)
    if workspace.kind is WorkspaceKind.PERSONAL:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A personal workspace cannot have other members"
        )
    permissions.ensure_can_grant(actor, role=role, clearance_rank=clearance_rank)
    await workspaces.ensure_level_exists(session, actor.workspace_id, clearance_rank)
    already_member = await session.scalar(
        select(WorkspaceMember.id)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == actor.workspace_id, User.email == email)
    )
    if already_member is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This user is already a member")
    token = new_token()
    invite = Invite(
        workspace_id=actor.workspace_id,
        email=email,
        role=role,
        clearance_rank=clearance_rank,
        token_hash=hash_token(token),
        invited_by_id=actor.user_id,
        expires_at=datetime.now(UTC) + timedelta(days=get_settings().invite_lifetime_days),
    )
    session.add(invite)
    await session.flush()
    return invite, token


async def get_pending_invite(session: AsyncSession, token: str, *, lock: bool = False) -> Invite:
    """The invite for this token if it can still be accepted, otherwise 404."""
    stmt = select(Invite).where(
        Invite.token_hash == hash_token(token),
        Invite.accepted_at.is_(None),
        Invite.expires_at > func.now(),
    )
    if lock:
        stmt = stmt.with_for_update()
    invite = await session.scalar(stmt)
    if invite is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found or no longer valid")
    return invite


async def accept_invite(session: AsyncSession, invite: Invite, user_id: uuid.UUID) -> None:
    already_member = await session.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == invite.workspace_id, WorkspaceMember.user_id == user_id
        )
    )
    if already_member is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already a member of this workspace")
    session.add(
        WorkspaceMember(
            workspace_id=invite.workspace_id,
            user_id=user_id,
            role=invite.role,
            clearance_rank=invite.clearance_rank,
        )
    )
    invite.accepted_at = datetime.now(UTC)
    await session.flush()


# --- Personal access tokens -------------------------------------------------


async def list_access_tokens(
    session: AsyncSession, user_id: uuid.UUID
) -> list[PersonalAccessToken]:
    tokens = await session.scalars(
        select(PersonalAccessToken)
        .where(PersonalAccessToken.user_id == user_id)
        .order_by(PersonalAccessToken.created_at.desc(), PersonalAccessToken.id)
    )
    return list(tokens)


async def create_access_token(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    name: str,
    workspace_id: uuid.UUID | None,
    read_only: bool,
    expires_at: datetime | None,
) -> tuple[PersonalAccessToken, str]:
    """Create a token and return it with its plain value, which is not stored."""
    token = new_token(PAT_PREFIX)
    pat = PersonalAccessToken(
        user_id=user_id,
        name=name,
        token_hash=hash_token(token),
        workspace_id=workspace_id,
        read_only=read_only,
        expires_at=expires_at,
    )
    session.add(pat)
    await session.flush()
    return pat, token


async def delete_access_token(
    session: AsyncSession, user_id: uuid.UUID, token_id: uuid.UUID
) -> None:
    pat = await session.scalar(
        select(PersonalAccessToken).where(
            PersonalAccessToken.id == token_id, PersonalAccessToken.user_id == user_id
        )
    )
    if pat is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Token not found")
    await session.delete(pat)
    await session.flush()
