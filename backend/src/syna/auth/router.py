import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth import service
from syna.auth.models import User
from syna.auth.principal import (
    SESSION_COOKIE,
    OptionalPrincipalDep,
    Principal,
    PrincipalDep,
    SessionPrincipalDep,
)
from syna.auth.providers import Identity, local_provider, provision_user
from syna.auth.schemas import (
    AuthStatus,
    InviteAccept,
    InviteInfo,
    InviteInfoProject,
    LoginRequest,
    Me,
    PasswordChange,
    ProfileUpdate,
    SessionOut,
    SetupRequest,
    TokenCreate,
    TokenCreated,
    TokenOut,
    UserOut,
)
from syna.auth.throttle import login_throttle
from syna.config import get_settings
from syna.db import SessionDep
from syna.errors import ApiError, raise_on_unique, responses
from syna.instance import setup as instance_setup
from syna.security import hash_token
from syna.workspaces import invites
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, Workspace
from syna.workspaces.schemas import InviteProject

router = APIRouter(prefix="/auth", tags=["auth"])

# Arbitrary constant: serializes concurrent first-time setups.
_SETUP_LOCK_KEY = 7962001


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


def _local_identity(email: str, name: str) -> Identity:
    return Identity(provider=local_provider.key, subject=email, email=email, name=name)


async def _me(session: AsyncSession, principal: Principal) -> Me:
    user = await session.get_one(User, principal.user_id)
    return Me(
        user=UserOut.model_validate(user),
        workspaces=await workspaces.list_workspaces(session, principal),
    )


def _throttled(retry_after: int) -> ApiError:
    return ApiError(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "auth.throttled",
        "Too many failed sign-in attempts: try again later",
        params={"retry_after": retry_after},
        headers={"Retry-After": str(retry_after)},
    )


def _account_exists() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "invite.account_exists",
        "An account with this email already exists: log in to accept the invite",
    )


async def _log_in(session: AsyncSession, response: Response, user_id: uuid.UUID) -> Me:
    """Open a browser session, commit, and return the profile of the user."""
    token = await service.create_session(session, user_id)
    await session.commit()
    _set_session_cookie(response, token)
    return await _me(session, Principal(user_id=user_id))


@router.get("/status")
async def get_auth_status(session: SessionDep) -> AuthStatus:
    return AuthStatus(setup_required=await instance_setup.setup_required(session))


@router.post("/setup", status_code=status.HTTP_201_CREATED, responses=responses(403, 409))
async def set_up_instance(payload: SetupRequest, response: Response, session: SessionDep) -> Me:
    """Create the instance admin. Works only while the instance has no account."""
    # Only one request at a time can get past the check below.
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _SETUP_LOCK_KEY})
    if not await instance_setup.setup_required(session):
        raise ApiError(
            status.HTTP_409_CONFLICT, "setup.already_done", "The instance is already set up"
        )
    if not await instance_setup.verify_setup_token(session, payload.setup_token):
        await events.emit(
            session, "instance.setup", outcome="failure", metadata={"reason": "invalid_token"}
        )
        await session.commit()
        raise ApiError(status.HTTP_403_FORBIDDEN, "setup.invalid_token", "Invalid setup token")
    user = await provision_user(
        session,
        _local_identity(payload.email, payload.name),
        {"password": payload.password, "instance_admin": True},
    )
    await instance_setup.complete_setup(session)
    await events.emit(
        session, "instance.setup", actor_user_id=user.id, target_type="user", target_id=user.id
    )
    return await _log_in(session, response, user.id)


@router.post("/login", responses=responses(401, 403, 429))
async def login(payload: LoginRequest, response: Response, session: SessionDep) -> Me:
    """Sign in with email and password. Repeated failures are throttled (429)."""
    ip = events.request_context().ip
    retry_after = login_throttle.attempt(payload.email, ip)
    if retry_after is not None:
        raise _throttled(retry_after)

    async def refuse(reason: str, error: HTTPException, user: User | None) -> HTTPException:
        await events.emit(
            session,
            "auth.sign_in",
            outcome="failure",
            actor_user_id=user.id if user else None,
            metadata={"email": payload.email, "reason": reason},
        )
        await session.commit()
        return error

    user = await service.check_password(session, payload.email, payload.password)
    if user is None:
        raise await refuse(
            "invalid_credentials",
            ApiError(
                status.HTTP_401_UNAUTHORIZED,
                "auth.invalid_credentials",
                "Invalid email or password",
            ),
            None,
        )
    try:
        await provision_user(session, _local_identity(user.email, user.name))
    except HTTPException as error:
        raise await refuse("deactivated", error, user) from None
    login_throttle.record_success(payload.email, ip)
    await events.emit(session, "auth.sign_in", actor_user_id=user.id)
    return await _log_in(session, response, user.id)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: SessionDep) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        user_id = await service.delete_session(session, token)
        if user_id is not None:
            await events.emit(session, "auth.sign_out", actor_user_id=user_id)
        await session.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me")
async def get_me(principal: PrincipalDep, session: SessionDep) -> Me:
    return await _me(session, principal)


# --- Profile and sessions ---------------------------------------------------


@router.patch("/me")
async def update_profile(
    payload: ProfileUpdate, principal: SessionPrincipalDep, session: SessionDep
) -> Me:
    """Change the name or the preferred language of the caller."""
    user = await session.get_one(User, principal.user_id)
    changes = {}
    if payload.name is not None and payload.name != user.name:
        changes["name"] = {"from": user.name, "to": payload.name}
        user.name = payload.name
    if "language" in payload.model_fields_set and payload.language != user.language:
        changes["language"] = {"from": user.language, "to": payload.language}
        user.language = payload.language
    if changes:
        await session.flush()
        await events.emit(
            session,
            "user.update_profile",
            target_type="user",
            target_id=user.id,
            metadata={"changes": changes},
        )
        await session.commit()
    return await _me(session, principal)


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT, responses=responses(429))
async def change_password(
    payload: PasswordChange, request: Request, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Replace the password of the caller and end their other sessions.

    The current password is checked and throttled like a sign-in.
    """
    email = await session.scalar(select(User.email).where(User.id == principal.user_id))
    ip = events.request_context().ip
    retry_after = login_throttle.attempt(email, ip)
    if retry_after is not None:
        raise _throttled(retry_after)
    user = await service.check_password(session, email, payload.current_password)
    if user is None:
        await events.emit(
            session,
            "user.change_password",
            outcome="failure",
            target_type="user",
            target_id=principal.user_id,
            metadata={"reason": "wrong_password"},
        )
        await session.commit()
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "auth.wrong_password",
            "The current password is not right",
        )
    login_throttle.record_success(email, ip)
    ended = await service.set_password(
        session, user, payload.new_password, keep_token=request.cookies.get(SESSION_COOKIE)
    )
    await events.emit(
        session,
        "user.change_password",
        target_type="user",
        target_id=user.id,
        metadata={"ended_sessions": ended},
    )
    await session.commit()


@router.get("/sessions")
async def list_sessions(
    request: Request, principal: SessionPrincipalDep, session: SessionDep
) -> list[SessionOut]:
    """The browser sessions of the caller that have not expired, newest first."""
    token = request.cookies.get(SESSION_COOKIE)
    current = hash_token(token) if token else None
    return [
        SessionOut(
            id=row.id,
            created_at=row.created_at,
            expires_at=row.expires_at,
            current=row.token_hash == current,
        )
        for row in await service.list_sessions(session, principal.user_id)
    ]


@router.delete(
    "/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404)
)
async def end_session(
    session_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """End one session of the caller, for example on a lost device."""
    if not await service.end_sessions(session, principal.user_id, session_id=session_id):
        raise ApiError(status.HTTP_404_NOT_FOUND, "session.not_found", "Session not found")
    await events.emit(session, "session.end", target_type="session", target_id=session_id)
    await session.commit()


@router.delete("/sessions", status_code=status.HTTP_204_NO_CONTENT)
async def end_other_sessions(
    request: Request, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """End every session of the caller except the one making this request."""
    ended = await service.end_sessions(
        session, principal.user_id, keep_token=request.cookies.get(SESSION_COOKIE)
    )
    await events.emit(
        session,
        "session.end_others",
        target_type="user",
        target_id=principal.user_id,
        metadata={"ended_sessions": ended},
    )
    await session.commit()


# --- Invites ----------------------------------------------------------------


@router.get("/invites/{token}", responses=responses(404))
async def inspect_invite(token: str, session: SessionDep) -> InviteInfo:
    """Public: what an invite token gives access to."""
    invite = await invites.get_pending_invite(session, token)
    workspace = await session.get_one(Workspace, invite.workspace_id)
    inviter = await session.get(User, invite.invited_by_id) if invite.invited_by_id else None
    # Projects deleted since the invite was sent are left out.
    granted = [InviteProject.model_validate(entry) for entry in invite.project_memberships]
    names = dict(
        (
            await session.execute(
                select(Project.id, Project.name).where(
                    Project.workspace_id == invite.workspace_id,
                    Project.id.in_([entry.project_id for entry in granted]),
                )
            )
        ).all()
    )
    return InviteInfo(
        workspace_id=workspace.id,
        workspace_slug=workspace.slug,
        workspace_name=workspace.name,
        email=invite.email,
        role=invite.role,
        projects=[
            InviteInfoProject(id=entry.project_id, name=names[entry.project_id], role=entry.role)
            for entry in granted
            if entry.project_id in names
        ],
        invited_by_name=inviter.name if inviter else None,
        expires_at=invite.expires_at,
        account_exists=await service.get_user_by_email(session, invite.email) is not None,
    )


@router.post("/invites/{token}/accept", responses=responses(403, 404, 409))
async def accept_invite(
    token: str,
    payload: InviteAccept,
    response: Response,
    session: SessionDep,
    principal: OptionalPrincipalDep,
) -> Me:
    """Join the workspace of an invite.

    A logged-in user joins with their account, which must have the invited
    email. Otherwise a new account is created for the invited email with the
    given name and password, and logged in.
    """
    if principal is not None and principal.token_id is not None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )
    invite = await invites.get_pending_invite(session, token, lock=True)
    if principal is not None:
        user = await session.get_one(User, principal.user_id)
        await invites.accept_invite(session, invite, user)
        await session.commit()
        return await _me(session, principal)

    if await service.get_user_by_email(session, invite.email) is not None:
        raise _account_exists()
    if payload.name is None or payload.password is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invite.account_details_required",
            "Name and password are required to create the account",
        )
    # Two invites of the same new person can be accepted at the same time.
    with raise_on_unique({"uq_users_email": _account_exists}):
        user = await provision_user(
            session, _local_identity(invite.email, payload.name), {"password": payload.password}
        )
    await invites.accept_invite(session, invite, user)
    return await _log_in(session, response, user.id)


# --- Personal access tokens -------------------------------------------------


@router.get("/tokens")
async def list_tokens(principal: SessionPrincipalDep, session: SessionDep) -> list[TokenOut]:
    tokens = await service.list_access_tokens(session, principal.user_id)
    return [TokenOut.model_validate(token) for token in tokens]


@router.post("/tokens", status_code=status.HTTP_201_CREATED, responses=responses(404))
async def create_token(
    payload: TokenCreate, principal: SessionPrincipalDep, session: SessionDep
) -> TokenCreated:
    """Create a personal access token, optionally limited to a workspace, projects or a level."""
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "token.expiry_in_past",
            "The expiry must be in the future",
        )
    pat, token = await service.create_access_token(
        session,
        principal,
        name=payload.name,
        workspace_id=payload.workspace_id,
        read_only=payload.read_only,
        expires_at=payload.expires_at,
        project_ids=payload.project_ids,
        max_level_rank=payload.max_level_rank,
        conversations=payload.conversations,
        include_conversations=payload.include_conversations,
    )
    await session.commit()
    return TokenCreated(**TokenOut.model_validate(pat).model_dump(), token=token)


@router.delete(
    "/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404)
)
async def revoke_token(
    token_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    await service.delete_access_token(session, principal.user_id, token_id)
    await session.commit()
