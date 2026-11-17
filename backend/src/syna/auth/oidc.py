"""OpenID Connect, the protocol side: discovery, the authorization code flow and id tokens.

Nothing here touches the database; ``syna.auth.sso`` decides what a validated
identity means for the accounts of the instance.

* :func:`discover` reads ``<issuer>/.well-known/openid-configuration`` and
  checks that it describes that issuer. Documents are cached for an hour.
* :func:`authorization_url` builds the redirect to the provider, with
  ``state``, ``nonce`` and a PKCE challenge (S256).
* :func:`exchange_code` trades the code for tokens at the token endpoint.
* :func:`validate_id_token` checks the signature against the provider's keys
  (JWKS, cached for an hour and fetched again when a token is signed with a key
  the cache does not know, which is how providers rotate keys), the issuer, the
  audience, the expiry and the nonce. Only asymmetric algorithms are accepted.
* :func:`userinfo` completes the claims when the id token lacks the email.

Every failure raises :class:`OidcError` with a stable code. HTTP goes through
httpx, without redirects and only to public addresses or those of
``SYNA_OIDC_ALLOWED_HOSTS`` (``syna.net``); tests replace :data:`transport`.
"""

import base64
import hashlib
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from syna import net
from syna.config import get_settings

CACHE_TTL = 3600
# Seconds of clock difference tolerated with the provider.
LEEWAY = 60
# Never "none" or a shared-secret (HS) algorithm.
_ASYMMETRIC_ALGORITHMS = {
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
}

# Replaced in tests by an httpx mock transport.
transport: httpx.AsyncBaseTransport | None = None

_documents: dict[str, tuple[float, dict[str, Any]]] = {}
_key_sets: dict[str, tuple[float, jwt.PyJWKSet]] = {}


class OidcError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def clear_caches() -> None:
    _documents.clear()
    _key_sets.clear()


def _unreachable(detail: str) -> OidcError:
    return OidcError("oidc.provider_unreachable", detail)


def _client(url: str) -> httpx.AsyncClient:
    """A client for ``url`` of the identity provider: guarded, no redirects, no proxy env."""
    allow = net.Allowlist.parse(get_settings().oidc_allowed_hosts)
    try:
        net.check_url(url, allow=allow)
    except net.BlockedDestination as exc:
        raise OidcError("oidc.provider_blocked", f"{exc} ({url})") from None
    return httpx.AsyncClient(
        transport=transport or net.guarded_transport(allow),
        timeout=10,
        follow_redirects=False,
        trust_env=False,
    )


async def _get_json(url: str, **kwargs: Any) -> dict[str, Any]:
    try:
        async with _client(url) as client:
            response = await client.get(url, **kwargs)
            response.raise_for_status()
            body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise _unreachable(f"The identity provider did not answer as expected ({url})") from exc
    if not isinstance(body, dict):
        raise _unreachable(f"The identity provider sent an unexpected answer ({url})")
    return body


async def discover(issuer: str) -> dict[str, Any]:
    """The discovery document of ``issuer``, checked and cached."""
    cached = _documents.get(issuer)
    if cached is not None and time.monotonic() - cached[0] < CACHE_TTL:
        return cached[1]
    document = await _get_json(f"{issuer.rstrip('/')}/.well-known/openid-configuration")
    if document.get("issuer") != issuer:
        raise _unreachable("The discovery document describes another issuer")
    for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(document.get(field), str):
            raise _unreachable(f"The discovery document has no {field}")
    _documents[issuer] = (time.monotonic(), document)
    return document


def new_pkce_verifier() -> str:
    return secrets.token_urlsafe(48)


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def authorization_url(
    document: dict[str, Any],
    *,
    client_id: str,
    redirect_uri: str,
    scopes: list[str],
    state: str,
    nonce: str,
    verifier: str,
) -> str:
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(scopes),
            "state": state,
            "nonce": nonce,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
    )
    endpoint = document["authorization_endpoint"]
    return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"


async def exchange_code(
    document: dict[str, Any],
    *,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    verifier: str,
) -> dict[str, Any]:
    """The token response. It must carry an id token."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    methods = document.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    auth = None
    if "client_secret_basic" in methods:
        auth = httpx.BasicAuth(client_id, client_secret)
    else:
        form |= {"client_id": client_id, "client_secret": client_secret}
    try:
        async with _client(document["token_endpoint"]) as client:
            response = await client.post(document["token_endpoint"], data=form, auth=auth)
            body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise _unreachable("The token endpoint of the identity provider did not answer") from exc
    if response.status_code != 200 or not isinstance(body, dict):
        raise OidcError(
            "oidc.token_exchange_failed", "The identity provider refused to complete the sign-in"
        )
    if not isinstance(body.get("id_token"), str):
        raise OidcError("oidc.token_exchange_failed", "The identity provider sent no id token")
    return body


async def _key_set(jwks_uri: str, *, refresh: bool = False) -> jwt.PyJWKSet:
    cached = _key_sets.get(jwks_uri)
    if not refresh and cached is not None and time.monotonic() - cached[0] < CACHE_TTL:
        return cached[1]
    try:
        key_set = jwt.PyJWKSet.from_dict(await _get_json(jwks_uri))
    except jwt.PyJWTError as exc:
        raise _unreachable("The signing keys of the identity provider cannot be read") from exc
    _key_sets[jwks_uri] = (time.monotonic(), key_set)
    return key_set


async def _signing_key(jwks_uri: str, kid: str | None) -> jwt.PyJWK | None:
    for refresh in (False, True):
        keys = (await _key_set(jwks_uri, refresh=refresh)).keys
        if kid is None and len(keys) == 1:
            return keys[0]
        for key in keys:
            if key.key_id == kid:
                return key
    return None


def _invalid(detail: str) -> OidcError:
    return OidcError("oidc.invalid_id_token", detail)


async def validate_id_token(
    document: dict[str, Any], *, issuer: str, client_id: str, id_token: str, nonce: str
) -> dict[str, Any]:
    """The claims of ``id_token`` once its signature and claims are checked."""
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise _invalid("The id token is malformed") from exc
    supported = document.get("id_token_signing_alg_values_supported") or ["RS256"]
    algorithm = header.get("alg")
    if algorithm not in _ASYMMETRIC_ALGORITHMS or algorithm not in supported:
        raise _invalid("The id token is signed with an algorithm that is not accepted")
    key = await _signing_key(document["jwks_uri"], header.get("kid"))
    if key is None:
        raise _invalid("The id token is signed with an unknown key")
    try:
        claims = jwt.decode(
            id_token,
            key=key,
            algorithms=[algorithm],
            audience=client_id,
            issuer=issuer,
            leeway=LEEWAY,
            options={"require": ["iss", "sub", "aud", "exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise _invalid(f"The id token is not valid ({exc})") from exc
    audiences = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    if len(audiences) > 1 and claims.get("azp") != client_id:
        raise _invalid("The id token was issued to another client")
    if not isinstance(claims.get("nonce"), str) or not secrets.compare_digest(
        claims["nonce"].encode(), nonce.encode()
    ):
        raise _invalid("The id token does not belong to this sign-in")
    return claims


async def userinfo(document: dict[str, Any], access_token: str, subject: str) -> dict[str, Any]:
    """Claims of the userinfo endpoint, if the provider has one and they are about ``subject``."""
    endpoint = document.get("userinfo_endpoint")
    if not isinstance(endpoint, str):
        return {}
    claims = await _get_json(endpoint, headers={"Authorization": f"Bearer {access_token}"})
    return claims if claims.get("sub") == subject else {}
