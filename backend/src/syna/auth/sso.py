"""Single sign-on: the identity providers of the instance and what a sign-in means for accounts.

Flow
----
1. ``GET /auth/oidc/{provider_id}/start`` (:func:`begin`) redirects the browser
   to the provider. ``state``, ``nonce`` and the PKCE verifier travel in a
   short-lived, encrypted, http-only cookie bound to this browser.
2. The provider redirects back to ``<SYNA_PUBLIC_BASE_URL>/api/v1/auth/oidc/callback``,
   the only redirect URI. :func:`complete` checks the state, trades the code
   for tokens, validates the id token (``syna.auth.oidc``) and requires a
   verified email.
3. :func:`resolve_account` finds or creates the account, and the callback opens
   a session marked as single sign-on, then redirects to the app. A failure
   redirects to ``/login?sso_error=<code>``.

Accounts
--------
In this order: the account linked to the issuer and subject; else the account
with the same email, linked only when the provider's allowed domains cover
it; else a new account through ``provision_user`` when the domain is allowed
or a pending invite exists for the email; else ``oidc.invitation_required``.
A new account gets its personal workspace and accepts the pending invites of
its email; memberships come from invites only.

Functions add and flush; the caller commits.
"""

import json
import secrets
import time
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events
from syna.auth import oidc
from syna.auth.models import IdentityLink, IdentityProvider, User
from syna.auth.providers import Identity, oidc_provider, provision_user
from syna.auth.schemas import IdentityProviderCreate, IdentityProviderOut, IdentityProviderUpdate
from syna.config import get_settings
from syna.errors import ApiError, raise_on_unique
from syna.workspaces import invites
from syna.workspaces.models import Invite, Role

CALLBACK_PATH = "/api/v1/auth/oidc/callback"
FLOW_COOKIE = "syna_oidc"
FLOW_COOKIE_PATH = "/api/v1/auth/oidc"
FLOW_LIFETIME = 600

OidcError = oidc.OidcError


def _base_url() -> str:
    return get_settings().public_base_url.rstrip("/")


def redirect_uri() -> str:
    return _base_url() + CALLBACK_PATH


def login_url(error: str) -> str:
    """The sign-in page of the app, telling it why single sign-on failed."""
    return f"{_base_url()}/login?sso_error={error}"


def app_url(next_path: str | None) -> str:
    """Where to land after signing in: a path of the app, never another site."""
    if not next_path or not next_path.startswith("/") or next_path.startswith("//"):
        next_path = "/"
    if "\\" in next_path or any(ord(char) < 32 for char in next_path):
        next_path = "/"
    return _base_url() + next_path


# --- Providers (instance admin) ---------------------------------------------


def provider_out(provider: IdentityProvider) -> IdentityProviderOut:
    return IdentityProviderOut(
        id=provider.id,
        name=provider.name,
        issuer=provider.issuer,
        client_id=provider.client_id,
        scopes=provider.scopes,
        allowed_domains=provider.allowed_domains,
        enabled=provider.enabled,
        redirect_uri=redirect_uri(),
        created_at=provider.created_at,
        updated_at=provider.updated_at,
    )


def _not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND, "identity_provider.not_found", "Identity provider not found"
    )


async def list_providers(
    session: AsyncSession, *, enabled_only: bool = False
) -> list[IdentityProvider]:
    stmt = select(IdentityProvider).order_by(IdentityProvider.name, IdentityProvider.id)
    if enabled_only:
        stmt = stmt.where(IdentityProvider.enabled)
    return list(await session.scalars(stmt))


async def get_provider(session: AsyncSession, provider_id: uuid.UUID) -> IdentityProvider:
    provider = await session.get(IdentityProvider, provider_id)
    if provider is None:
        raise _not_found()
    return provider


async def create_provider(
    session: AsyncSession, payload: IdentityProviderCreate
) -> IdentityProvider:
    provider = IdentityProvider(
        name=payload.name,
        issuer=payload.issuer,
        client_id=payload.client_id,
        client_secret=crypto.encrypt(payload.client_secret),
        scopes=payload.scopes,
        allowed_domains=list(dict.fromkeys(payload.allowed_domains)),
        enabled=payload.enabled,
    )
    session.add(provider)
    await session.flush()
    await events.emit(
        session,
        "identity_provider.create",
        target_type="identity_provider",
        target_id=provider.id,
        metadata={
            "name": provider.name,
            "issuer": provider.issuer,
            "allowed_domains": provider.allowed_domains,
            "enabled": provider.enabled,
        },
    )
    return provider


async def update_provider(
    session: AsyncSession, provider_id: uuid.UUID, payload: IdentityProviderUpdate
) -> IdentityProvider:
    provider = await get_provider(session, provider_id)
    changes: dict[str, Any] = {}
    for name, value in payload.model_dump(exclude_unset=True).items():
        if value is None:
            continue
        if name == "client_secret":
            provider.client_secret = crypto.encrypt(value)
            changes[name] = "replaced"
            continue
        if name == "allowed_domains":
            value = list(dict.fromkeys(value))
        if getattr(provider, name) != value:
            changes[name] = {"from": getattr(provider, name), "to": value}
            setattr(provider, name, value)
    if changes:
        await session.flush()
        await events.emit(
            session,
            "identity_provider.update",
            target_type="identity_provider",
            target_id=provider.id,
            metadata={"name": provider.name, "changes": changes},
        )
    return provider


async def delete_provider(session: AsyncSession, provider_id: uuid.UUID) -> None:
    """Remove a provider. Links stay with the issuer: a provider set up again finds them."""
    provider = await get_provider(session, provider_id)
    await session.delete(provider)
    await session.flush()
    await events.emit(
        session,
        "identity_provider.delete",
        target_type="identity_provider",
        target_id=provider_id,
        metadata={"name": provider.name, "issuer": provider.issuer},
    )


# --- Flow -------------------------------------------------------------------


async def _enabled_provider(session: AsyncSession, provider_id: uuid.UUID) -> IdentityProvider:
    provider = await session.get(IdentityProvider, provider_id)
    if provider is None or not provider.enabled:
        raise OidcError("oidc.provider_unavailable", "This sign-in option is not available")
    return provider


async def begin(
    session: AsyncSession, provider_id: uuid.UUID, next_path: str | None
) -> tuple[str, str]:
    """The authorization URL of the provider and the flow cookie to set."""
    provider = await _enabled_provider(session, provider_id)
    document = await oidc.discover(provider.issuer)
    flow = {
        "provider_id": str(provider.id),
        "state": secrets.token_urlsafe(32),
        "nonce": secrets.token_urlsafe(32),
        "verifier": oidc.new_pkce_verifier(),
        "next": next_path,
        "expires_at": time.time() + FLOW_LIFETIME,
    }
    url = oidc.authorization_url(
        document,
        client_id=provider.client_id,
        redirect_uri=redirect_uri(),
        scopes=provider.scopes,
        state=flow["state"],
        nonce=flow["nonce"],
        verifier=flow["verifier"],
    )
    return url, crypto.encrypt(json.dumps(flow))


def read_flow(cookie: str | None, state: str | None) -> dict[str, Any]:
    """The flow of this browser, if it has not expired and ``state`` is its own."""
    try:
        flow = json.loads(crypto.decrypt(cookie)) if cookie else None
    except (crypto.DecryptionError, ValueError):
        flow = None
    if (
        not isinstance(flow, dict)
        or flow.get("expires_at", 0) < time.time()
        or not state
        or not secrets.compare_digest(str(flow.get("state")).encode(), state.encode())
    ):
        raise OidcError(
            "oidc.invalid_state", "This sign-in expired or was started elsewhere: try again"
        )
    return flow


def _email_verified(claims: dict[str, Any]) -> bool:
    # Some providers send the boolean as a string.
    return claims.get("email_verified") in (True, "true")


async def complete(
    session: AsyncSession, flow: dict[str, Any], code: str
) -> tuple[IdentityProvider, User]:
    """Finish the sign-in: tokens, id token, then the account. Raises OidcError or ApiError."""
    provider = await _enabled_provider(session, uuid.UUID(flow["provider_id"]))
    document = await oidc.discover(provider.issuer)
    tokens = await oidc.exchange_code(
        document,
        client_id=provider.client_id,
        client_secret=crypto.decrypt(provider.client_secret),
        code=code,
        redirect_uri=redirect_uri(),
        verifier=flow["verifier"],
    )
    claims = await oidc.validate_id_token(
        document,
        issuer=provider.issuer,
        client_id=provider.client_id,
        id_token=tokens["id_token"],
        nonce=flow["nonce"],
    )
    if "email" not in claims and isinstance(tokens.get("access_token"), str):
        extra = await oidc.userinfo(document, tokens["access_token"], claims["sub"])
        claims = {**{k: v for k, v in extra.items() if k not in claims}, **claims}
    if not isinstance(claims.get("email"), str) or "@" not in claims["email"]:
        raise OidcError(
            "oidc.email_missing", "The identity provider did not share an email address"
        )
    if not _email_verified(claims):
        raise OidcError(
            "oidc.email_not_verified", "Verify your email address with the identity provider first"
        )
    return provider, await resolve_account(session, provider, claims)


# --- Accounts ---------------------------------------------------------------


def _deactivated() -> ApiError:
    return ApiError(
        status.HTTP_403_FORBIDDEN, "auth.account_deactivated", "This account is deactivated"
    )


def _display_name(claims: dict[str, Any], email: str) -> str:
    name = claims.get("name")
    if not isinstance(name, str) or not name.strip():
        parts = [claims.get("given_name"), claims.get("family_name")]
        name = " ".join(part for part in parts if isinstance(part, str) and part.strip())
    return (name.strip() or email.split("@")[0])[:120]


async def _pending_invites(session: AsyncSession, email: str) -> list[Invite]:
    pending = select(Invite).where(
        Invite.email == email, Invite.accepted_at.is_(None), Invite.expires_at > func.now()
    )
    from syna.databases.handover import hold_writers

    # Before the invites, as every acceptance does: rows assigned to them change hands.
    waiting = (await session.scalars(pending)).all()
    held = {invite.workspace_id for invite in waiting}
    await invites.hold_groups(session, waiting)
    await hold_writers(session, *held)
    # One sent meanwhile by another workspace keeps waiting: its link still works.
    rows = await session.scalars(
        pending.where(Invite.workspace_id.in_(held))
        .order_by(Invite.role == Role.GUEST, Invite.created_at)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return [invite for invite in rows.all() if await invites.still_grants(session, invite)]


async def resolve_account(
    session: AsyncSession, provider: IdentityProvider, claims: dict[str, Any]
) -> User:
    """The account of a verified identity, linked or created as described in the module."""
    issuer, subject = claims["iss"], str(claims["sub"])
    email = claims["email"].strip().lower()
    linked = await session.scalar(
        select(User)
        .join(IdentityLink, IdentityLink.user_id == User.id)
        .where(IdentityLink.issuer == issuer, IdentityLink.subject == subject)
    )
    if linked is not None:
        if not linked.is_active:
            raise _deactivated()
        return linked

    domain_allowed = email.rsplit("@", 1)[1] in provider.allowed_domains
    existing = await session.scalar(select(User).where(User.email == email))
    pending = [] if existing is not None else await _pending_invites(session, email)
    if existing is not None and not domain_allowed:
        # Linking hands the account to whoever controls this email at the provider.
        # Any provider can assert any address, even as verified (a self-service or
        # misconfigured tenant): only a provider the instance admin trusts for this
        # domain may take over an account that already exists.
        raise OidcError(
            "oidc.link_refused",
            "An account with this email already exists: sign in with your password",
        )
    identity = Identity(
        provider=oidc_provider.key,
        subject=subject,
        email=email,
        name=_display_name(claims, email),
    )
    # Two first sign-ins of the same new person can run at the same time.
    with raise_on_unique({"uq_users_email": _retry}):
        user = await provision_user(
            session, identity, {"may_create": domain_allowed or bool(pending)}
        )
    with raise_on_unique({"uq_identity_links_issuer_subject": _retry}):
        session.add(IdentityLink(user_id=user.id, issuer=issuer, subject=subject))
        await session.flush()
    await events.emit(
        session,
        "user.link_identity",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        metadata={"email": email, "issuer": issuer, "identity_provider_id": provider.id},
    )
    if existing is None:
        for invite in pending:
            await session.refresh(invite)
            if invite.accepted_at is not None:
                continue  # Closed by a better one of the same workspace.
            await invites.accept_invite(session, invite, user)
    return user


def _retry() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "request.conflict",
        "The account was being created at the same time: sign in again",
    )
