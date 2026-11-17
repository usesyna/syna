"""Identity providers and the one place where accounts come into being.

Every identity flow (first-time setup, accepting an invite, signing in, and
single sign-on) proves who the person is in its own way and then calls
:func:`provision_user`. That function returns the account of the identity,
creating it when the provider allows the flow to.

An :class:`AuthProvider` is listed by ``GET /api/v1/instance`` so the sign-in
screen knows what to offer; one that defines ``is_available(session)`` is
listed only while it returns True. The core ships :class:`LocalProvider` and
:class:`OidcProvider`; extensions add others with ``registry.add_auth_provider``.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth.models import IdentityProvider, User
from syna.errors import ApiError
from syna.extensions import registry
from syna.security import hash_password
from syna.workspaces import service as workspaces
from syna.workspaces.models import WorkspaceKind


@dataclass(frozen=True, slots=True)
class Identity:
    """A person as vouched for by a provider."""

    provider: str
    # Stable identifier of the person at the provider.
    subject: str
    email: str
    name: str


class AuthProvider(Protocol):
    key: str
    label: str
    # How the sign-in screen offers it: a form, or a button that redirects.
    kind: Literal["password", "redirect"]

    async def new_user(self, identity: Identity, claims: Mapping[str, Any]) -> User:
        """Build the account for an identity seen for the first time.

        Raise ``syna.errors.ApiError`` when this flow may not create accounts.
        """
        ...


class LocalProvider:
    """Email and password. Accounts come from first-time setup or from an invite.

    Claims: ``password`` (required to create an account) and ``instance_admin``.
    """

    key = "local"
    label = "Email and password"
    kind: Literal["password", "redirect"] = "password"

    async def new_user(self, identity: Identity, claims: Mapping[str, Any]) -> User:
        password = claims.get("password")
        if not password:
            raise ApiError(
                status.HTTP_403_FORBIDDEN, "auth.invite_only", "Accounts are created by invitation"
            )
        return User(
            email=identity.email,
            name=identity.name,
            # argon2 is deliberately slow: keep it off the event loop.
            password_hash=await asyncio.to_thread(hash_password, password),
            is_instance_admin=bool(claims.get("instance_admin")),
        )


class OidcProvider:
    """Single sign-on through the OpenID Connect providers of the instance (``syna.auth.sso``).

    Claims: ``may_create`` (required to create an account), set by the flow when
    the email domain is allowed by the provider or a pending invite exists.
    """

    key = "oidc"
    label = "Single sign-on"
    kind: Literal["password", "redirect"] = "redirect"

    async def is_available(self, session: AsyncSession) -> bool:
        enabled = await session.scalar(
            select(IdentityProvider.id).where(IdentityProvider.enabled).limit(1)
        )
        return enabled is not None

    async def new_user(self, identity: Identity, claims: Mapping[str, Any]) -> User:
        if not claims.get("may_create"):
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "oidc.invitation_required",
                "There is no account for this email: ask for an invitation",
            )
        return User(email=identity.email, name=identity.name, password_hash=None)


local_provider = LocalProvider()
oidc_provider = OidcProvider()


def providers() -> list[AuthProvider]:
    return [local_provider, oidc_provider, *registry.auth_providers]


async def available_providers(session: AsyncSession) -> list[AuthProvider]:
    """The providers the sign-in screen offers now."""
    offered = []
    for provider in providers():
        is_available = getattr(provider, "is_available", None)
        if is_available is None or await is_available(session):
            offered.append(provider)
    return offered


def _provider(key: str) -> AuthProvider:
    for provider in providers():
        if provider.key == key:
            return provider
    raise LookupError(f"Unknown auth provider: {key}")


async def provision_user(
    session: AsyncSession, identity: Identity, claims: Mapping[str, Any] | None = None
) -> User:
    """Return the active account of ``identity``, creating it if the provider allows.

    A new account gets its personal workspace, unless the claims say
    ``personal_workspace: False`` (an account created to accept a guest
    invitation). A deactivated account is refused.
    """
    user = await session.scalar(select(User).where(User.email == identity.email))
    if user is not None:
        if not user.is_active:
            raise ApiError(
                status.HTTP_403_FORBIDDEN, "auth.account_deactivated", "This account is deactivated"
            )
        return user
    user = await _provider(identity.provider).new_user(identity, claims or {})
    session.add(user)
    await session.flush()
    if (claims or {}).get("personal_workspace", True):
        await workspaces.create_workspace(
            session, name=user.name, kind=WorkspaceKind.PERSONAL, owner_id=user.id
        )
    await events.emit(
        session,
        "user.create",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        metadata={"email": user.email, "provider": identity.provider},
    )
    return user
