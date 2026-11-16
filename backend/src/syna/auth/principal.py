"""Authentication: who is calling.

A request is authenticated either by the session cookie or by a personal
access token sent as ``Authorization: Bearer``. Both resolve to a
:class:`Principal`, which is all that ``syna.permissions`` needs to decide what
the caller can reach.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken, UserSession
from syna.db import SessionDep
from syna.security import PAT_PREFIX, hash_token

SESSION_COOKIE = "syna_session"

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_LAST_USED_RESOLUTION = timedelta(minutes=1)

_bearer = HTTPBearer(auto_error=False, description="Personal access token (`syna_pat_...`).")
_cookie = APIKeyCookie(name=SESSION_COOKIE, auto_error=False, description="Browser session.")


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller and the limits of the credential it used."""

    user_id: uuid.UUID
    # Set when the credential is a token scoped to a single workspace.
    workspace_id: uuid.UUID | None = None
    read_only: bool = False
    # None for a browser session.
    token_id: uuid.UUID | None = None


async def principal_from_session_token(session: AsyncSession, token: str) -> Principal | None:
    user_id = await session.scalar(
        select(UserSession.user_id).where(
            UserSession.token_hash == hash_token(token), UserSession.expires_at > func.now()
        )
    )
    return Principal(user_id=user_id) if user_id else None


async def principal_from_access_token(session: AsyncSession, token: str) -> Principal | None:
    """Resolve a personal access token and record its use."""
    if not token.startswith(PAT_PREFIX):
        return None
    pat = await session.scalar(
        select(PersonalAccessToken).where(
            PersonalAccessToken.token_hash == hash_token(token),
            or_(
                PersonalAccessToken.expires_at.is_(None),
                PersonalAccessToken.expires_at > func.now(),
            ),
        )
    )
    if pat is None:
        return None
    now = datetime.now(UTC)
    if pat.last_used_at is None or now - pat.last_used_at > _LAST_USED_RESOLUTION:
        pat.last_used_at = now
        await session.commit()
    return Principal(
        user_id=pat.user_id,
        workspace_id=pat.workspace_id,
        read_only=pat.read_only,
        token_id=pat.id,
    )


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
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Invalid or expired access token",
                headers={"WWW-Authenticate": "Bearer"},
            )
    elif cookie:
        principal = await principal_from_session_token(session, cookie)
    if principal is not None and principal.read_only and request.method not in _SAFE_METHODS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This access token is read-only")
    return principal


async def current_principal(
    principal: Annotated[Principal | None, Depends(optional_principal)],
) -> Principal:
    """The single authentication dependency of the API."""
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return principal


async def session_principal(
    principal: Annotated[Principal, Depends(current_principal)],
) -> Principal:
    """For account-level endpoints that a token must not reach (for example, minting tokens)."""
    if principal.token_id is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This endpoint requires a browser session")
    return principal


PrincipalDep = Annotated[Principal, Depends(current_principal)]
SessionPrincipalDep = Annotated[Principal, Depends(session_principal)]
