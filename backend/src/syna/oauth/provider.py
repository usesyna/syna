"""Syna as the authorization server of its MCP server, for the SDK's OAuth handlers.

The handlers validate the requests (PKCE, redirect URIs, client authentication);
this provider stores clients, requests and grants. A grant's access token is
the value of an ordinary personal access token (``syna.auth.service``), so every
check made when a token is created is made here too.
"""

import base64
import contextlib
import hashlib
import hmac
import re
import secrets
import unicodedata
import uuid
from dataclasses import dataclass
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
from sqlalchemy import delete, func, or_, select, update

from syna import crypto, events
from syna.auth import service as auth_service
from syna.auth.models import PersonalAccessToken
from syna.auth.principal import principal_of_token, principal_of_user
from syna.auth.token_locks import lock_tokens_for_change
from syna.config import get_settings
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.instance import settings as instance_settings
from syna.mcp.server import mcp_url
from syna.oauth import (
    ACCESS_TOKEN_LIFETIME,
    LINK_CALLBACK_PATH,
    LINK_SCOPE,
    PENDING_PER_ADDRESS,
    PENDING_PER_CLIENT,
    PENDING_REQUEST_LIFETIME,
    REDIRECT_URI_MAX_LENGTH,
    REDIRECT_URIS_MAX,
    REFRESH_IDLE_LIFETIME,
    REFRESH_REUSE_GRACE,
    SCOPE,
    STATE_MAX_LENGTH,
    UNUSED_CLIENT_LIFETIME,
    canonical_url,
    issuer,
    link_resource,
)
from syna.oauth.models import (
    OAuthAuthorization,
    OAuthClient,
    OAuthGrant,
    OAuthSpentRefreshToken,
)
from syna.security import OAUTH_ACCESS_PREFIX, OAUTH_REFRESH_PREFIX, hash_token, new_token

_S256_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")


def _s256_challenge(value: str) -> bool:
    """RFC 7636 4.2: a SHA-256 digest, 32 bytes, in canonical base64url without padding;
    any other value matches no verifier."""
    if not _S256_CHALLENGE.fullmatch(value):
        return False
    digest = base64.urlsafe_b64decode(value + "=")
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == value


# RFC 7636 4.1: 43 to 128 unreserved characters.
CODE_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
# Schemes a redirect must never use, whatever the client says.
_DANGEROUS_SCHEMES = {"javascript", "data", "file", "vbscript", "blob", "about"}
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
NAME_MAX = 120


class RegisteredClient(OAuthClientInformationFull):
    """A client as the handlers see it.

    What a client reaches is chosen on the consent page, not by scopes: whatever it asks
    for, the one scope granted is ``mcp``, stored with the grant and returned with every
    token, so a refresh can only ask for that one. Only a client that asks for ``linked``,
    and nothing else, gets that one instead.
    """

    def validate_scope(self, requested_scope: str | None) -> list[str] | None:
        return [LINK_SCOPE] if requested_scope == LINK_SCOPE else [SCOPE]


def resource_of(scopes: list[str]) -> str:
    """The one resource a grant with these scopes is for."""
    return link_resource() if scopes == [LINK_SCOPE] else mcp_url()


def _link_redirect(redirect_uri: str) -> bool:
    """Whether a redirect leads to the page of a Syna server where links come back."""
    parts = urlsplit(redirect_uri)
    return (
        parts.scheme in ("https", "http")
        and parts.path == LINK_CALLBACK_PATH
        and not (parts.query or parts.fragment or parts.username or parts.password)
    )


def _clean(text: str) -> str:
    """Text a client chose, on one line and without control or formatting characters."""
    kept = "".join(char for char in text if unicodedata.category(char)[0] != "C" or char == " ")
    return " ".join(kept.split())


def redirect_origin(redirect_uri: str) -> str:
    """Where the code goes, in full: scheme, host and any port other than the default one,
    or the scheme alone for an app that has no host."""
    parts = urlsplit(redirect_uri)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is not None and port != {"http": 80, "https": 443}.get(scheme):
        host = f"{host}:{port}"
    return _clean(f"{scheme}://{host}" if host else f"{scheme}:")


def local_app(redirect_uri: str) -> bool:
    """Whether the code goes to an app on the person's device rather than to a website."""
    return urlsplit(redirect_uri).scheme.lower() != "https"


def _shortened(text: str, limit: int) -> str:
    """Cut in the middle, so that the end of a host, its registrable domain, stays visible."""
    if len(text) <= limit:
        return text
    tail = (limit - 1) * 2 // 3
    return f"{text[: limit - 1 - tail]}…{text[-tail:]}"


def client_name(registration: dict) -> str:
    name = registration.get("client_name")
    return _clean(name)[:NAME_MAX] if isinstance(name, str) and _clean(name) else "MCP client"


def connection_name(registration: dict, redirect_uri: str) -> str:
    """The name of the token: the client's name and the origin it redirects to."""
    suffix = f" ({_shortened(redirect_origin(redirect_uri), 80)})"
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


# A refresh token is the family secret of its grant, its generation, a random part and a
# signature with a key of the instance (``SYNA_SECRET_KEY``): only a token Syna issued reads
# as one, so a damaged or made-up value never revokes anything.
_FAMILY_LENGTH = 22
_GENERATION_LENGTH = 8
_SIGNATURE_LENGTH = 22
_REFRESH_LENGTH = _FAMILY_LENGTH + _GENERATION_LENGTH + 22 + _SIGNATURE_LENGTH


def _signature(body: str) -> str:
    secret = get_settings().secret_key.get_secret_value().encode()
    key = hashlib.sha256(b"syna oauth refresh tokens v1:" + secret).digest()
    mac = hmac.new(key, body.encode(), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def _refresh_token(family: str, generation: int) -> str:
    body = f"{family}{generation:0{_GENERATION_LENGTH}x}{secrets.token_urlsafe(16)}"
    return f"{OAUTH_REFRESH_PREFIX}{body}{_signature(body)}"


@dataclass(frozen=True)
class _Issued:
    family: str
    generation: int


def _issued(refresh_token: str) -> _Issued | None:
    """The family and generation of a refresh token Syna issued, None for anything else."""
    rest = refresh_token.removeprefix(OAUTH_REFRESH_PREFIX)
    if rest == refresh_token or len(rest) != _REFRESH_LENGTH:
        return None
    body, signature = rest[:-_SIGNATURE_LENGTH], rest[-_SIGNATURE_LENGTH:]
    if not hmac.compare_digest(signature, _signature(body)):
        return None
    generation = body[_FAMILY_LENGTH : _FAMILY_LENGTH + _GENERATION_LENGTH]
    if not all(char in "0123456789abcdef" for char in generation):
        return None
    return _Issued(body[:_FAMILY_LENGTH], int(generation, 16))


def _retried(grant: OAuthGrant, refresh_token: str) -> bool:
    """Whether this is the token just before the current one of the link of another server,
    which asks again because the answer was lost. Each retry moves the grant on, so a token
    is taken back once. Never for a client of the MCP server."""
    issued = _issued(refresh_token)
    return (
        grant.scopes == [LINK_SCOPE]
        and issued is not None
        and grant.family_hash == hash_token(issued.family)
        and grant.generation == issued.generation + 1
    )


def _tokens(access: str, refresh: str, scopes: list[str]) -> OAuthToken:
    return OAuthToken(
        access_token=access,
        token_type="Bearer",
        expires_in=int(ACCESS_TOKEN_LIFETIME.total_seconds()),
        refresh_token=refresh,
        scope=" ".join(scopes),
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
        registration = client_info.model_dump(
            mode="json", exclude={"client_id", "client_secret"}, exclude_none=True
        )
        uris = client_info.redirect_uris or []
        if len(uris) > REDIRECT_URIS_MAX or any(
            len(str(uri)) > REDIRECT_URI_MAX_LENGTH for uri in uris
        ):
            raise RegistrationError("invalid_client_metadata", "The registration is too large")
        for uri in uris:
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
                    registration=registration,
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
        scopes = params.scopes or [SCOPE]
        linking = scopes == [LINK_SCOPE]
        # RFC 8707: the grant is bound to the MCP server of Syna, named or implied. A link
        # names what it is for: nothing is implied.
        named = canonical_url(params.resource) if params.resource is not None else None
        if named != resource_of(scopes) and (linking or params.resource is not None):
            raise AuthorizeError("invalid_target", "The resource and the scope do not match")
        if linking and not _link_redirect(str(params.redirect_uri)):
            raise AuthorizeError("invalid_request", "A link comes back to a Syna server only")
        if not _s256_challenge(params.code_challenge):
            raise AuthorizeError("invalid_request", "The code challenge is not an S256 challenge")
        if params.state is not None and len(params.state) > STATE_MAX_LENGTH:
            raise AuthorizeError("invalid_request", "The state is too long")
        source_ip = events.request_context().ip
        async with SessionLocal() as session:
            settings = await instance_settings.get_settings(session)
            if linking and not settings.accept_links:
                raise AuthorizeError(
                    "temporarily_unavailable", "This instance does not accept links"
                )
            if not linking and not settings.mcp_enabled:
                raise AuthorizeError(
                    "temporarily_unavailable", "The MCP server is switched off on this instance"
                )
            now = datetime.now(UTC)
            await session.execute(
                delete(OAuthAuthorization).where(OAuthAuthorization.expires_at < now)
            )
            # One request at a time takes a place, per client then per address.
            for key in (
                f"oauth-pending-client:{client.client_id}",
                f"oauth-pending-ip:{source_ip}",
            ):
                await session.execute(
                    select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0)))
                )
            waiting = select(func.count()).where(OAuthAuthorization.user_id.is_(None))
            for_client = await session.scalar(
                waiting.where(OAuthAuthorization.client_id == _client_id(client))
            )
            for_address = (
                await session.scalar(waiting.where(OAuthAuthorization.source_ip == source_ip))
                if source_ip is not None
                else 0
            )
            if for_client >= PENDING_PER_CLIENT or for_address >= PENDING_PER_ADDRESS:
                raise AuthorizeError(
                    "temporarily_unavailable", "Too many requests are waiting for an answer"
                )
            request = OAuthAuthorization(
                client_id=_client_id(client),
                redirect_uri=str(params.redirect_uri),
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                code_challenge=params.code_challenge,
                state=params.state,
                scopes=scopes,
                resource=resource_of(scopes),
                expires_at=now + PENDING_REQUEST_LIFETIME,
                source_ip=source_ip[:45] if source_ip else None,
            )
            session.add(request)
            await session.execute(
                update(OAuthClient)
                .where(OAuthClient.id == _client_id(client))
                .values(last_used_at=now)
            )
            await session.commit()
        return f"{issuer()}/oauth/consent?request={request.id}"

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

    async def redirect_uri_of(self, authorization_code: str) -> str | None:
        """The redirect URI a code was asked for with, for a client that leaves it out of the
        exchange (OAuth 2.1); one that sends it must send exactly that one. None when the
        request named none either: then the exchange names none."""
        async with SessionLocal() as session:
            return await session.scalar(
                select(OAuthAuthorization.redirect_uri).where(
                    OAuthAuthorization.code_hash == hash_token(authorization_code),
                    OAuthAuthorization.redirect_uri_provided_explicitly,
                )
            )

    async def resource_meant(self, code: object, refresh_token: object) -> str | None:
        """The resource the person approved, for the code or the refresh token of a request.
        None when it carries neither, or one Syna does not know."""
        async with SessionLocal() as session:
            if isinstance(code, str):
                return await session.scalar(
                    select(OAuthAuthorization.resource).where(
                        OAuthAuthorization.code_hash == hash_token(code)
                    )
                )
            if isinstance(refresh_token, str):
                return await session.scalar(
                    select(OAuthGrant.resource).where(
                        OAuthGrant.refresh_hash == hash_token(refresh_token)
                    )
                )
        return None

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        """Use the code once and create the grant, with the choices made on the consent page.

        The handler has checked the client and the verifier: a second exchange of the same
        code means it leaked, and what the first one got is revoked."""
        scopes = authorization_code.scopes
        if authorization_code.resource != resource_of(scopes):
            raise TokenError("invalid_target", "The code was issued for another resource")
        async with SessionLocal() as session:
            approved = await session.scalar(
                select(OAuthAuthorization)
                .where(
                    OAuthAuthorization.code_hash == hash_token(authorization_code.code),
                    OAuthAuthorization.client_id == _client_id(client),
                    OAuthAuthorization.expires_at > func.clock_timestamp(),
                    OAuthAuthorization.user_id.is_not(None),
                )
                .with_for_update()
            )
            if approved is None or approved.user_id is None:
                raise TokenError("invalid_grant", "authorization code does not exist")
            if approved.token_id is not None:
                events.set_actor(approved.user_id, None)
                with contextlib.suppress(ApiError):
                    await auth_service.delete_access_token(
                        session, approved.user_id, approved.token_id
                    )
                await session.commit()
                raise TokenError("invalid_grant", "authorization code was already used")
            if (
                scopes == [LINK_SCOPE]
                and not (await instance_settings.get_settings(session)).accept_links
            ):
                raise TokenError("invalid_grant", "this instance no longer accepts links")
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
                    linked=scopes == [LINK_SCOPE],
                )
            except ApiError:
                raise TokenError("invalid_grant", "the approval no longer holds") from None
            family = secrets.token_urlsafe(16)
            refresh = _refresh_token(family, 1)
            session.add(
                OAuthGrant(
                    token_id=pat.id,
                    client_id=registered.id,
                    refresh_hash=hash_token(refresh),
                    family_hash=hash_token(family),
                    generation=1,
                    access_expires_at=now + ACCESS_TOKEN_LIFETIME,
                    resource=authorization_code.resource,
                    scopes=scopes,
                )
            )
            registered.last_used_at = now
            approved.token_id = pat.id
            await session.commit()
        return _tokens(access, refresh, scopes)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        """The current refresh token of a grant.

        A refresh token Syna issued to the grant before, recognised by the hash kept at its
        replacement or by its signature and generation, was spent: it is refused, and unless
        it was replaced less than :data:`REFRESH_REUSE_GRACE` ago (a retry after a lost
        response), it was copied and the grant is revoked. For the link of another Syna
        server such a retry is answered, once (:func:`_retried`). A value Syna never issued, or
        another client presenting a spent token, changes nothing.
        """
        presented = hash_token(refresh_token)
        async with SessionLocal() as session:
            current = (
                await session.execute(
                    select(OAuthGrant, PersonalAccessToken.expires_at)
                    .join(PersonalAccessToken, PersonalAccessToken.id == OAuthGrant.token_id)
                    .where(
                        OAuthGrant.refresh_hash == presented,
                        OAuthGrant.client_id == _client_id(client),
                    )
                )
            ).one_or_none()
            if current is not None:
                grant, expires_at = current
                return RefreshToken(
                    token=refresh_token,
                    client_id=client.client_id,
                    scopes=grant.scopes,
                    expires_at=int(expires_at.timestamp()) if expires_at else None,
                    resource=grant.resource,
                )
            spent = (
                await session.execute(
                    select(
                        OAuthSpentRefreshToken.rotated_at,
                        OAuthGrant,
                        OAuthGrant.token_id,
                        PersonalAccessToken.user_id,
                        PersonalAccessToken.expires_at,
                    )
                    .join(OAuthGrant, OAuthGrant.id == OAuthSpentRefreshToken.grant_id)
                    .join(PersonalAccessToken, PersonalAccessToken.id == OAuthGrant.token_id)
                    .where(
                        OAuthSpentRefreshToken.token_hash == presented,
                        OAuthGrant.client_id == _client_id(client),
                    )
                )
            ).one_or_none()
            if spent is not None:
                if datetime.now(UTC) - spent.rotated_at <= REFRESH_REUSE_GRACE:
                    if not _retried(spent.OAuthGrant, refresh_token):
                        return None
                    return RefreshToken(
                        token=refresh_token,
                        client_id=client.client_id,
                        scopes=spent.OAuthGrant.scopes,
                        expires_at=int(spent.expires_at.timestamp()) if spent.expires_at else None,
                        resource=spent.OAuthGrant.resource,
                    )
            else:
                issued = _issued(refresh_token)
                if issued is None:
                    return None
                spent = (
                    await session.execute(
                        select(OAuthGrant.token_id, PersonalAccessToken.user_id)
                        .join(PersonalAccessToken, PersonalAccessToken.id == OAuthGrant.token_id)
                        .where(
                            OAuthGrant.family_hash == hash_token(issued.family),
                            OAuthGrant.client_id == _client_id(client),
                            # Replaced long enough ago that no row tells of its rotation.
                            OAuthGrant.generation > issued.generation,
                        )
                    )
                ).one_or_none()
                if spent is None:
                    return None
            events.set_actor(spent.user_id, None)
            try:
                await auth_service.delete_access_token(session, spent.user_id, spent.token_id)
            except ApiError:
                return None
            await session.commit()
        return None

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        """Rotate: a new access token on the token row, a new refresh token, and a grant that
        lives on for as long again."""
        if refresh_token.resource != resource_of(refresh_token.scopes):
            raise TokenError("invalid_target", "The grant was issued for another resource")
        presented = hash_token(refresh_token.token)
        async with SessionLocal() as session:
            recent = (
                select(OAuthSpentRefreshToken.grant_id)
                .where(
                    OAuthSpentRefreshToken.token_hash == presented,
                    OAuthSpentRefreshToken.rotated_at >= datetime.now(UTC) - REFRESH_REUSE_GRACE,
                )
                .scalar_subquery()
            )
            token_id = await session.scalar(
                select(OAuthGrant.token_id).where(
                    or_(OAuthGrant.refresh_hash == presented, OAuthGrant.id == recent),
                    OAuthGrant.client_id == _client_id(client),
                )
            )
            pat = None
            if token_id is not None:
                pat = (
                    await lock_tokens_for_change(
                        session,
                        select(PersonalAccessToken).where(PersonalAccessToken.id == token_id),
                    )
                ).one_or_none()
            # A concurrent refresh with the same token rotated it first.
            grant = await session.scalar(
                select(OAuthGrant)
                .where(OAuthGrant.token_id == token_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            retried = grant is not None and _retried(grant, refresh_token.token)
            if grant is not None and grant.refresh_hash != presented and not retried:
                grant = None
            if pat is None or grant is None or await principal_of_token(session, pat.id) is None:
                raise TokenError("invalid_grant", "refresh token does not exist")
            access = new_token(OAUTH_ACCESS_PREFIX)
            issued = _issued(refresh_token.token)
            if grant.family_hash is None or issued is None:
                # A grant from before families, or a token signed with an earlier secret
                # key: its next refresh token starts a family.
                family = secrets.token_urlsafe(16)
                grant.family_hash = hash_token(family)
                grant.generation = 0
            else:
                family = issued.family
            grant.generation += 1
            refresh = _refresh_token(family, grant.generation)
            now = datetime.now(UTC)
            pat.token_hash = hash_token(access)
            pat.expires_at = now + REFRESH_IDLE_LIFETIME
            # Only a recent replacement is a retry to tell apart; older ones are just spent.
            await session.execute(
                delete(OAuthSpentRefreshToken).where(
                    OAuthSpentRefreshToken.grant_id == grant.id,
                    OAuthSpentRefreshToken.rotated_at < now - REFRESH_REUSE_GRACE,
                )
            )
            # The token a retry takes the place of was never received. It gets no grace: should
            # anyone bring it, two hold this grant.
            if not retried:
                session.add(
                    OAuthSpentRefreshToken(grant_id=grant.id, token_hash=presented, rotated_at=now)
                )
            grant.refresh_hash = hash_token(refresh)
            grant.access_expires_at = now + ACCESS_TOKEN_LIFETIME
            await session.execute(
                update(OAuthClient)
                .where(OAuthClient.id == grant.client_id)
                .values(last_used_at=now)
            )
            await session.commit()
        return _tokens(access, refresh, refresh_token.scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        """Unused: the MCP server resolves its tokens itself (``syna.auth.principal``)."""
        return None

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        """Unused: see :meth:`revoke`."""

    async def revoke(self, client: OAuthClientInformationFull, token: str) -> None:
        """End the grant of any token Syna issued to this client (RFC 7009): its access token,
        its refresh token, or one spent before, which a client that lost an answer may hold.
        Anything else changes nothing."""
        presented = hash_token(token)
        found = [OAuthGrant.refresh_hash == presented, PersonalAccessToken.token_hash == presented]
        if (issued := _issued(token)) is not None:
            found.append(OAuthGrant.family_hash == hash_token(issued.family))
        async with SessionLocal() as session:
            grant = (
                await session.execute(
                    select(OAuthGrant.token_id, PersonalAccessToken.user_id)
                    .join(PersonalAccessToken, PersonalAccessToken.id == OAuthGrant.token_id)
                    .where(OAuthGrant.client_id == _client_id(client), or_(*found))
                )
            ).one_or_none()
            if grant is None:
                return
            events.set_actor(grant.user_id, None)
            with contextlib.suppress(ApiError):
                await auth_service.delete_access_token(session, grant.user_id, grant.token_id)
                await session.commit()


provider = SynaProvider()
