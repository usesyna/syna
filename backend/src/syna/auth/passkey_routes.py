"""The routes of passkeys (``syna.auth.passkeys``), mounted under ``/auth`` by ``syna.auth.router``.

Adding, renaming and removing a passkey take a browser session, never an
access token. Adding and removing also take the password again and, when
two-step verification is on, a code in the same request: a recent
confirmation of the session is not enough, because a passkey signs in
without either.

Signing in is anonymous. It goes through the functions of the password
sign-in (``syna.auth.router``) for everything that is not the passkey itself:
the throttle, the checks of the account and the opening of the session.
Whatever goes wrong, the answer is the same 401 ``auth.passkey_refused``; the
audit log has the reason.
"""

import uuid
from datetime import datetime
from types import ModuleType
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn.helpers import base64url_to_bytes

from syna import events, limits
from syna.auth import passkeys, two_step
from syna.auth.app_routes import ForApp
from syna.auth.models import Passkey, PasskeyPurpose, SessionMethod, User
from syna.auth.principal import Principal, SessionPrincipalDep
from syna.auth.providers import provision_user
from syna.auth.schemas import Me
from syna.auth.throttle import login_throttle
from syna.config import get_settings
from syna.db import SessionDep
from syna.errors import ApiError, raise_on_unique, responses
from syna.ratelimit import RateLimiter
from syna.security import hash_token
from syna.workspaces.schemas import Name

router = APIRouter()

# Sign-ins one address may start: each one stores a challenge until it expires.
_sign_in_starts = RateLimiter(limits.PASSKEY_SIGN_IN_STARTS_PER_MINUTE, 60)


def _password_sign_in() -> ModuleType:
    """The module of the password sign-in, whose helpers the routes below share.

    Imported late: that module mounts this one.
    """
    from syna.auth import router as password_sign_in

    return password_sign_in


# --- Schemas ----------------------------------------------------------------


_BASE64URL = r"^[A-Za-z0-9_-]+$"
# Byte values travel as base64url without padding. The lengths leave room for the largest
# values the specification allows (a credential id of 1023 bytes) and for attestation
# statements that carry certificates.
CredentialId = Annotated[str, StringConstraints(pattern=_BASE64URL, max_length=1400)]
ClientData = Annotated[str, StringConstraints(pattern=_BASE64URL, max_length=8192)]
AttestationObject = Annotated[str, StringConstraints(pattern=_BASE64URL, max_length=65536)]
AuthenticatorData = Annotated[str, StringConstraints(pattern=_BASE64URL, max_length=4096)]
Signature = Annotated[str, StringConstraints(pattern=_BASE64URL, max_length=2048)]
UserHandle = Annotated[str, StringConstraints(pattern=_BASE64URL, max_length=128)]


class PasskeyOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None = Field(description="The last sign-in with it.")
    synced: bool = Field(
        description="The authenticator says the passkey is backed up, so on several devices."
    )


class PasskeyOptions(BaseModel):
    options: dict[str, Any] = Field(
        description=(
            "The `publicKey` options for `navigator.credentials.create()` or `.get()`, as "
            "JSON: byte values are base64url without padding."
        )
    )


class PasskeyConfirmation(BaseModel):
    password: str
    code: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "A code from the authenticator app, or a recovery code. Required when two-step "
            "verification is on."
        ),
    )


class PasskeyRegistration(BaseModel):
    """What `navigator.credentials.create()` answered; byte values are base64url."""

    credential_id: CredentialId = Field(description="`rawId`.")
    client_data: ClientData = Field(description="`response.clientDataJSON`.")
    attestation_object: AttestationObject = Field(description="`response.attestationObject`.")
    transports: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        default_factory=list, max_length=8, description="`response.getTransports()`."
    )
    name: Name | None = Field(default=None, description="What the person calls it.")


class PasskeyRename(BaseModel):
    name: Name


class PasskeyAssertion(BaseModel):
    """What `navigator.credentials.get()` answered; byte values are base64url."""

    credential_id: CredentialId = Field(description="`rawId`.")
    client_data: ClientData = Field(description="`response.clientDataJSON`.")
    authenticator_data: AuthenticatorData = Field(description="`response.authenticatorData`.")
    signature: Signature = Field(description="`response.signature`.")
    user_handle: UserHandle | None = Field(default=None, description="`response.userHandle`.")


def _passkey_out(passkey: Passkey) -> PasskeyOut:
    return PasskeyOut(
        id=passkey.id,
        name=passkey.name,
        created_at=passkey.created_at,
        last_used_at=passkey.last_used_at,
        synced=passkey.backed_up,
    )


# --- Shared -----------------------------------------------------------------


def _set_challenge_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        passkeys.CHALLENGE_COOKIE,
        token,
        max_age=int(passkeys.CHALLENGE_LIFETIME.total_seconds()),
        path=passkeys.CHALLENGE_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=get_settings().secure_cookies,
    )


def _clear_challenge_cookie(response: Response) -> None:
    response.delete_cookie(passkeys.CHALLENGE_COOKIE, path=passkeys.CHALLENGE_COOKIE_PATH)


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "passkey.not_found", "Passkey not found")


def _password_required() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "passkey.password_required",
        "Set a password first: a passkey is another way to sign in to an account that has one",
    )


async def _confirm(
    session: AsyncSession, principal: Principal, payload: PasskeyConfirmation, action: str
) -> User:
    """The caller's account, locked, once they proved again who they are.

    The password and, with two-step verification on, a code now: both checked,
    throttled and audited by the functions the other sensitive changes use. An
    account without a password has no passkeys (409 ``passkey.password_required``).
    """
    shared = _password_sign_in()
    if not await session.scalar(
        select(User.password_hash.is_not(None)).where(User.id == principal.user_id)
    ):
        raise _password_required()
    user = await shared._check_own_password(session, principal, payload.password, action)
    if user.two_step_enabled:
        if not payload.code:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "passkey.code_required",
                "Enter a code from your authenticator app to confirm this change",
            )
        await shared._check_own_code(session, user, payload.code, action)
    return user


def _session_id(principal: Principal) -> uuid.UUID:
    """The browser session of the caller; a credential without one is refused."""
    if principal.session_id is None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )
    return principal.session_id


# --- The passkeys of the caller ---------------------------------------------


@router.get("/passkeys")
async def list_passkeys(principal: SessionPrincipalDep, session: SessionDep) -> list[PasskeyOut]:
    """The passkeys of the caller, oldest first."""
    return [
        _passkey_out(passkey)
        for passkey in await passkeys.list_passkeys(session, principal.user_id)
    ]


@router.post("/passkeys/registration/begin", responses=responses(403, 409, 422, 429))
async def begin_passkey_registration(
    payload: PasskeyConfirmation,
    response: Response,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> PasskeyOptions:
    """Start adding a passkey: the options for ``navigator.credentials.create()``.

    Needs the password (422 ``auth.wrong_password``) and, with two-step
    verification on, a code (403 ``passkey.code_required``, 422
    ``auth.invalid_code``); both are throttled like a sign-in. The challenge
    lasts five minutes and belongs to this browser and this session: send the
    answer to ``POST /auth/passkeys/registration/finish``.
    """
    session_id = _session_id(principal)
    user = await _confirm(session, principal, payload, "passkey.add")
    if await passkeys.count_passkeys(session, user.id) >= limits.MAX_PASSKEYS_PER_PERSON:
        raise _limit_reached()
    options, token = await passkeys.registration_options(session, user, session_id)
    await session.commit()
    _set_challenge_cookie(response, token)
    return PasskeyOptions(options=options)


def _limit_reached() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "passkey.limit_reached",
        "You have as many passkeys as an account can have: remove one first",
        params={"limit": limits.MAX_PASSKEYS_PER_PERSON},
    )


def _registration_expired() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "passkey.registration_expired",
        "Adding this passkey took too long or was started elsewhere: start again",
    )


def _registration_refused() -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "passkey.registration_refused",
        "This passkey could not be added: start again",
    )


@router.post(
    "/passkeys/registration/finish",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 422),
)
async def finish_passkey_registration(
    payload: PasskeyRegistration,
    request: Request,
    response: Response,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> PasskeyOut:
    """Add the passkey the authenticator just made.

    The challenge is used up by this request, whatever comes of it. It must be
    the one this browser and this session started less than five minutes ago
    (409 ``passkey.registration_expired``); the answer must verify against it,
    come from this site and say that the device verified the person (422
    ``passkey.registration_refused``).
    """
    session_id = _session_id(principal)
    challenge = await passkeys.use_challenge(
        session, request.cookies.get(passkeys.CHALLENGE_COOKIE), PasskeyPurpose.REGISTRATION
    )
    # Used up whatever happens next.
    await session.commit()
    if (
        challenge is None
        or challenge.user_id != principal.user_id
        or challenge.session_id != session_id
    ):
        raise _registration_expired()
    # The caller was signed in when the request arrived. Since then the session may have
    # been ended, the password replaced or the account deactivated: a passkey added now
    # would outlive all three. The account and the session are read again and stay locked
    # until the passkey is stored; a challenge whose session is gone answers as an expired one.
    user = await passkeys.lock_registrant(session, principal.user_id, session_id)
    if user is None:
        raise _registration_expired()
    if not user.has_password:
        raise _password_required()
    if await passkeys.count_passkeys(session, user.id) >= limits.MAX_PASSKEYS_PER_PERSON:
        raise _limit_reached()

    async def refuse(reason: str, **details: object) -> ApiError:
        metadata: dict[str, object] = {"reason": reason}
        # Each key of a refusal is named, so that the keys of the log stay known.
        if "detail" in details:
            metadata["detail"] = details["detail"]
        if "stored_sign_count" in details:
            metadata["stored_sign_count"] = details["stored_sign_count"]
        if "presented_sign_count" in details:
            metadata["presented_sign_count"] = details["presented_sign_count"]
        await events.emit(
            session,
            "passkey.add",
            outcome="failure",
            target_type="user",
            target_id=principal.user_id,
            metadata=metadata,
        )
        await session.commit()
        return _registration_refused()

    try:
        answer = passkeys.Attestation(
            credential_id=base64url_to_bytes(payload.credential_id),
            client_data=base64url_to_bytes(payload.client_data),
            attestation_object=base64url_to_bytes(payload.attestation_object),
            transports=payload.transports,
        )
    except ValueError:
        raise await refuse("unreadable_answer") from None
    try:
        # Another account may hold this credential already: the answer is the same refusal.
        with raise_on_unique({"uq_passkeys_credential_id": _registration_refused}):
            passkey = await passkeys.register(
                session, user, challenge.value, answer, payload.name or "Passkey"
            )
    except passkeys.Refused as refusal:
        raise await refuse(refusal.reason, **refusal.details) from None
    await events.emit(
        session,
        "passkey.add",
        target_type="user",
        target_id=user.id,
        metadata={"passkey_id": passkey.id, "name": passkey.name, "synced": passkey.backed_up},
    )
    await session.commit()
    _clear_challenge_cookie(response)
    return _passkey_out(passkey)


@router.patch("/passkeys/{passkey_id}", responses=responses(404))
async def rename_passkey(
    passkey_id: uuid.UUID,
    payload: PasskeyRename,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> PasskeyOut:
    """Give a passkey of the caller another name."""
    passkey = await passkeys.get_passkey(session, principal.user_id, passkey_id)
    if passkey is None:
        raise _not_found()
    if payload.name != passkey.name:
        previous, passkey.name = passkey.name, payload.name
        await session.flush()
        await events.emit(
            session,
            "passkey.rename",
            target_type="user",
            target_id=principal.user_id,
            metadata={"passkey_id": passkey.id, "from": previous, "to": passkey.name},
        )
        await session.commit()
    return _passkey_out(passkey)


@router.post(
    "/passkeys/{passkey_id}/remove",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 409, 422, 429),
)
async def remove_passkey(
    passkey_id: uuid.UUID,
    payload: PasskeyConfirmation,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> None:
    """Remove a passkey of the caller: it no longer signs in.

    Needs the password and, with two-step verification on, a code, as adding
    one does. The sessions it opened stay open: end them with
    ``DELETE /auth/sessions/{session_id}``.
    """
    _session_id(principal)
    user = await _confirm(session, principal, payload, "passkey.remove")
    passkey = await passkeys.get_passkey(session, user.id, passkey_id)
    if passkey is None:
        raise _not_found()
    await session.delete(passkey)
    await session.flush()
    await events.emit(
        session,
        "passkey.remove",
        target_type="user",
        target_id=user.id,
        metadata={"passkey_id": passkey_id, "name": passkey.name},
    )
    await session.commit()


# --- Signing in -------------------------------------------------------------


def _refused() -> ApiError:
    """The one answer of a sign-in with a passkey that did not work, whatever the cause."""
    return ApiError(
        status.HTTP_401_UNAUTHORIZED,
        "auth.passkey_refused",
        "This passkey cannot sign in here",
    )


def _throttle_key(account: str) -> str:
    """Throttle key of passkey answers: the e-mail of the account, or the hash of a
    credential id nobody registered. Apart from the key of the passwords: a passkey that
    works does not clear the failures of its password, nor the other way round."""
    return f"passkey:{account}"


@router.post("/login/passkey/begin", responses=responses(429))
async def begin_passkey_sign_in(response: Response, session: SessionDep) -> PasskeyOptions:
    """Start a sign-in with a passkey: the options for ``navigator.credentials.get()``.

    No account is named: the authenticator offers the passkeys it holds for this
    site. The challenge lasts five minutes and belongs to this browser: send the
    answer to ``POST /auth/login/passkey/finish``.
    """
    wait = _sign_in_starts.hit(events.request_context().ip or "unknown")
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "auth.throttled",
            "Too many sign-in attempts: try again later",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    options, token = await passkeys.sign_in_options(session)
    await session.commit()
    _set_challenge_cookie(response, token)
    return PasskeyOptions(options=options)


def _assertion(payload: PasskeyAssertion) -> passkeys.Assertion | None:
    try:
        return passkeys.Assertion(
            credential_id=base64url_to_bytes(payload.credential_id),
            client_data=base64url_to_bytes(payload.client_data),
            authenticator_data=base64url_to_bytes(payload.authenticator_data),
            signature=base64url_to_bytes(payload.signature),
            user_handle=(
                base64url_to_bytes(payload.user_handle) if payload.user_handle is not None else None
            ),
        )
    except ValueError:
        return None


@router.post("/login/passkey/finish", responses=responses(401, 429))
async def finish_passkey_sign_in(
    payload: PasskeyAssertion,
    request: Request,
    response: Response,
    session: SessionDep,
    for_app: ForApp = None,
) -> Me:
    """Sign in with the answer of a passkey. The session records a second step.

    Every refusal answers 401 ``auth.passkey_refused``: a challenge that is
    missing, used, expired or of another browser, an unknown passkey, an answer
    that does not verify or without the person verified by the device, a
    signature counter that did not move forward, an account that cannot sign
    in. Failures are throttled per account and per address like those of the
    password (429 ``auth.throttled``). A workspace that requires two-step
    verification still asks for the authenticator app.
    """
    shared = _password_sign_in()
    ip = events.request_context().ip
    challenge = await passkeys.use_challenge(
        session, request.cookies.get(passkeys.CHALLENGE_COOKIE), PasskeyPurpose.SIGN_IN
    )
    # Used up whatever happens next.
    await session.commit()

    answer = _assertion(payload)
    owner_id = await passkeys.owner_of(session, answer.credential_id) if answer else None
    # The account is locked until the session is opened, as the password sign-in locks it:
    # a deactivation or a removal of the passkey is either seen below or waits.
    user = await two_step.lock_user(session, owner_id) if owner_id else None
    passkey = (
        await passkeys.lock_passkey(session, user.id, answer.credential_id)
        if user is not None and answer is not None
        else None
    )
    key = _throttle_key(user.email if user else hash_token(payload.credential_id))
    retry_after = login_throttle.attempt(key, ip)
    if retry_after is not None:
        raise shared._throttled(retry_after)

    async def refuse(reason: str, **details: object) -> ApiError:
        metadata: dict[str, object] = {"method": "passkey", "reason": reason}
        # Each key of a refusal is named, so that the keys of the log stay known.
        if "detail" in details:
            metadata["detail"] = details["detail"]
        if "stored_sign_count" in details:
            metadata["stored_sign_count"] = details["stored_sign_count"]
        if "presented_sign_count" in details:
            metadata["presented_sign_count"] = details["presented_sign_count"]
        if user is not None:
            metadata["email"] = user.email
        if passkey is not None:
            metadata["passkey_id"] = passkey.id
        await events.emit(
            session,
            "auth.sign_in",
            outcome="failure",
            actor_user_id=user.id if user else None,
            metadata=metadata,
        )
        await session.commit()
        return _refused()

    if challenge is None:
        raise await refuse("challenge_invalid")
    if answer is None or user is None or passkey is None:
        raise await refuse("unknown_credential")
    try:
        verified = passkeys.verify_assertion(passkey, user, challenge.value, answer)
    except passkeys.Refused as refusal:
        raise await refuse(refusal.reason, **refusal.details) from None
    await passkeys.record_use(session, passkey, verified)

    # The checks of the account, as after a right password and through the same function.
    if not user.has_password:
        raise await refuse("no_password")
    try:
        await provision_user(session, shared._local_identity(user.email, user.name))
    except HTTPException:
        raise await refuse("deactivated") from None

    login_throttle.record_success(key, ip)
    await events.emit(
        session,
        "auth.sign_in",
        actor_user_id=user.id,
        metadata={"method": "passkey", "passkey_id": passkey.id},
    )
    _clear_challenge_cookie(response)
    return await shared._log_in(
        session, response, user.id, two_step=True, method=SessionMethod.PASSKEY, for_app=for_app
    )
