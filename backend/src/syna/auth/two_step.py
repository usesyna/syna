"""Two-step verification of local accounts.

Life cycle
----------
* :func:`start_setup` stores a new secret, encrypted and inactive, and returns
  it with its ``otpauth://`` URI for the QR code.
* :func:`enable` activates it once the person enters a valid code, and returns
  the recovery codes, shown once.
* :func:`disable` and :func:`reset` (the operator's recovery path) remove the
  secret and the recovery codes.

Sign-in
-------
After a correct password, an enrolled account gets a :class:`TwoStepChallenge`
instead of a session (:func:`create_challenge`): a short-lived token that only
the second step accepts. :func:`verify` checks a time-based code, never
accepting one twice, or uses up a recovery code.

Recent confirmation
-------------------
A session records when a second step was last confirmed in it. Sensitive
changes of an enrolled account (a new access token, a new password) require a
confirmation within :data:`RECENT_CONFIRMATION`: :func:`ensure_recently_confirmed`.

Functions add and flush; the caller commits.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import status
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events
from syna.auth import passkeys, totp
from syna.auth.models import RecoveryCode, TwoStepChallenge, User, UserSession
from syna.auth.principal import Principal
from syna.errors import ApiError
from syna.security import hash_token, new_token

CHALLENGE_LIFETIME = timedelta(minutes=5)
RECENT_CONFIRMATION = timedelta(minutes=10)

Method = Literal["code", "recovery_code"]


def _conflict(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, detail)


async def lock_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    """The account, locked and read again: concurrent verifications take turns."""
    return await session.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


# --- Setting up and removing ------------------------------------------------


async def start_setup(session: AsyncSession, user: User) -> tuple[str, str]:
    """Store a new inactive secret. Returns it with its ``otpauth://`` URI."""
    if user.two_step_enabled:
        raise _conflict("two_step.already_enabled", "Two-step verification is already on")
    secret = totp.new_secret()
    user.totp_secret = crypto.encrypt(secret)
    user.totp_last_step = None
    await session.flush()
    return secret, totp.provisioning_uri(secret, user.email)


async def _new_recovery_codes(session: AsyncSession, user: User) -> list[str]:
    await session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = totp.new_recovery_codes()
    session.add_all(
        RecoveryCode(user_id=user.id, code_hash=hash_token(totp.normalize_recovery_code(code)))
        for code in codes
    )
    await session.flush()
    return codes


async def enable(session: AsyncSession, user: User, code: str) -> list[str] | None:
    """Activate the secret being set up if ``code`` matches it. Returns the recovery codes.

    Returns None when the code is wrong. ``user`` must be locked (:func:`lock_user`).
    """
    if user.two_step_enabled:
        raise _conflict("two_step.already_enabled", "Two-step verification is already on")
    if user.totp_secret is None:
        raise _conflict(
            "two_step.setup_not_started", "Start setting up two-step verification first"
        )
    step = totp.matching_step(crypto.decrypt(user.totp_secret), code, after=user.totp_last_step)
    if step is None:
        return None
    user.totp_last_step = step
    user.two_step_enabled_at = datetime.now(UTC)
    await session.flush()
    # A passkey being added was confirmed with the password alone: from now on that
    # takes a code as well, so it starts again.
    await passkeys.forget_registrations(session, user.id)
    return await _new_recovery_codes(session, user)


async def regenerate_recovery_codes(session: AsyncSession, user: User) -> list[str]:
    """Replace every recovery code, used or not."""
    return await _new_recovery_codes(session, user)


async def disable(session: AsyncSession, user: User) -> None:
    """Remove the secret and the recovery codes, and drop the challenges in progress.

    The passkeys being added go too: their confirmation carried a code of the second
    step that is turned off here, and the sessions of the person may stay open.
    """
    user.totp_secret = None
    user.two_step_enabled_at = None
    user.totp_last_step = None
    await session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    await session.execute(delete(TwoStepChallenge).where(TwoStepChallenge.user_id == user.id))
    await passkeys.forget_registrations(session, user.id)
    await session.flush()


async def reset(session: AsyncSession, user: User, **metadata: object) -> bool:
    """The operator's recovery path for a locked-out person: turn two-step verification off.

    Nothing is revealed: the person sets it up again. Returns False when it was off.
    """
    if not user.two_step_enabled and user.totp_secret is None:
        return False
    await disable(session, user)
    await events.emit(
        session,
        "user.reset_two_step",
        target_type="user",
        target_id=user.id,
        metadata={"email": user.email, **metadata},
    )
    return True


async def recovery_codes_left(session: AsyncSession, user_id: uuid.UUID) -> int:
    return await session.scalar(
        select(func.count()).where(RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None))
    )


# --- Verifying --------------------------------------------------------------


async def verify(session: AsyncSession, user: User, code: str) -> Method | None:
    """Check a time-based code or use up a recovery code. None when neither matches.

    ``user`` must be locked (:func:`lock_user`), so that two requests with the
    same code cannot both pass.
    """
    if not user.two_step_enabled or user.totp_secret is None:
        return None
    code = code.strip()
    if totp.is_code(code):
        step = totp.matching_step(crypto.decrypt(user.totp_secret), code, after=user.totp_last_step)
        if step is None:
            return None
        user.totp_last_step = step
        await session.flush()
        return "code"
    used = await session.scalar(
        update(RecoveryCode)
        .where(
            RecoveryCode.user_id == user.id,
            RecoveryCode.code_hash == hash_token(totp.normalize_recovery_code(code)),
            RecoveryCode.used_at.is_(None),
        )
        .values(used_at=func.now())
        .returning(RecoveryCode.id)
    )
    return "recovery_code" if used is not None else None


# --- Sign-in challenges -----------------------------------------------------


async def create_challenge(session: AsyncSession, user_id: uuid.UUID) -> tuple[str, datetime]:
    """Store a challenge and return its token and expiry."""
    token = new_token()
    expires_at = datetime.now(UTC) + CHALLENGE_LIFETIME
    session.add(
        TwoStepChallenge(user_id=user_id, token_hash=hash_token(token), expires_at=expires_at)
    )
    await session.flush()
    return token, expires_at


async def get_challenge(session: AsyncSession, token: str) -> TwoStepChallenge | None:
    """The challenge of this token if it has not expired."""
    return await session.scalar(
        select(TwoStepChallenge).where(
            TwoStepChallenge.token_hash == hash_token(token),
            TwoStepChallenge.expires_at > func.now(),
        )
    )


async def use_challenge(session: AsyncSession, challenge: TwoStepChallenge) -> bool:
    """Delete the challenge. False when another request used it first."""
    deleted = await session.scalar(
        delete(TwoStepChallenge)
        .where(TwoStepChallenge.id == challenge.id)
        .returning(TwoStepChallenge.id)
    )
    return deleted is not None


# --- Recent confirmation ----------------------------------------------------


async def confirm_session(session: AsyncSession, session_id: uuid.UUID) -> None:
    await session.execute(
        update(UserSession).where(UserSession.id == session_id).values(two_step_at=func.now())
    )


async def is_enabled(session: AsyncSession, user_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            select(User.two_step_enabled_at.is_not(None)).where(User.id == user_id)
        )
    )


async def ensure_recently_confirmed(session: AsyncSession, principal: Principal) -> None:
    """Refuse a sensitive change of an enrolled account without a recent second step."""
    if not await is_enabled(session, principal.user_id):
        return
    confirmed_at = await session.scalar(
        select(UserSession.two_step_at).where(UserSession.id == principal.session_id)
    )
    if confirmed_at is None or datetime.now(UTC) - confirmed_at > RECENT_CONFIRMATION:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.two_step_confirmation_required",
            "Enter a code from your authenticator app to confirm this change",
        )
