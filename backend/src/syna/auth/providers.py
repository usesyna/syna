"""Identity providers and the one place where accounts come into being.

Every identity flow (first-time setup, accepting an invite, signing in, and
later OIDC) proves who the person is in its own way and then calls
:func:`provision_user`. That function returns the account of the identity,
creating it when the provider allows the flow to.

An :class:`AuthProvider` is listed by ``GET /api/v1/instance`` so the sign-in
screen knows what to offer. The core ships :class:`LocalProvider`; extensions
add others with ``registry.add_auth_provider``.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth.models import User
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


local_provider = LocalProvider()


def providers() -> list[AuthProvider]:
    return [local_provider, *registry.auth_providers]


def _provider(key: str) -> AuthProvider:
    for provider in providers():
        if provider.key == key:
            return provider
    raise LookupError(f"Unknown auth provider: {key}")


async def provision_user(
    session: AsyncSession, identity: Identity, claims: Mapping[str, Any] | None = None
) -> User:
    """Return the active account of ``identity``, creating it if the provider allows.

    A new account gets its personal workspace. A deactivated account is refused.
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
