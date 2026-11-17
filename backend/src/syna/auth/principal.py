"""Authentication: who is calling.

A request is authenticated either by the session cookie or by a personal
access token sent as ``Authorization: Bearer``. Both resolve to a
:class:`Principal`, which is all that ``syna.permissions`` needs to decide what
the caller can reach. Credentials of a deactivated account resolve to nobody.

A principal also says whether its credential satisfies the two-step
verification that a workspace can require (``two_step_verified``): a session
of an account with two-step verification on, or opened through single sign-on
(the identity provider is responsible for the second factor); a token of an
account with two-step verification on, or of an account without a password,
which signs in only through single sign-on.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request, status
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth.models import PersonalAccessToken, SessionMethod, User, UserSession
from syna.db import SessionDep
from syna.errors import ApiError, declares
from syna.security import PAT_PREFIX, hash_token

SESSION_COOKIE = "syna_session"

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_LAST_USED_RESOLUTION = timedelta(minutes=1)

_bearer = HTTPBearer(auto_error=False, description="Personal access token (`syna_pat_...`).")
_cookie = APIKeyCookie(name=SESSION_COOKIE, auto_error=False, description="Browser session.")


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller and the limits of the credential it used.

    The limits only ever narrow what the user can reach; ``syna.permissions``
    applies them.
    """

    user_id: uuid.UUID
    # Set when the credential is a token scoped to a single workspace.
    workspace_id: uuid.UUID | None = None
    read_only: bool = False
    # None for a browser session.
    token_id: uuid.UUID | None = None
    # Set when the token is limited to some projects.
    project_ids: frozenset[uuid.UUID] | None = None
    # Set when the token cannot read above a level.
    max_level_rank: int | None = None
    # Tokens only: whether the token reaches content restricted to an audience its
    # owner is in. A browser session always does.
    include_conversations: bool = False
    # Set for a browser session.
    session_id: uuid.UUID | None = None
    # Whether the credential satisfies a workspace that requires two-step verification.
    two_step_verified: bool = False


async def principal_from_session_token(session: AsyncSession, token: str) -> Principal | None:
    row = (
        await session.execute(
            select(
                UserSession.id,
                UserSession.user_id,
                or_(
                    UserSession.method == SessionMethod.OIDC,
                    User.two_step_enabled_at.is_not(None),
                ).label("two_step_verified"),
            )
            .join(User, User.id == UserSession.user_id)
            .where(
                UserSession.token_hash == hash_token(token),
                UserSession.expires_at > func.now(),
                User.is_active,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return Principal(
        user_id=row.user_id, session_id=row.id, two_step_verified=row.two_step_verified
    )


async def principal_of_user(session: AsyncSession, user_id: uuid.UUID) -> Principal:
    """The principal of background work done for a person (an import, a connection sync).

    It satisfies a workspace's two-step requirement as the person's own tokens do:
    when they have turned two-step verification on or sign in only with single sign-on.
    """
    verified = await session.scalar(
        select(or_(User.two_step_enabled_at.is_not(None), User.password_hash.is_(None))).where(
            User.id == user_id
        )
    )
    return Principal(user_id=user_id, two_step_verified=bool(verified))


async def principal_from_access_token(session: AsyncSession, token: str) -> Principal | None:
    """Resolve a personal access token and record its use."""
    if not token.startswith(PAT_PREFIX):
        return None
    row = (
        await session.execute(
            select(
                PersonalAccessToken,
                or_(User.two_step_enabled_at.is_not(None), User.password_hash.is_(None)),
            )
            .join(User, User.id == PersonalAccessToken.user_id)
            .where(
                PersonalAccessToken.token_hash == hash_token(token),
                or_(
                    PersonalAccessToken.expires_at.is_(None),
                    PersonalAccessToken.expires_at > func.now(),
                ),
                User.is_active,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    pat, two_step_verified = row
    now = datetime.now(UTC)
    if pat.last_used_at is None or now - pat.last_used_at > _LAST_USED_RESOLUTION:
        pat.last_used_at = now
        await session.commit()
    return Principal(
        user_id=pat.user_id,
        workspace_id=pat.workspace_id,
        read_only=pat.read_only,
        token_id=pat.id,
        project_ids=frozenset(pat.project_ids) if pat.project_ids is not None else None,
        max_level_rank=pat.max_level_rank,
        include_conversations=pat.include_conversations,
        two_step_verified=two_step_verified,
    )


async def still_valid(session: AsyncSession, principal: Principal) -> bool:
    """Whether the credential of a principal still authenticates, read again now.

    For work that outlasts the moment its request was authenticated (a model
    answering): a revoked token, an ended session or a deactivated account
    stops it before it hands anything further out.
    """
    if principal.token_id is not None:
        stmt = (
            select(PersonalAccessToken.id)
            .join(User, User.id == PersonalAccessToken.user_id)
            .where(
                PersonalAccessToken.id == principal.token_id,
                PersonalAccessToken.user_id == principal.user_id,
                or_(
                    PersonalAccessToken.expires_at.is_(None),
                    PersonalAccessToken.expires_at > func.now(),
                ),
            )
        )
    elif principal.session_id is not None:
        stmt = (
            select(UserSession.id)
            .join(User, User.id == UserSession.user_id)
            .where(
                UserSession.id == principal.session_id,
                UserSession.user_id == principal.user_id,
                UserSession.expires_at > func.now(),
            )
        )
    else:
        stmt = select(User.id).where(User.id == principal.user_id)
    return await session.scalar(stmt.where(User.is_active)) is not None


@declares(401, writes=(403,))
async def optional_principal(
    request: Request,
    session: SessionDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    cookie: Annotated[str | None, Depends(_cookie)],
) -> Principal | None:
    """The caller, or None when the request carries no valid session.

    A bearer token takes precedence over the cookie and must be valid.
    Read-only tokens are rejected on every mutating HTTP method.
    """
    principal = None
    if bearer is not None:
        principal = await principal_from_access_token(session, bearer.credentials)
        if principal is None:
            raise ApiError(
                status.HTTP_401_UNAUTHORIZED,
                "auth.invalid_token",
                "Invalid or expired access token",
                headers={"WWW-Authenticate": "Bearer"},
            )
    elif cookie:
        principal = await principal_from_session_token(session, cookie)
    if principal is None:
        return None
    if principal.read_only and request.method not in _SAFE_METHODS:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "auth.token_read_only", "This access token is read-only"
        )
    events.set_actor(principal.user_id, principal.token_id)
    return principal


@declares(401)
async def current_principal(
    principal: Annotated[Principal | None, Depends(optional_principal)],
) -> Principal:
    """The single authentication dependency of the API."""
    if principal is None:
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "auth.required", "Not authenticated")
    return principal


@declares(403)
async def session_principal(
    principal: Annotated[Principal, Depends(current_principal)],
) -> Principal:
    """For account-level endpoints that a token must not reach (for example, minting tokens)."""
    if principal.token_id is not None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )
    return principal


PrincipalDep = Annotated[Principal, Depends(current_principal)]
OptionalPrincipalDep = Annotated[Principal | None, Depends(optional_principal)]
SessionPrincipalDep = Annotated[Principal, Depends(session_principal)]
