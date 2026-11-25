"""Syna as the authorization server of its MCP server, for the SDK's OAuth handlers.

The handlers validate the requests (PKCE, redirect URIs, client authentication);
this provider stores clients, requests and grants. A grant's access token is
the value of an ordinary personal access token (``syna.auth.service``), so every
check made when a token is created is made here too.
"""

import unicodedata
import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy import delete, func, select, update

from syna import crypto, events
from syna.auth import service as auth_service
from syna.auth.principal import principal_of_user
from syna.config import get_settings
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.instance import settings as instance_settings
from syna.mcp.server import mcp_url
from syna.oauth import (
    ACCESS_TOKEN_LIFETIME,
    PENDING_REQUEST_LIFETIME,
    REFRESH_IDLE_LIFETIME,
    SCOPE,
    UNUSED_CLIENT_LIFETIME,
)
from syna.oauth.models import OAuthAuthorization, OAuthClient, OAuthGrant
from syna.security import OAUTH_REFRESH_PREFIX, hash_token, new_token

# Schemes a redirect must never use, whatever the client says.
_DANGEROUS_SCHEMES = {"javascript", "data", "file", "vbscript", "blob", "about"}
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
NAME_MAX = 120


class RegisteredClient(OAuthClientInformationFull):
    """A client as the handlers see it.

    Scopes mean nothing here: what a client reaches is chosen on the consent page. A
    request may name any scope; every grant is reported with the scope ``mcp``.
    """

    def validate_scope(self, requested_scope: str | None) -> list[str] | None:
        return requested_scope.split() if requested_scope else None


def _clean(text: str) -> str:
    """Text a client chose, on one line and without control or formatting characters."""
    kept = "".join(char for char in text if unicodedata.category(char)[0] != "C" or char == " ")
    return " ".join(kept.split())


def redirect_host(redirect_uri: str) -> str:
    """Where the code goes: the host of the redirect URI, or its scheme for an app."""
    parts = urlsplit(redirect_uri)
    return _clean(parts.hostname or f"{parts.scheme}:")[:80]


def client_name(registration: dict) -> str:
    name = registration.get("client_name")
    return _clean(name)[:NAME_MAX] if isinstance(name, str) and _clean(name) else "MCP client"


def connection_name(registration: dict, redirect_uri: str) -> str:
    """The name of the token: the client's name and the host it redirects to."""
    suffix = f" ({redirect_host(redirect_uri)})"
    return client_name(registration)[: NAME_MAX - len(suffix)].rstrip() + suffix


def _redirect_allowed(uri: AnyUrl) -> bool:
    scheme = uri.scheme.lower()
    if scheme in _DANGEROUS_SCHEMES or uri.fragment:
        return False
    if scheme == "http":
        return (uri.host or "").strip("[]") in _LOOPBACK
    return True


def _client_id(client: OAuthClientInformationFull) -> uuid.UUID:
    return uuid.UUID(client.client_id)


def _information(client: OAuthClient) -> RegisteredClient:
    return RegisteredClient.model_validate(
        {
            **client.registration,
            "client_id": str(client.id),
            "client_secret": crypto.decrypt(client.client_secret) if client.client_secret else None,
        }
    )


def _tokens(access: str, refresh: str) -> OAuthToken:
    return OAuthToken(
        access_token=access,
        token_type="Bearer",
        expires_in=int(ACCESS_TOKEN_LIFETIME.total_seconds()),
        refresh_token=refresh,
        scope=SCOPE,
    )


class SynaProvider:
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        try:
            id = uuid.UUID(client_id)
        except ValueError:
            return None
        async with SessionLocal() as session:
            client = await session.get(OAuthClient, id)
        return None if client is None else _information(client)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            if not _redirect_allowed(uri):
                raise RegistrationError(
                    "invalid_redirect_uri",
                    "Redirect URIs must use https, http on a loopback address or an app scheme",
                )
        now = datetime.now(UTC)
        async with SessionLocal() as session:
            # Clients that never got a grant are forgotten after a while unused.
            await session.execute(
                delete(OAuthClient).where(
                    func.coalesce(OAuthClient.last_used_at, OAuthClient.created_at)
                    < now - UNUSED_CLIENT_LIFETIME,
                    ~select(OAuthGrant.id).where(OAuthGrant.client_id == OAuthClient.id).exists(),
                )
            )
            session.add(
                OAuthClient(
                    id=_client_id(client_info),
                    registration=client_info.model_dump(
                        mode="json", exclude={"client_id", "client_secret"}, exclude_none=True
                    ),
                    client_secret=(
                        crypto.encrypt(client_info.client_secret)
                        if client_info.client_secret
                        else None
                    ),
                )
            )
            await session.commit()

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """Keep the request and send the person to the consent page of the web application."""
        if params.resource is not None and params.resource.rstrip("/") != mcp_url():
            raise AuthorizeError("invalid_target", "The resource must be the MCP server of Syna")
        async with SessionLocal() as session:
            if not (await instance_settings.get_settings(session)).mcp_enabled:
                raise AuthorizeError(
                    "temporarily_unavailable", "The MCP server is switched off on this instance"
                )
            now = datetime.now(UTC)
            await session.execute(
                delete(OAuthAuthorization).where(OAuthAuthorization.expires_at < now)
            )
            request = OAuthAuthorization(
                client_id=_client_id(client),
                redirect_uri=str(params.redirect_uri),
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                code_challenge=params.code_challenge,
                state=params.state,
                scopes=params.scopes or [SCOPE],
                resource=params.resource,
                expires_at=now + PENDING_REQUEST_LIFETIME,
            )
            session.add(request)
            await session.execute(
                update(OAuthClient)
                .where(OAuthClient.id == _client_id(client))
                .values(last_used_at=now)
            )
            await session.commit()
        base = get_settings().public_base_url.rstrip("/")
        return f"{base}/oauth/consent?request={request.id}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        async with SessionLocal() as session:
            approved = await session.scalar(
                select(OAuthAuthorization).where(
                    OAuthAuthorization.code_hash == hash_token(authorization_code),
                    OAuthAuthorization.client_id == _client_id(client),
                )
            )
        if approved is None or approved.user_id is None:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=approved.scopes,
            expires_at=approved.expires_at.timestamp(),
            client_id=client.client_id,
            code_challenge=approved.code_challenge,
            redirect_uri=AnyUrl(approved.redirect_uri),
            redirect_uri_provided_explicitly=approved.redirect_uri_provided_explicitly,
            resource=approved.resource,
            subject=str(approved.user_id),
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        """Use the code once and create the grant, with the choices made on the consent page."""
        async with SessionLocal() as session:
            approved = await session.scalar(
                delete(OAuthAuthorization)
                .where(
                    OAuthAuthorization.code_hash == hash_token(authorization_code.code),
                    OAuthAuthorization.client_id == _client_id(client),
                    OAuthAuthorization.expires_at > func.clock_timestamp(),
                    OAuthAuthorization.user_id.is_not(None),
                )
                .returning(OAuthAuthorization)
            )
            if approved is None or approved.user_id is None:
                raise TokenError("invalid_grant", "authorization code does not exist")
            registered = await session.get(OAuthClient, _client_id(client))
            assert registered is not None
            events.set_actor(approved.user_id, None)
            now = datetime.now(UTC)
            try:
                pat, access = await auth_service.create_access_token(
                    session,
                    await principal_of_user(session, approved.user_id),
                    name=connection_name(registered.registration, approved.redirect_uri),
                    workspace_id=approved.workspace_id,
                    read_only=approved.read_only,
                    expires_at=now + REFRESH_IDLE_LIFETIME,
                    project_ids=None,
                    max_level_rank=None,
                    include_conversations=approved.include_conversations,
                    oauth=True,
                )
            except ApiError:
                raise TokenError("invalid_grant", "the approval no longer holds") from None
            refresh = new_token(OAUTH_REFRESH_PREFIX)
            session.add(
                OAuthGrant(
                    token_id=pat.id,
                    client_id=registered.id,
                    refresh_hash=hash_token(refresh),
                    access_expires_at=now + ACCESS_TOKEN_LIFETIME,
                    resource=approved.resource,
                    scopes=approved.scopes,
                )
            )
            registered.last_used_at = now
            await session.commit()
        return _tokens(access, refresh)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        return None

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        raise TokenError("invalid_grant", "refresh token does not exist")

    async def load_access_token(self, token: str) -> AccessToken | None:
        """Unused: the MCP server resolves its tokens itself (``syna.auth.principal``)."""
        return None

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        """Unused: a grant is revoked by deleting its token (``DELETE /auth/tokens/{id}``)."""


provider = SynaProvider()
