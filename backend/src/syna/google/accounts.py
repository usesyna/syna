"""Connecting, using and disconnecting the Google account of a person.

Functions add and flush; the caller commits. See ``syna.google`` for the flow.
"""

import json
import secrets
import time
import uuid
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events
from syna.auth.oidc import new_pkce_verifier
from syna.auth.sso import app_url
from syna.config import get_settings
from syna.google import configured, oauth
from syna.google.models import GoogleAccount

CALLBACK_PATH = "/api/v1/google/callback"
FLOW_COOKIE = "syna_google"
FLOW_COOKIE_PATH = "/api/v1/google"
FLOW_LIFETIME = 600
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


def begin(user_id: uuid.UUID, scopes: list[str], next_path: str | None) -> tuple[str, str]:
    """The authorization URL at Google and the flow cookie to set."""
    if not configured():
        raise GoogleError("google.not_configured", "Google sign-in is not set up on this server")
    flow = {
        "user_id": str(user_id),
        "state": secrets.token_urlsafe(32),
        "verifier": new_pkce_verifier(),
        "scopes": list(dict.fromkeys(scopes)),
        "next": next_path,
        "expires_at": time.time() + FLOW_LIFETIME,
    }
    url = oauth.authorization_url(
        redirect_uri=redirect_uri(),
        scopes=[*oauth.IDENTITY_SCOPES, *flow["scopes"]],
        state=flow["state"],
        verifier=flow["verifier"],
    )
    return url, crypto.encrypt(json.dumps(flow))


def read_flow(cookie: str | None) -> dict[str, Any] | None:
    """The flow of this browser, or None when there is none or it cannot be read."""
    try:
        flow = json.loads(crypto.decrypt(cookie)) if cookie else None
    except (crypto.DecryptionError, ValueError):
        return None
    return flow if isinstance(flow, dict) else None


def check_flow(
    flow: dict[str, Any] | None, state: str | None, user_id: uuid.UUID | None
) -> tuple[dict[str, Any], uuid.UUID]:
    """The flow and its person: it must not have expired, ``state`` must be its own and the
    person signed in the one who started it."""
    if (
        flow is None
        or flow.get("expires_at", 0) < time.time()
        or not state
        or not secrets.compare_digest(str(flow.get("state")).encode(), state.encode())
        or user_id is None
        or flow.get("user_id") != str(user_id)
    ):
        raise GoogleError(
            "google.invalid_state", "This connection expired or was started elsewhere: try again"
        )
    return flow, user_id


async def complete(
    session: AsyncSession, user_id: uuid.UUID, flow: dict[str, Any], code: str
) -> GoogleAccount:
    """Exchange the code and store the grant, which must hold every scope asked for, those
    naming the account included."""
    grant = await oauth.exchange_code(
        code=code, redirect_uri=redirect_uri(), verifier=str(flow["verifier"])
    )
    requested = oauth.scope_set([*oauth.IDENTITY_SCOPES, *(flow.get("scopes") or ())])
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
    account = await get_account(session, uuid.UUID(event.target_id))
    if account is not None:
        await _forget(session, account)


events.subscribe(_on_deactivate, actions=["user.deactivate"])
