"""The Syna app on a phone, a tablet or a computer.

The app holds the interface and asks the server only for data, from an address of its own:
browsers would not send it the session cookie. It signs in like this:

1. The app opens ``/app/authorize`` in the browser of the system, with a PKCE challenge. The
   person signs in there as always and lets the app in: ``POST /auth/app/codes`` gives the
   browser a code, which it hands to the app.
2. The app exchanges the code and its verifier (``POST /auth/app/token``) for an access token
   of :data:`ACCESS_LIFETIME` and a refresh token.
3. ``POST /auth/app/refresh`` changes both. For :data:`REUSE_TOLERANCE` the refresh token
   before gets the same answer again, for one lost on the way or two requests at once; after
   that, whoever sends a token used before ends the device, which may have been copied. The
   answer is made again from the token itself, a random value kept for this rotation and a key
   of the instance: the tokens themselves are never kept.
4. :data:`DEVICE_LIFETIME` after the person signed in, they do it again: a company that closed
   an account at its provider is asked once more.

A device is a row on top of a session of its own (``AppDevice``), which keeps how and when
the person signed in in the browser. What ends or limits a session therefore ends or limits
the device: a new password, a deactivated account, "sign out everywhere", a workspace that
requires two steps. Only hashes are stored.

Functions add and flush; the caller commits.
"""

import base64
import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from fastapi import status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events
from syna.auth import two_step
from syna.auth.models import AppCode, AppDevice, SocketTicket, UserSession
from syna.auth.principal import Principal, principal_of_session
from syna.config import get_settings
from syna.errors import ApiError
from syna.instance.settings import get_settings as get_instance_settings
from syna.security import APP_ACCESS_PREFIX, APP_REFRESH_PREFIX, hash_token, new_token

# What this server and the app must agree on. It grows only when a change would break the
# apps already installed; an app speaks this number and the one before.
APP_CONTRACT = 1

CODE_LIFETIME = timedelta(seconds=60)
ACCESS_LIFETIME = timedelta(minutes=15)
REUSE_TOLERANCE = timedelta(seconds=60)
TICKET_LIFETIME = timedelta(seconds=30)
# From the sign-in in the browser, however much the app is used.
DEVICE_LIFETIME = timedelta(days=90)

# PKCE, S256.
CHALLENGE = r"^[A-Za-z0-9_-]{43}$"
_AUTHORIZE_PATH = "/app/authorize"


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    expires_in: int


async def ensure_enabled(session: AsyncSession) -> None:
    if not (await get_instance_settings(session)).app_enabled:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "app.disabled", "This server does not accept the Syna app"
        )


async def create_code(
    session: AsyncSession,
    principal: Principal,
    *,
    challenge: str,
    name: str,
    platform: str,
) -> str:
    """A code for the app the person lets in from the session of their browser."""
    await ensure_enabled(session)
    device = select(AppDevice.id).where(AppDevice.session_id == principal.session_id)
    if principal.session_id is None or await session.scalar(device) is not None:
        # A device never lets in another one: its short token would become a lasting one.
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "app.browser_required", "Let the app in from a browser"
        )
    await two_step.ensure_recently_confirmed(session, principal)
    signed_in_at = await session.scalar(
        select(UserSession.created_at).where(UserSession.id == principal.session_id)
    )
    if signed_in_at is None or _life_end(signed_in_at) < datetime.now(UTC) + timedelta(days=1):
        # Where browsers stay signed in for longer than devices: it would end at once.
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.recent_sign_in_required",
            "Sign out and sign in again to let the app in",
        )
    await session.execute(delete(AppCode).where(AppCode.expires_at < func.now()))
    code = new_token()
    session.add(
        AppCode(
            session_id=principal.session_id,
            code_hash=hash_token(code),
            challenge=challenge,
            name=name,
            platform=platform,
            expires_at=datetime.now(UTC) + CODE_LIFETIME,
        )
    )
    await session.flush()
    return code


def asked_by(next_path: str | None) -> str | None:
    """The challenge of the app whose question a sign-in returns to, if it returns to one."""
    parts = urlsplit(next_path or "")
    challenge = parse_qs(parts.query).get("challenge", [""])[0]
    asked = parts.path == _AUTHORIZE_PATH and re.fullmatch(CHALLENGE, challenge)
    return challenge if asked else None


def _challenge_of(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


async def exchange_code(session: AsyncSession, code: str, verifier: str) -> Tokens | None:
    """Sign the app in. None when the code is unknown, used, expired or of another app; it is
    gone then, whatever the cause: the caller commits before it answers."""
    code_hash = hash_token(code)
    owner = await session.execute(
        select(UserSession.user_id, UserSession.id)
        .join(AppCode, AppCode.session_id == UserSession.id)
        .where(AppCode.code_hash == code_hash)
    )
    found = owner.one_or_none()
    if found is None:
        return None
    user_id, session_id = found
    # As every sign-in: a new password or a deactivation is seen here, or waits and then
    # ends the session opened below.
    await two_step.lock_user(session, user_id)
    # Before its code: a sign-out takes them in this order too, and then one waits for the other.
    principal = await principal_of_session(session, session_id, lock="no_key_update")
    row = (
        await session.execute(
            delete(AppCode)
            .where(AppCode.code_hash == code_hash)
            .returning(
                AppCode.challenge,
                AppCode.name,
                AppCode.platform,
                (AppCode.expires_at > func.clock_timestamp()).label("valid"),
            )
        )
    ).one_or_none()
    if (
        row is None
        or not row.valid
        or not hmac.compare_digest(_challenge_of(verifier), row.challenge)
        or principal is None
    ):
        return None
    browser = await session.get_one(UserSession, session_id)
    opened = UserSession(
        user_id=user_id,
        # Nobody holds this token: the session answers only to those of the device.
        token_hash=hash_token(new_token()),
        expires_at=_session_end(browser.created_at),
        # Letting the app in is not signing in again: what asks for a recent sign-in or a
        # recent second step counts from those of the browser.
        method=browser.method,
        two_step_at=browser.two_step_at,
        created_at=browser.created_at,
    )
    session.add(opened)
    await session.flush()
    device = AppDevice(session_id=opened.id, name=row.name, platform=row.platform)
    family = new_token()
    device.family_hash = hash_token(family)
    tokens = Tokens(new_token(APP_ACCESS_PREFIX), _refresh_token(family, new_token()), 0)
    tokens = _renew(device, tokens)
    session.add(device)
    await session.flush()
    await events.emit(
        session,
        "auth.sign_in",
        actor_user_id=user_id,
        metadata={"app": row.name, "platform": row.platform},
    )
    # Signed in to only for this app, and not before or for something else.
    if browser.for_app == row.challenge:
        await _end(session, user_id, session_id, "session.end", {"reason": "app_let_in"})
    return tokens


def _life_end(signed_in_at: datetime) -> datetime:
    return signed_in_at + DEVICE_LIFETIME


def _session_end(signed_in_at: datetime) -> datetime:
    """So many days without contact, within the life of the device."""
    idle = datetime.now(UTC) + timedelta(days=get_settings().session_lifetime_days)
    return min(idle, _life_end(signed_in_at))


def _refresh_token(family: str, secret: str) -> str:
    return f"{APP_REFRESH_PREFIX}{family}.{secret}"


def _halves(refresh_token: str) -> tuple[str, str]:
    family, _, secret = refresh_token.removeprefix(APP_REFRESH_PREFIX).partition(".")
    return family, secret


def _next(refresh_token: str, rotation: str) -> Tokens:
    """What replaces this refresh token in one rotation: the same every time, and only here."""
    used = f"{rotation}:{refresh_token}"
    return Tokens(
        access_token=APP_ACCESS_PREFIX + crypto.keyed("app access token", used),
        refresh_token=_refresh_token(
            _halves(refresh_token)[0], crypto.keyed("app refresh token", used)
        ),
        expires_in=0,
    )


def _renew(device: AppDevice, tokens: Tokens) -> Tokens:
    now = datetime.now(UTC)
    device.access_hash = hash_token(tokens.access_token)
    device.access_expires_at = now + ACCESS_LIFETIME
    device.refresh_hash = hash_token(_halves(tokens.refresh_token)[1])
    device.last_seen_at = now
    return replace(tokens, expires_in=int(ACCESS_LIFETIME.total_seconds()))


async def _locked_device(
    session: AsyncSession, refresh_token: str
) -> tuple[Principal, AppDevice] | None:
    """The device of a refresh token, good or used, with its session locked first, as whatever
    ends one does."""
    row = select(AppDevice).where(AppDevice.family_hash == hash_token(_halves(refresh_token)[0]))
    found = await session.scalar(row)
    if found is None:
        return None
    principal = await principal_of_session(session, found.session_id, lock="no_key_update")
    if principal is None:
        return None
    device = await session.scalar(row.with_for_update().execution_options(populate_existing=True))
    return None if device is None else (principal, device)


async def refresh(session: AsyncSession, refresh_token: str) -> Tokens | None:
    """New tokens for the device. None when it is not signed in any more, or when the token was
    used before: the device is then signed out, and the caller commits before it answers.
    Two requests with the same token wait for each other and get the same answer."""
    await ensure_enabled(session)
    found = await _locked_device(session, refresh_token)
    if found is None:
        await _tell_lived_out(session, refresh_token)
        return None
    principal, device = found
    given, now = hash_token(_halves(refresh_token)[1]), datetime.now(UTC)
    if given != device.refresh_hash:
        if (
            given == device.used_hash
            and device.used_at is not None
            and now - device.used_at <= REUSE_TOLERANCE
            and device.rotation is not None
        ):
            tokens = _next(refresh_token, device.rotation)
            left = max(0, int((device.access_expires_at - now).total_seconds()))
            return replace(tokens, expires_in=left)
        reason = {"reason": "refresh_token_reused"}
        await _end(session, principal.user_id, device.session_id, "session.end", reason)
        return None
    device.used_hash, device.used_at, device.rotation = given, now, new_token()
    tokens = _renew(device, _next(refresh_token, device.rotation))
    opened = await session.get_one(UserSession, device.session_id)
    opened.expires_at = _session_end(opened.created_at)
    await session.flush()
    return tokens


async def _tell_lived_out(session: AsyncSession, refresh_token: str) -> None:
    """Say so when the device ended only because its :data:`DEVICE_LIFETIME` is over."""
    signed_in_at = await session.scalar(
        select(UserSession.created_at)
        .join(AppDevice, AppDevice.session_id == UserSession.id)
        .where(AppDevice.family_hash == hash_token(_halves(refresh_token)[0]))
    )
    if signed_in_at is not None and _life_end(signed_in_at) <= datetime.now(UTC):
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "app.sign_in_expired",
            f"A device stays signed in for {DEVICE_LIFETIME.days} days: sign in again",
        )


async def sign_out(session: AsyncSession, refresh_token: str) -> None:
    """End the device of this token: its own way out, also once its access token expired or
    while the instance does not accept the app."""
    row = (
        await session.execute(
            select(UserSession.id, UserSession.user_id)
            .join(AppDevice, AppDevice.session_id == UserSession.id)
            .where(AppDevice.family_hash == hash_token(_halves(refresh_token)[0]))
            .with_for_update(of=UserSession)
        )
    ).one_or_none()
    if row is not None:
        await _end(session, row.user_id, row.id, "auth.sign_out", {})


async def _end(
    session: AsyncSession,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    action: str,
    metadata: dict[str, str],
) -> None:
    await session.execute(delete(UserSession).where(UserSession.id == session_id))
    await events.emit(
        session,
        action,
        actor_user_id=user_id,
        target_type="session",
        target_id=session_id,
        metadata=metadata,
    )


# --- Tickets for WebSockets -------------------------------------------------


async def create_ticket(session: AsyncSession, session_id: uuid.UUID, path: str) -> str:
    """What opens the socket at ``path`` once: a socket carries no ``Authorization``."""
    await session.execute(delete(SocketTicket).where(SocketTicket.expires_at < func.now()))
    ticket = new_token()
    session.add(
        SocketTicket(
            session_id=session_id,
            ticket_hash=hash_token(ticket),
            path=path,
            expires_at=datetime.now(UTC) + TICKET_LIFETIME,
        )
    )
    await session.flush()
    return ticket


async def use_ticket(session: AsyncSession, ticket: str, path: str) -> uuid.UUID | None:
    """The session of a ticket for this socket; the ticket is gone either way."""
    row = (
        await session.execute(
            delete(SocketTicket)
            .where(SocketTicket.ticket_hash == hash_token(ticket))
            .returning(
                SocketTicket.session_id,
                SocketTicket.path,
                (SocketTicket.expires_at > func.clock_timestamp()).label("valid"),
            )
        )
    ).one_or_none()
    return row.session_id if row and row.valid and row.path == path else None
