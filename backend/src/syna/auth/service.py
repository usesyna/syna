"""Passwords, browser sessions and personal access tokens.

Two-step verification lives in ``syna.auth.two_step``.

Functions add and flush; the caller commits. Accounts are created by
``syna.auth.providers.provision_user``.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.agents.models import AgentRun
from syna.auth import passkeys
from syna.auth.models import (
    PersonalAccessToken,
    SessionMethod,
    TwoStepChallenge,
    User,
    UserSession,
)
from syna.auth.principal import confirmed_access_token
from syna.auth.token_locks import lock_tokens_for_change
from syna.config import get_settings
from syna.errors import ApiError
from syna.permissions import Principal
from syna.security import (
    OAUTH_ACCESS_PREFIX,
    PAT_PREFIX,
    hash_password,
    hash_token,
    new_token,
    verify_password,
)
from syna.workspaces.models import WorkspaceMember

# How recent a sign-in must be for a change that needs one.
RECENT_SIGN_IN = timedelta(minutes=10)


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == email))


async def check_password(session: AsyncSession, email: str, password: str) -> User | None:
    """The account with this email if the password is right. Says nothing about its status.

    The account is then locked until the caller commits and read again, status
    included: a password reset or a deactivation that committed during the check
    is seen, and one that comes later waits, then ends the session the caller
    is about to open.
    """
    user = await get_user_by_email(session, email)
    password_hash = user.password_hash if user else None
    if not await asyncio.to_thread(verify_password, password, password_hash) or user is None:
        return None
    current = await session.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None or current.password_hash != password_hash:
        return None
    return current


async def set_password(
    session: AsyncSession, user: User, password: str, *, keep_token: str | None = None
) -> int:
    """Replace the password and end the browser sessions of the user.

    The session of ``keep_token`` (the cookie of the caller) stays open; sign-ins
    waiting for their second step must start again, and so must the passkeys being
    added with the old password. Returns how many sessions ended.
    """
    user.password_hash = await asyncio.to_thread(hash_password, password)
    # Update (and lock) the account first, so a sign-in in progress either sees the
    # new password or opens its session before the sessions are ended.
    await session.flush()
    await session.execute(delete(TwoStepChallenge).where(TwoStepChallenge.user_id == user.id))
    await passkeys.forget_registrations(session, user.id)
    ended = await end_sessions(session, user.id, keep_token=keep_token)
    await session.flush()
    return ended


async def ensure_recent_sign_in(session: AsyncSession, principal: Principal) -> None:
    """Refuse a sensitive change from a session opened too long ago."""
    created_at = await session.scalar(
        select(UserSession.created_at).where(UserSession.id == principal.session_id)
    )
    if created_at is None or datetime.now(UTC) - created_at > RECENT_SIGN_IN:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.recent_sign_in_required",
            "Sign out and sign in again, then retry within ten minutes",
        )


async def revoke_credentials(session: AsyncSession, user_id: uuid.UUID) -> dict[str, int]:
    """End every session and revoke every token of a user. Returns how many of each."""
    await session.execute(delete(TwoStepChallenge).where(TwoStepChallenge.user_id == user_id))
    sessions = await session.execute(delete(UserSession).where(UserSession.user_id == user_id))
    token_ids = await lock_tokens_for_change(
        session, select(PersonalAccessToken.id).where(PersonalAccessToken.user_id == user_id)
    )
    revoked = (
        await session.execute(
            delete(PersonalAccessToken)
            .where(PersonalAccessToken.id.in_(list(token_ids)))
            .returning(
                PersonalAccessToken.id,
                PersonalAccessToken.workspace_id,
                PersonalAccessToken.name,
            )
        )
    ).all()
    for token_id, workspace_id, name in revoked:
        await events.emit(
            session,
            "token.revoke",
            workspace_id=workspace_id,
            target_type="token",
            target_id=token_id,
            metadata={"name": name, "user_id": user_id},
        )
    from syna.automations.service import pause_rules_of_agents

    # Also those of tokens deleted before, which nothing else reaches any more.
    await pause_rules_of_agents(session, user_id)
    return {"sessions": sessions.rowcount, "tokens": len(revoked)}


# --- Browser sessions -------------------------------------------------------


async def create_session(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    two_step: bool = False,
    method: SessionMethod = SessionMethod.PASSWORD,
) -> str:
    """Store a new session and return its token, the value of the cookie.

    ``two_step``: the person has just passed a second step.
    """
    token = new_token()
    now = datetime.now(UTC)
    session.add(
        UserSession(
            user_id=user_id,
            token_hash=hash_token(token),
            expires_at=now + timedelta(days=get_settings().session_lifetime_days),
            two_step_at=now if two_step else None,
            method=method,
        )
    )
    await session.flush()
    return token


async def list_sessions(session: AsyncSession, user_id: uuid.UUID) -> list[UserSession]:
    """The sessions of a user that have not expired, newest first."""
    rows = await session.scalars(
        select(UserSession)
        .where(UserSession.user_id == user_id, UserSession.expires_at > func.now())
        .order_by(UserSession.created_at.desc(), UserSession.id)
    )
    return list(rows)


async def end_sessions(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    session_id: uuid.UUID | None = None,
    keep_token: str | None = None,
) -> int:
    """End the sessions of a user: one of them, or all but the one of ``keep_token``.

    Returns how many ended.
    """
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if session_id is not None:
        stmt = stmt.where(UserSession.id == session_id)
    if keep_token is not None:
        stmt = stmt.where(UserSession.token_hash != hash_token(keep_token))
    return (await session.execute(stmt)).rowcount


async def delete_session(session: AsyncSession, token: str) -> uuid.UUID | None:
    """End the session of this token. Returns its user, or None if there was no session."""
    return await session.scalar(
        delete(UserSession)
        .where(UserSession.token_hash == hash_token(token))
        .returning(UserSession.user_id)
    )


# --- Personal access tokens -------------------------------------------------


async def list_access_tokens(
    session: AsyncSession, user_id: uuid.UUID
) -> list[PersonalAccessToken]:
    tokens = await session.scalars(
        select(PersonalAccessToken)
        .where(
            PersonalAccessToken.user_id == user_id,
            confirmed_access_token(),
            # The credential of an agent at work ends with its run (``syna.agents``).
            ~exists().where(AgentRun.token_id == PersonalAccessToken.id),
        )
        .order_by(PersonalAccessToken.created_at.desc(), PersonalAccessToken.id)
    )
    return list(tokens)


async def create_access_token(
    session: AsyncSession,
    principal: Principal,
    *,
    name: str,
    workspace_id: uuid.UUID | None,
    read_only: bool,
    expires_at: datetime | None,
    project_ids: list[uuid.UUID] | None,
    max_level_rank: int | None,
    include_conversations: bool = False,
    oauth: bool = False,
    linked: bool = False,
) -> tuple[PersonalAccessToken, str]:
    """Create a token and return it with its plain value, which is not stored.

    A token can only be limited to a workspace and to projects its owner reaches.
    With ``oauth`` it is the access token of an OAuth grant (``syna.oauth``), which the
    caller adds; ``linked`` says in the audit log that the grant is for another Syna server.
    """
    # Lock the account, and the memberships a bound token depends on, before the
    # checks: a concurrent deactivation, removal or suspension is either seen
    # below or waits, then revokes this token too.
    active = await session.scalar(
        select(User.id)
        .where(User.id == principal.user_id, User.is_active)
        .with_for_update(read=True)
    )
    if active is None:
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "auth.required", "Not authenticated")
    if workspace_id is not None or project_ids is not None:
        await session.execute(
            select(WorkspaceMember.id)
            .where(WorkspaceMember.user_id == principal.user_id)
            .with_for_update(read=True)
        )
    await ensure_may_connect(session, principal, workspace_id)
    if project_ids is not None:
        reachable = {
            access.project_id
            for access in await permissions.list_project_access(
                session, principal, workspace_id=workspace_id
            )
        }
        if not set(project_ids) <= reachable:
            raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
    token = new_token(OAUTH_ACCESS_PREFIX if oauth else PAT_PREFIX)
    pat = PersonalAccessToken(
        user_id=principal.user_id,
        name=name,
        token_hash=hash_token(token),
        # The access token of a grant changes every hour: no suffix to recognise it by.
        suffix=None if oauth else token[-4:],
        workspace_id=workspace_id,
        read_only=read_only,
        expires_at=expires_at,
        project_ids=sorted(set(project_ids)) if project_ids is not None else None,
        max_level_rank=max_level_rank,
        include_conversations=include_conversations,
    )
    session.add(pat)
    await session.flush()
    await events.emit(
        session,
        "token.create",
        workspace_id=workspace_id,
        target_type="token",
        target_id=pat.id,
        metadata={
            "name": name,
            "read_only": read_only,
            "project_ids": pat.project_ids,
            "max_level_rank": max_level_rank,
            "include_conversations": include_conversations,
            **({"oauth": True} if oauth else {}),
            **({"linked": True} if linked else {}),
        },
    )
    return pat, token


async def ensure_may_connect(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None
) -> None:
    """Refuse a token no workspace would let in (``Action.CONNECT_APPS``), guests included.
    Whether one lets it in is asked again each time it is used."""
    if workspace_id is not None:
        access = await permissions.require_workspace_access(session, principal, workspace_id)
        await permissions.ensure_may(session, access, permissions.Action.CONNECT_APPS)
        return
    reached = await permissions.list_workspace_access(session, principal, guests=True)
    for access in reached:
        if await permissions.is_allowed(session, access, permissions.Action.CONNECT_APPS):
            return
    if reached:
        raise await permissions.not_allowed(
            session, reached[0].workspace_id, permissions.Action.CONNECT_APPS
        )


async def automations_by_token(session: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """How many running rules of the user each of their tokens wrote."""
    from syna.automations.models import AutomationRule

    token_id = AutomationRule.envelope["token_id"].astext
    counts = await session.execute(
        select(token_id, func.count())
        .where(
            AutomationRule.owner_id == user_id,
            AutomationRule.envelope.is_not(None),
            AutomationRule.enabled,
            AutomationRule.paused_at.is_(None),
        )
        .group_by(token_id)
    )
    return {uuid.UUID(token): count for token, count in counts}


async def delete_access_token(
    session: AsyncSession,
    user_id: uuid.UUID,
    token_id: uuid.UUID,
    *,
    stop_automations: bool = False,
) -> None:
    """Revoke a token. The rules written with it go on within its limits, unless
    ``stop_automations`` pauses them too (``syna.automations.envelope``)."""
    pat = (
        await lock_tokens_for_change(
            session,
            select(PersonalAccessToken).where(
                PersonalAccessToken.id == token_id, PersonalAccessToken.user_id == user_id
            ),
        )
    ).one_or_none()
    if pat is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "token.not_found", "Token not found")
    from syna.messaging.models import ScheduledMessage, ScheduledState

    # The messages it scheduled are not sent any more (``syna.messaging.scheduled``).
    unsent = await session.scalar(
        select(func.count()).where(
            ScheduledMessage.token_id == token_id,
            ScheduledMessage.state == ScheduledState.PENDING,
        )
    )
    await session.delete(pat)
    await session.flush()
    await events.emit(
        session,
        "token.revoke",
        workspace_id=pat.workspace_id,
        target_type="token",
        target_id=token_id,
        metadata={
            "name": pat.name,
            "unsent_scheduled_messages": unsent or 0,
            "stop_automations": stop_automations,
        },
    )
