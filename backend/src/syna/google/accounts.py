"""Connecting, using and disconnecting the Google account of a person.

Functions add and flush; the caller commits. See ``syna.google`` for the flow.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events
from syna.auth.models import User, UserSession
from syna.auth.oidc import new_pkce_verifier
from syna.auth.sso import app_url
from syna.config import get_settings
from syna.google import configured, oauth
from syna.google.models import GoogleAccount, GoogleConnectAttempt

CALLBACK_PATH = "/api/v1/google/callback"
ATTEMPT_LIFETIME = timedelta(minutes=10)
# Connections a person may have started at once (tabs, retries); older ones are let go.
ATTEMPTS_PER_PERSON = 5
# Where the person connects and disconnects their account.
DEFAULT_NEXT = "/settings/you/profile"

GoogleError = oauth.GoogleError


def redirect_uri() -> str:
    return get_settings().public_base_url.rstrip("/") + CALLBACK_PATH


def return_url(next_path: str | None, **params: str) -> str:
    """A path of the app to land on, never another site, telling it how connecting went."""
    url = app_url(next_path or DEFAULT_NEXT)
    url, _, fragment = url.partition("#")
    url += ("&" if "?" in url else "?") + urlencode(params)
    return url + ("#" + fragment if fragment else "")


# --- Connecting ---------------------------------------------------------------


def _state_hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


async def begin(
    session: AsyncSession,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    scopes: list[str],
    next_path: str | None,
) -> str:
    """Start connecting in this browser session: the authorization URL at Google."""
    if not configured():
        raise GoogleError("google.not_configured", "Google sign-in is not set up on this server")
    await session.execute(
        delete(GoogleConnectAttempt).where(GoogleConnectAttempt.expires_at < func.now())
    )
    recent = (
        select(GoogleConnectAttempt.id)
        .where(GoogleConnectAttempt.user_id == user_id)
        .order_by(GoogleConnectAttempt.created_at.desc())
        .limit(ATTEMPTS_PER_PERSON - 1)
    )
    await session.execute(
        delete(GoogleConnectAttempt).where(
            GoogleConnectAttempt.user_id == user_id, GoogleConnectAttempt.id.not_in(recent)
        )
    )
    state, verifier = secrets.token_urlsafe(32), new_pkce_verifier()
    scopes = list(dict.fromkeys(scopes))
    session.add(
        GoogleConnectAttempt(
            user_id=user_id,
            session_id=session_id,
            state_hash=_state_hash(state),
            verifier=crypto.encrypt(verifier),
            scopes=scopes,
            next_path=next_path,
            expires_at=datetime.now(UTC) + ATTEMPT_LIFETIME,
        )
    )
    await session.flush()
    return oauth.authorization_url(
        redirect_uri=redirect_uri(),
        scopes=[*oauth.IDENTITY_SCOPES, *scopes],
        state=state,
        verifier=verifier,
    )


@dataclass(frozen=True)
class Attempt:
    """A connection back from Google, taken out of the attempts."""

    scopes: list[str]
    verifier: str
    next_path: str | None


async def take_attempt(
    session: AsyncSession,
    state: str | None,
    user_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
) -> Attempt | None:
    """The attempt ``state`` names, deleted so that no other callback uses it: one started
    in this very session, not expired. Any other leaves the attempts as they are."""
    if not state or user_id is None or session_id is None:
        return None
    row = (
        await session.execute(
            delete(GoogleConnectAttempt)
            .where(
                GoogleConnectAttempt.state_hash == _state_hash(state),
                GoogleConnectAttempt.user_id == user_id,
                GoogleConnectAttempt.session_id == session_id,
                GoogleConnectAttempt.expires_at > func.now(),
            )
            .returning(
                GoogleConnectAttempt.scopes,
                GoogleConnectAttempt.verifier,
                GoogleConnectAttempt.next_path,
            )
        )
    ).first()
    if row is None:
        return None
    try:
        verifier = crypto.decrypt(row.verifier)
    except crypto.DecryptionError:
        return None
    return Attempt(scopes=list(row.scopes), verifier=verifier, next_path=row.next_path)


async def lock_person(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Lock the account of the person until the transaction ends, whether or not a Google
    account is connected: connecting, disconnecting and deactivating change the grant one at
    a time, and a call that uses it holds the account share-locked
    (``syna.messaging.access.lock_person``) until its meeting exists. Whether the account is
    active."""
    active = await session.scalar(
        select(User.is_active).where(User.id == user_id).with_for_update()
    )
    return bool(active)


async def complete(
    session: AsyncSession,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    attempt: Attempt,
    code: str,
) -> GoogleAccount:
    """Exchange the code and store the grant, which must hold every scope asked for, those
    naming the account included, for a person still active in a session still open."""
    grant = await oauth.exchange_code(
        code=code, redirect_uri=redirect_uri(), verifier=attempt.verifier
    )
    # Google answered while nothing was locked: whatever happened meanwhile is read again.
    signed_in = await lock_person(session, user_id) and await session.scalar(
        select(UserSession.id).where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.expires_at > func.now(),
        )
    )
    if not signed_in:
        await oauth.revoke(grant.refresh_token)
        raise GoogleError(
            "google.invalid_state", "This connection expired or was started elsewhere: try again"
        )
    requested = oauth.scope_set([*oauth.IDENTITY_SCOPES, *attempt.scopes])
    granted = oauth.scope_set(grant.scopes)
    if not requested <= granted:
        await oauth.revoke(grant.refresh_token)
        raise GoogleError(
            "google.scope_denied", "Allow every permission Google asks about to connect"
        )
    if not granted <= requested:
        # More than Syna asked for: it keeps no access beyond what it says it uses.
        await oauth.revoke(grant.refresh_token)
        raise GoogleError(
            "google.scope_unexpected", "Google granted more than Syna asked for: try again"
        )
    previous = await get_account(session, user_id)
    if previous is not None and previous.subject != grant.subject:
        # Another Google account takes its place: its grant is no longer of use.
        await _revoke(previous)
    values = {
        "subject": grant.subject,
        "email": grant.email,
        "scopes": grant.scopes,
        "refresh_token": crypto.encrypt(grant.refresh_token),
    }
    statement = insert(GoogleAccount).values(user_id=user_id, **values)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[GoogleAccount.user_id], set_={**values, "updated_at": func.now()}
        )
    )
    await events.emit(
        session,
        "google_account.connect",
        target_type="user",
        target_id=user_id,
        actor_user_id=user_id,
        metadata={"scopes": grant.scopes},
    )
    stored = await session.execute(
        select(GoogleAccount)
        .where(GoogleAccount.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return stored.scalar_one()


# --- Using it -------------------------------------------------------------------


async def get_account(session: AsyncSession, user_id: uuid.UUID) -> GoogleAccount | None:
    return await session.scalar(
        select(GoogleAccount)
        .where(GoogleAccount.user_id == user_id)
        .execution_options(populate_existing=True)
    )


async def account_with(
    session: AsyncSession, user_id: uuid.UUID, scope: str
) -> GoogleAccount | None:
    """The person's Google account when the instance can use it and it granted ``scope``."""
    if not configured():
        return None
    account = await get_account(session, user_id)
    return account if account is not None and scope in account.scopes else None


async def access_token(account: GoogleAccount) -> str:
    return await oauth.access_token(crypto.decrypt(account.refresh_token))


def connector_credentials(account: GoogleAccount) -> tuple[dict[str, Any], dict[str, str]]:
    """The configuration and secrets of the ``oauth`` sign-in of the Google connectors
    (``syna_connector_google_common``) for this grant."""
    client_id, client_secret = oauth.client_credentials()
    return (
        {"auth": "oauth", "client_id": client_id},
        {"client_secret": client_secret, "refresh_token": crypto.decrypt(account.refresh_token)},
    )


# --- Disconnecting --------------------------------------------------------------


async def _revoke(account: GoogleAccount) -> bool:
    try:
        return await oauth.revoke(crypto.decrypt(account.refresh_token))
    except crypto.DecryptionError:
        return False


async def _forget(session: AsyncSession, account: GoogleAccount) -> bool:
    """Revoke the grant at Google, then delete it whatever Google answered."""
    revoked = await _revoke(account)
    await session.execute(delete(GoogleAccount).where(GoogleAccount.id == account.id))
    return revoked


async def disconnect(session: AsyncSession, user_id: uuid.UUID) -> None:
    await lock_person(session, user_id)
    account = await get_account(session, user_id)
    if account is None:
        return
    revoked = await _forget(session, account)
    await events.emit(
        session,
        "google_account.disconnect",
        target_type="user",
        target_id=user_id,
        metadata={"revoked": revoked},
    )


async def _on_deactivate(session: AsyncSession, event: events.Event) -> None:
    """Deactivating an account ends its Google connection too."""
    if event.target_id is None:
        return
    # Deactivating locked the account already; a connection in flight waits for it, then
    # finds the account inactive.
    await lock_person(session, uuid.UUID(event.target_id))
    account = await get_account(session, uuid.UUID(event.target_id))
    if account is not None:
        await _forget(session, account)


events.subscribe(_on_deactivate, actions=["user.deactivate"])
