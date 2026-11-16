import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth import service
from syna.auth.models import User
from syna.auth.principal import (
    SESSION_COOKIE,
    Principal,
    PrincipalDep,
    SessionPrincipalDep,
    optional_principal,
)
from syna.auth.schemas import (
    AuthStatus,
    InviteAccept,
    InviteInfo,
    LoginRequest,
    Me,
    SetupRequest,
    TokenCreate,
    TokenCreated,
    TokenOut,
    UserOut,
)
from syna.config import get_settings
from syna.db import SessionDep
from syna.workspaces import service as workspaces
from syna.workspaces.models import Workspace

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_lifetime_days * 24 * 60 * 60,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
    )


async def _me(session: AsyncSession, principal: Principal) -> Me:
    user = await session.get_one(User, principal.user_id)
    return Me(
        user=UserOut.model_validate(user),
        workspaces=await workspaces.list_workspaces(session, principal),
    )


async def _log_in(session: AsyncSession, response: Response, user_id: uuid.UUID) -> Me:
    """Open a browser session, commit, and return the profile of the user."""
    token = await service.create_session(session, user_id)
    await session.commit()
    _set_session_cookie(response, token)
    return await _me(session, Principal(user_id=user_id))


@router.get("/status")
async def auth_status(session: SessionDep) -> AuthStatus:
    return AuthStatus(setup_required=await service.setup_required(session))


@router.post("/setup", status_code=status.HTTP_201_CREATED)
async def setup(payload: SetupRequest, response: Response, session: SessionDep) -> Me:
    """Create the instance admin. Works only while the instance has no account."""
    await service.lock_setup(session)
    if not await service.setup_required(session):
        raise HTTPException(status.HTTP_409_CONFLICT, "The instance is already set up")
    user = await service.create_user(
        session,
        email=payload.email,
        name=payload.name,
        password=payload.password,
        is_instance_admin=True,
    )
    return await _log_in(session, response, user.id)


@router.post("/login")
async def login(payload: LoginRequest, response: Response, session: SessionDep) -> Me:
    user = await service.authenticate(session, payload.email, payload.password)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    return await _log_in(session, response, user.id)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: SessionDep) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await service.delete_session(session, token)
        await session.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me")
async def me(principal: PrincipalDep, session: SessionDep) -> Me:
    return await _me(session, principal)


# --- Invites ----------------------------------------------------------------


@router.get("/invites/{token}")
async def inspect_invite(token: str, session: SessionDep) -> InviteInfo:
    """Public: what an invite token gives access to."""
    invite = await service.get_pending_invite(session, token)
    workspace = await session.get_one(Workspace, invite.workspace_id)
    inviter = await session.get(User, invite.invited_by_id) if invite.invited_by_id else None
    return InviteInfo(
        workspace_name=workspace.name,
        email=invite.email,
        role=invite.role,
        invited_by_name=inviter.name if inviter else None,
        expires_at=invite.expires_at,
        account_exists=await service.get_user_by_email(session, invite.email) is not None,
    )


@router.post("/invites/{token}/accept")
async def accept_invite(
    token: str,
    payload: InviteAccept,
    response: Response,
    session: SessionDep,
    principal: Annotated[Principal | None, Depends(optional_principal)],
) -> Me:
    """Join the workspace of an invite.

    A logged-in user joins with their account. Otherwise a new account is created
    for the invited email with the given name and password, and logged in.
    """
    if principal is not None and principal.token_id is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This endpoint requires a browser session")
    invite = await service.get_pending_invite(session, token, lock=True)
    if principal is not None:
        await service.accept_invite(session, invite, principal.user_id)
        await session.commit()
        return await _me(session, principal)

    if await service.get_user_by_email(session, invite.email) is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "An account with this email already exists: log in to accept the invite",
        )
    if payload.name is None or payload.password is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Name and password are required to create the account",
        )
    user = await service.create_user(
        session, email=invite.email, name=payload.name, password=payload.password
    )
    await service.accept_invite(session, invite, user.id)
    return await _log_in(session, response, user.id)


# --- Personal access tokens -------------------------------------------------


@router.get("/tokens")
async def list_tokens(principal: SessionPrincipalDep, session: SessionDep) -> list[TokenOut]:
    tokens = await service.list_access_tokens(session, principal.user_id)
    return [TokenOut.model_validate(token) for token in tokens]


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
async def create_token(
    payload: TokenCreate, principal: SessionPrincipalDep, session: SessionDep
) -> TokenCreated:
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The expiry must be in the future"
        )
    if payload.workspace_id is not None:
        await permissions.require_workspace_access(session, principal, payload.workspace_id)
    pat, token = await service.create_access_token(
        session,
        principal.user_id,
        name=payload.name,
        workspace_id=payload.workspace_id,
        read_only=payload.read_only,
        expires_at=payload.expires_at,
    )
    await session.commit()
    return TokenCreated(**TokenOut.model_validate(pat).model_dump(), token=token)


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_token(
    token_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    await service.delete_access_token(session, principal.user_id, token_id)
    await session.commit()
