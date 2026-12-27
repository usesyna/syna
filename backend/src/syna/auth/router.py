import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import false, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.auth import app_access, app_routes, passkey_routes, service, sso, two_step
from syna.auth.app_routes import ForApp
from syna.auth.models import SessionMethod, User
from syna.auth.principal import (
    SESSION_COOKIE,
    OptionalPrincipalDep,
    Principal,
    PrincipalDep,
    SessionPrincipalDep,
    principal_from_app_token,
    principal_from_session_token,
)
from syna.auth.providers import Identity, local_provider, provision_user
from syna.auth.schemas import (
    AuthStatus,
    IdentityProviderOption,
    InviteAccept,
    InviteInfo,
    InviteInfoProject,
    LoginRequest,
    Me,
    PasswordChange,
    ProfileUpdate,
    RecoveryCodes,
    SessionApp,
    SessionOut,
    SetupRequest,
    TokenCreate,
    TokenCreated,
    TokenOut,
    TwoStepChange,
    TwoStepCode,
    TwoStepLogin,
    TwoStepRequiredWorkspace,
    TwoStepSetup,
    TwoStepSetupStart,
    TwoStepStatus,
    UserOut,
)
from syna.auth.throttle import login_throttle
from syna.config import get_settings
from syna.db import ONLY_READS, SessionDep
from syna.errors import ApiError, raise_on_unique, responses
from syna.instance import setup as instance_setup
from syna.oauth.models import OAuthGrant
from syna.realtime.hub import current_cursor
from syna.workspaces import invites
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, ProjectVisibility, Role, Workspace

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
    held = await permissions.workspaces_requiring_two_step(session, principal)
    names = await session.execute(
        select(Workspace.id, Workspace.name).where(Workspace.id.in_(held)).order_by(Workspace.name)
    )
    return Me(
        user=UserOut.model_validate(user),
        workspaces=await workspaces.list_workspaces(session, principal),
        workspaces_requiring_two_step=[
            TwoStepRequiredWorkspace(id=row.id, name=row.name) for row in names
        ],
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


async def _log_in(
    session: AsyncSession,
    response: Response,
    user_id: uuid.UUID,
    *,
    two_step: bool = False,
    method: SessionMethod = SessionMethod.PASSWORD,
    for_app: str | None = None,
) -> Me:
    """Open a browser session, commit, and return the profile of the user."""
    token = await service.create_session(
        session, user_id, two_step=two_step, method=method, for_app=for_app
    )
    await session.commit()
    _set_session_cookie(response, token)
    principal = await principal_from_session_token(session, token)
    return await _me(session, principal or Principal(user_id=user_id))


def _code_key(email: str) -> str:
    """Throttle key of second-step codes: a correct password does not clear their failures."""
    return f"two-step:{email}"


async def _check_own_password(
    session: AsyncSession, principal: Principal, password: str, action: str
) -> User:
    """The caller's account, locked, if ``password`` is theirs. Throttled like a sign-in.

    A wrong password is recorded as a failure of ``action``.
    """
    email = await session.scalar(select(User.email).where(User.id == principal.user_id))
    ip = events.request_context().ip
    retry_after = login_throttle.attempt(email, ip)
    if retry_after is not None:
        raise _throttled(retry_after)
    user = await service.check_password(session, email, password)
    if user is None:
        await events.emit(
            session,
            action,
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
    return user


async def _check_own_code(
    session: AsyncSession, user: User, code: str, action: str
) -> two_step.Method:
    """Check a second-step code of the caller (``user`` locked). Throttled like a sign-in."""
    key, ip = _code_key(user.email), events.request_context().ip
    retry_after = login_throttle.attempt(key, ip)
    if retry_after is not None:
        raise _throttled(retry_after)
    method = await two_step.verify(session, user, code)
    if method is None:
        await events.emit(
            session,
            action,
            outcome="failure",
            target_type="user",
            target_id=user.id,
            metadata={"reason": "invalid_code"},
        )
        await session.commit()
        raise _invalid_code(status.HTTP_422_UNPROCESSABLE_CONTENT)
    login_throttle.record_success(key, ip)
    return method


async def reconfirm(
    session: AsyncSession,
    principal: Principal,
    *,
    password: str | None,
    code: str | None,
    action: str,
) -> None:
    """The caller proves again who they are before a change to another account.

    Their password (an account without one: a sign-in in the last ten minutes)
    and, with two-step verification on, a code now or a second step confirmed
    in the last ten minutes. Failures are throttled and audited like a sign-in.
    """
    has_password = await session.scalar(
        select(User.password_hash.is_not(None)).where(User.id == principal.user_id)
    )
    if has_password:
        if not password:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "auth.reconfirmation_required",
                "Enter your password to confirm this change",
            )
        user = await _check_own_password(session, principal, password, action)
    else:
        await service.ensure_recent_sign_in(session, principal)
        user = await two_step.lock_user(session, principal.user_id)
    if not user.two_step_enabled:
        return
    if code:
        await _check_own_code(session, user, code, action)
    else:
        await two_step.ensure_recently_confirmed(session, principal)


def _invalid_code(status_code: int) -> ApiError:
    return ApiError(
        status_code,
        "auth.invalid_code",
        "This code is not valid: enter the current code from your authenticator app, "
        "or an unused recovery code",
    )


@router.get("/status")
async def get_auth_status(session: SessionDep) -> AuthStatus:
    return AuthStatus(
        setup_required=await instance_setup.setup_required(session),
        identity_providers=[
            IdentityProviderOption(id=provider.id, name=provider.name)
            for provider in await sso.list_providers(session, enabled_only=True)
        ],
    )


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
async def login(
    payload: LoginRequest, response: Response, session: SessionDep, for_app: ForApp = None
) -> Me:
    """Sign in with email and password. Repeated failures are throttled (429).

    An account with two-step verification gets no session yet: the answer is
    401 ``auth.two_step_required`` with ``params.challenge`` (and its
    ``expires_at``), to send with a code to ``POST /auth/login/two-step``.
    """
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
    if user.two_step_enabled:
        challenge, expires_at = await two_step.create_challenge(session, user.id)
        await session.commit()
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "auth.two_step_required",
            "Enter the code from your authenticator app",
            params={"challenge": challenge, "expires_at": expires_at},
        )
    await events.emit(session, "auth.sign_in", actor_user_id=user.id)
    return await _log_in(session, response, user.id, for_app=for_app)


@router.post("/login/two-step", responses=responses(401, 403, 429))
async def login_two_step(
    payload: TwoStepLogin, response: Response, session: SessionDep, for_app: ForApp = None
) -> Me:
    """Second step of a sign-in: the challenge and a code (or a recovery code) open the session.

    A wrong code answers 401 ``auth.invalid_code`` and the same challenge can be
    tried again; failures are throttled per account and per address (429). An
    expired or used challenge answers 401 ``auth.two_step_challenge_invalid``:
    sign in again with the password.
    """
    challenge = await two_step.get_challenge(session, payload.challenge)
    if challenge is None:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "auth.two_step_challenge_invalid",
            "This sign-in has expired: enter your email and password again",
        )
    user = await two_step.lock_user(session, challenge.user_id)
    if not user.is_active:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "auth.account_deactivated", "This account is deactivated"
        )
    key, ip = _code_key(user.email), events.request_context().ip
    retry_after = login_throttle.attempt(key, ip)
    if retry_after is not None:
        raise _throttled(retry_after)
    method = await two_step.verify(session, user, payload.code)
    # Single use: of two requests with valid codes, only the one that deletes it signs in.
    used = method is not None and await two_step.use_challenge(session, challenge)
    if not used:
        await events.emit(
            session,
            "auth.sign_in",
            outcome="failure",
            actor_user_id=user.id,
            metadata={"email": user.email, "reason": "invalid_code"},
        )
        await session.commit()
        raise _invalid_code(status.HTTP_401_UNAUTHORIZED)
    login_throttle.record_success(key, ip)
    metadata: dict[str, object] = {"two_step": method}
    if method == "recovery_code":
        metadata["recovery_codes_left"] = await two_step.recovery_codes_left(session, user.id)
    await events.emit(session, "auth.sign_in", actor_user_id=user.id, metadata=metadata)
    return await _log_in(session, response, user.id, two_step=True, for_app=for_app)


# --- Single sign-on ---------------------------------------------------------


def _sso_redirect(url: str) -> RedirectResponse:
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    response.delete_cookie(sso.FLOW_COOKIE, path=sso.FLOW_COOKIE_PATH)
    return response


@router.get(
    "/oidc/{provider_id}/start",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
)
async def start_single_sign_on(
    provider_id: uuid.UUID,
    session: SessionDep,
    next_path: Annotated[str | None, Query(alias="next", max_length=2000)] = None,
) -> RedirectResponse:
    """Navigate the browser here to sign in with an identity provider.

    Redirects to the provider, which sends the browser back to the callback.
    ``next`` is the path of the app to land on afterwards. When the provider
    cannot be used, redirects to ``/login?sso_error=<code>``.
    """
    try:
        url, flow = await sso.begin(session, provider_id, next_path)
    except sso.OidcError as failure:
        return _sso_redirect(sso.login_url(failure.code))
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        sso.FLOW_COOKIE,
        flow,
        max_age=sso.FLOW_LIFETIME,
        path=sso.FLOW_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=get_settings().secure_cookies,
    )
    return response


@router.get(
    "/oidc/callback",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
)
async def complete_single_sign_on(
    request: Request,
    session: SessionDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """The redirect URI registered at the identity providers.

    On success the browser gets a session and lands on the app; otherwise it
    lands on ``/login?sso_error=<code>``.
    """
    provider_id = None
    try:
        flow = sso.read_flow(request.cookies.get(sso.FLOW_COOKIE), state)
        provider_id = flow["provider_id"]
        if error or not code:
            raise sso.OidcError(
                "oidc.provider_error", "The identity provider did not complete the sign-in"
            )
        provider, user = await sso.complete(session, flow, code)
    except (sso.OidcError, ApiError) as failure:
        await session.rollback()
        await events.emit(
            session,
            "auth.sign_in",
            outcome="failure",
            metadata={
                "provider": "oidc",
                "identity_provider_id": provider_id,
                "reason": failure.code,
            },
        )
        await session.commit()
        return _sso_redirect(sso.login_url(failure.code))
    token = await service.create_session(
        session, user.id, method=SessionMethod.OIDC, for_app=app_access.asked_by(flow.get("next"))
    )
    await events.emit(
        session,
        "auth.sign_in",
        actor_user_id=user.id,
        metadata={"provider": "oidc", "identity_provider_id": provider.id},
    )
    await session.commit()
    response = _sso_redirect(sso.app_url(flow.get("next")))
    _set_session_cookie(response, token)
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: SessionDep) -> None:
    """End the session of the cookie, whatever else comes with it, or else the one of the app."""
    cookie = request.cookies.get(SESSION_COOKIE)
    principal = await principal_from_session_token(session, cookie) if cookie else None
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if principal is None and scheme.lower() == "bearer":
        principal = await principal_from_app_token(session, token.strip())
    if principal is not None:
        await service.end_sessions(session, principal.user_id, session_id=principal.session_id)
        await events.emit(session, "auth.sign_out", actor_user_id=principal.user_id)
        await session.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get(
    "/me",
    dependencies=ONLY_READS,
    responses={
        200: {
            "headers": {
                "Syna-Realtime-Cursor": {
                    "schema": {"type": "string"},
                    "description": "Opaque event cursor from before the profile and startup reads.",
                }
            }
        }
    },
)
async def get_me(principal: PrincipalDep, session: SessionDep, response: Response) -> Me:
    response.headers["Syna-Realtime-Cursor"] = await current_cursor(session)
    return await _me(session, principal)


# --- Profile and sessions ---------------------------------------------------


@router.patch("/me")
async def update_profile(
    payload: ProfileUpdate, principal: SessionPrincipalDep, session: SessionDep
) -> Me:
    """Change the name, the preferred language, the text size or the time zone of the caller."""
    user = await session.get_one(User, principal.user_id)
    changes = {}
    if payload.name is not None and payload.name != user.name:
        changes["name"] = {"from": user.name, "to": payload.name}
        user.name = payload.name
    if "language" in payload.model_fields_set and payload.language != user.language:
        changes["language"] = {"from": user.language, "to": payload.language}
        user.language = payload.language
    if payload.text_size is not None and payload.text_size != user.text_size:
        changes["text_size"] = {"from": user.text_size, "to": payload.text_size}
        user.text_size = payload.text_size
    moved = payload.time_zone is not None and payload.time_zone != user.time_zone
    if moved:
        # Told by the device, not chosen: kept without a line in the audit log.
        user.time_zone = payload.time_zone
    if changes:
        await session.flush()
        await events.emit(
            session,
            "user.update_profile",
            target_type="user",
            target_id=user.id,
            metadata={"changes": changes},
        )
    if changes or moved:
        await session.commit()
    return await _me(session, principal)


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT, responses=responses(429))
async def change_password(
    payload: PasswordChange, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Replace the password of the caller and end their other sessions.

    The current password is checked and throttled like a sign-in. With two-step
    verification on, a second step must have been confirmed recently
    (``POST /auth/two-step/confirm``).

    An account created through single sign-on has no password: its owner sets
    one without ``current_password``, from a session opened in the last ten
    minutes (otherwise 403 ``auth.recent_sign_in_required``).
    """
    user = await two_step.lock_user(session, principal.user_id)
    if not user.has_password:
        await service.ensure_recent_sign_in(session, principal)
        action = "user.set_password"
    else:
        await two_step.ensure_recently_confirmed(session, principal)
        user = await _check_own_password(
            session, principal, payload.current_password or "", "user.change_password"
        )
        action = "user.change_password"
    ended = await service.set_password(
        session, user, payload.new_password, keep_id=principal.session_id
    )
    await events.emit(
        session,
        action,
        target_type="user",
        target_id=user.id,
        metadata={"ended_sessions": ended},
    )
    await session.commit()


@router.get("/sessions")
async def list_sessions(principal: SessionPrincipalDep, session: SessionDep) -> list[SessionOut]:
    """The browsers and the devices with the app the caller is signed in on, newest first."""
    return [
        SessionOut(
            id=row.id,
            created_at=row.created_at,
            expires_at=row.expires_at,
            method=row.method,
            current=row.id == principal.session_id,
            app=SessionApp.model_validate(device) if device else None,
        )
        for row, device in await service.list_sessions(session, principal.user_id)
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
async def end_other_sessions(principal: SessionPrincipalDep, session: SessionDep) -> None:
    """End every session of the caller except the one making this request."""
    ended = await service.end_sessions(session, principal.user_id, keep_id=principal.session_id)
    await events.emit(
        session,
        "session.end_others",
        target_type="user",
        target_id=principal.user_id,
        metadata={"ended_sessions": ended},
    )
    await session.commit()


# --- Two-step verification -------------------------------------------------


@router.get("/two-step")
async def get_two_step(principal: SessionPrincipalDep, session: SessionDep) -> TwoStepStatus:
    user = await session.get_one(User, principal.user_id)
    return TwoStepStatus(
        enabled=user.two_step_enabled,
        enabled_at=user.two_step_enabled_at,
        recovery_codes_left=await two_step.recovery_codes_left(session, user.id),
    )


@router.post("/two-step/setup", responses=responses(409, 429))
async def start_two_step_setup(
    payload: TwoStepSetupStart, principal: SessionPrincipalDep, session: SessionDep
) -> TwoStepSetup:
    """Start turning on two-step verification: a new secret for the authenticator app.

    Nothing changes for signing in until ``POST /auth/two-step/enable`` gets a
    valid code. Starting again replaces the secret.
    """
    if not await session.scalar(
        select(User.password_hash.is_not(None)).where(User.id == principal.user_id)
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "two_step.password_required",
            "Set a password first: two-step verification protects signing in with it",
        )
    user = await _check_own_password(session, principal, payload.password, "two_step.start_setup")
    secret, uri = await two_step.start_setup(session, user)
    await events.emit(session, "two_step.start_setup", target_type="user", target_id=user.id)
    await session.commit()
    return TwoStepSetup(secret=secret, otpauth_uri=uri)


@router.post("/two-step/enable", responses=responses(409, 422, 429))
async def enable_two_step(
    payload: TwoStepCode, principal: SessionPrincipalDep, session: SessionDep
) -> RecoveryCodes:
    """Turn on two-step verification with a code of the new secret. Returns the recovery codes."""
    user = await two_step.lock_user(session, principal.user_id)
    key, ip = _code_key(user.email), events.request_context().ip
    retry_after = login_throttle.attempt(key, ip)
    if retry_after is not None:
        raise _throttled(retry_after)
    codes = await two_step.enable(session, user, payload.code.strip())
    if codes is None:
        await events.emit(
            session,
            "two_step.enable",
            outcome="failure",
            target_type="user",
            target_id=user.id,
            metadata={"reason": "invalid_code"},
        )
        await session.commit()
        raise _invalid_code(status.HTTP_422_UNPROCESSABLE_CONTENT)
    login_throttle.record_success(key, ip)
    if principal.session_id is not None:
        await two_step.confirm_session(session, principal.session_id)
    await events.emit(session, "two_step.enable", target_type="user", target_id=user.id)
    await session.commit()
    return RecoveryCodes(recovery_codes=codes)


def _not_enabled() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT, "two_step.not_enabled", "Two-step verification is off"
    )


@router.post(
    "/two-step/disable", status_code=status.HTTP_204_NO_CONTENT, responses=responses(409, 429)
)
async def disable_two_step(
    payload: TwoStepChange, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Turn off two-step verification. Needs the password and a code (or a recovery code)."""
    if not await session.scalar(
        select(User.two_step_enabled_at.is_not(None)).where(User.id == principal.user_id)
    ):
        raise _not_enabled()
    user = await _check_own_password(session, principal, payload.password, "two_step.disable")
    await _check_own_code(session, user, payload.code, "two_step.disable")
    await two_step.disable(session, user)
    await events.emit(session, "two_step.disable", target_type="user", target_id=user.id)
    await session.commit()


@router.post("/two-step/recovery-codes", responses=responses(409, 429))
async def regenerate_recovery_codes(
    payload: TwoStepChange, principal: SessionPrincipalDep, session: SessionDep
) -> RecoveryCodes:
    """Replace every recovery code. Needs the password and a code (or a recovery code)."""
    if not await session.scalar(
        select(User.two_step_enabled_at.is_not(None)).where(User.id == principal.user_id)
    ):
        raise _not_enabled()
    action = "two_step.regenerate_recovery_codes"
    user = await _check_own_password(session, principal, payload.password, action)
    await _check_own_code(session, user, payload.code, action)
    codes = await two_step.regenerate_recovery_codes(session, user)
    await events.emit(session, action, target_type="user", target_id=user.id)
    await session.commit()
    return RecoveryCodes(recovery_codes=codes)


@router.post(
    "/two-step/confirm", status_code=status.HTTP_204_NO_CONTENT, responses=responses(409, 429)
)
async def confirm_two_step(
    payload: TwoStepCode, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Confirm a code in this session, for the changes that need a recent second step.

    They answer 403 ``auth.two_step_confirmation_required`` without one; a
    confirmation lasts ten minutes.
    """
    user = await two_step.lock_user(session, principal.user_id)
    if not user.two_step_enabled:
        raise _not_enabled()
    await _check_own_code(session, user, payload.code, "two_step.confirm")
    assert principal.session_id is not None
    await two_step.confirm_session(session, principal.session_id)
    await session.commit()


# --- Invites ----------------------------------------------------------------


@router.get("/invites/{token}", responses=responses(404))
async def inspect_invite(token: str, session: SessionDep) -> InviteInfo:
    """Public: what an invite token gives access to."""
    invite = await invites.get_pending_invite(session, token)
    workspace = await session.get_one(Workspace, invite.workspace_id)
    inviter = await session.get(User, invite.invited_by_id) if invite.invited_by_id else None
    # Projects deleted since the invite was sent are left out.
    given = await invites.given(session, invite)
    granted = given.projects
    names = dict(
        (
            await session.execute(
                select(Project.id, Project.name).where(
                    Project.workspace_id == invite.workspace_id,
                    Project.id.in_([entry.project_id for entry in granted]),
                    permissions.active_project(Project.id),
                )
            )
        ).all()
    )
    others = select(func.count()).where(
        Project.workspace_id == invite.workspace_id,
        Project.id.not_in(names),
        permissions.active_project(Project.id),
    )
    if invite.role not in (Role.OWNER, Role.ADMIN):
        others = others.where(Project.visibility == ProjectVisibility.WORKSPACE)
        if not invite.all_projects:
            others = others.where(false())
    return InviteInfo(
        all_projects=invite.all_projects and invite.role is not Role.GUEST,
        is_external=invite.is_external,
        open_projects=0 if invite.role is Role.GUEST else await session.scalar(others) or 0,
        workspace_id=workspace.id,
        workspace_slug=workspace.slug,
        workspace_name=workspace.name,
        email=invite.email,
        role=given.role,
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
            session,
            _local_identity(invite.email, payload.name),
            # A guest takes part in some conversations: no personal workspace of their own.
            {"password": payload.password, "personal_workspace": invite.role is not Role.GUEST},
        )
    await invites.accept_invite(session, invite, user)
    return await _log_in(session, response, user.id)


# --- Personal access tokens -------------------------------------------------


@router.get("/tokens")
async def list_tokens(principal: SessionPrincipalDep, session: SessionDep) -> list[TokenOut]:
    tokens = await service.list_access_tokens(session, principal.user_id)
    oauth = set(
        await session.scalars(
            select(OAuthGrant.token_id).where(
                OAuthGrant.token_id.in_([token.id for token in tokens])
            )
        )
    )
    running = await service.automations_by_token(session, principal.user_id)
    return [
        TokenOut.model_validate(token).model_copy(
            update={"oauth": token.id in oauth, "automations": running.get(token.id, 0)}
        )
        for token in tokens
    ]


@router.post("/tokens", status_code=status.HTTP_201_CREATED, responses=responses(404))
async def create_token(
    payload: TokenCreate, principal: SessionPrincipalDep, session: SessionDep
) -> TokenCreated:
    """Create a personal access token, optionally limited to a workspace, projects or a level.

    With two-step verification on, a second step must have been confirmed
    recently (``POST /auth/two-step/confirm``).
    """
    await two_step.ensure_recently_confirmed(session, principal)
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
        include_conversations=payload.include_conversations,
    )
    await session.commit()
    return TokenCreated(**TokenOut.model_validate(pat).model_dump(), token=token)


@router.delete(
    "/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(404)
)
async def revoke_token(
    token_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
    stop_automations: bool = False,
) -> None:
    """Revoke a token. The automations written with it go on, within the limits it had;
    `stop_automations` pauses them too, as after a leak."""
    await service.delete_access_token(
        session, principal.user_id, token_id, stop_automations=stop_automations
    )
    await session.commit()


# --- Passkeys ---------------------------------------------------------------

router.include_router(passkey_routes.router)


# --- The Syna app -----------------------------------------------------------

router.include_router(app_routes.router)
