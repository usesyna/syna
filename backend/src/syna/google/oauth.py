"""OAuth with Google, the protocol side: the authorization URL, the code exchange, access
tokens and revocation. Nothing here touches the database.

Every failure raises :class:`GoogleError` with a stable code. Requests go through httpx,
without redirects or proxy settings and only to public addresses (``syna.net``); tests
replace :data:`transport`. Tokens are never logged or put in an error.
"""

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from syna import net
from syna.auth.oidc import LEEWAY, pkce_challenge
from syna.config import get_settings

AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
# What names the account in Syna: its id and its address. Features add their own scopes.
IDENTITY_SCOPES = ("openid", "email")
# Short names Google answers with their full address in the scopes it granted.
_SCOPE_ALIASES = {
    "email": "https://www.googleapis.com/auth/userinfo.email",
    "profile": "https://www.googleapis.com/auth/userinfo.profile",
}
TIMEOUT = 10
# A client id begins with the number of the Google Cloud project it belongs to.
_PROJECT_NUMBER = re.compile(r"^(\d+)-")

# Replaced in tests by an httpx mock transport.
transport: httpx.AsyncBaseTransport | None = None


class GoogleError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class RejectedGrant(GoogleError):
    """Google issued a refresh token for a consent that cannot be accepted: the caller gives
    it back. ``subject``: the Google account the id token names, when it names one."""

    def __init__(self, failure: GoogleError, refresh_token: str, subject: str | None) -> None:
        super().__init__(failure.code, failure.detail)
        self.refresh_token = refresh_token
        self.subject = subject


@dataclass(frozen=True)
class Grant:
    """What a completed consent gives: the refresh token and whose it is."""

    refresh_token: str
    scopes: list[str]
    subject: str
    email: str


def client() -> httpx.AsyncClient:
    """A client for Google's public endpoints: guarded, no redirects, no proxy env."""
    return httpx.AsyncClient(
        transport=transport or net.guarded_transport(net.Allowlist()),
        timeout=TIMEOUT,
        follow_redirects=False,
        trust_env=False,
    )


def scope_set(scopes: list[str] | tuple[str, ...]) -> frozenset[str]:
    """Scopes compared by what they allow, whichever name Google used for them."""
    return frozenset(_SCOPE_ALIASES.get(scope, scope) for scope in scopes)


def _unreachable() -> GoogleError:
    return GoogleError("google.unreachable", "Google did not answer as expected: try again later")


def client_credentials() -> tuple[str, str]:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise GoogleError("google.not_configured", "Google sign-in is not set up on this server")
    return settings.google_client_id, settings.google_client_secret.get_secret_value()


def client_id() -> str:
    """The instance's OAuth client: a grant is refreshed only with the client that issued it."""
    return client_credentials()[0]


def project_of(client: str) -> str:
    """The Google Cloud project of an OAuth client, which every grant it obtains belongs to:
    revoking one ends every grant of the same Google account for the project, whichever
    client of the project issued it. A client id whose project cannot be read is taken as a
    project of its own."""
    number = _PROJECT_NUMBER.match(client)
    return number.group(1) if number else client


def project() -> str:
    """The Google Cloud project of the instance's OAuth client."""
    return project_of(client_id())


def authorization_url(*, redirect_uri: str, scopes: list[str], state: str, verifier: str) -> str:
    client_id, _ = client_credentials()
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(scopes),
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            # A refresh token, sent only when the person consents: ask for consent each time.
            "access_type": "offline",
            "prompt": "consent",
            # Never folded together with scopes granted before: the grant holds only these.
            "include_granted_scopes": "false",
        }
    )
    return f"{AUTHORIZATION_URL}?{query}"


async def _post_token(form: dict[str, str]) -> tuple[int, dict[str, Any]]:
    client_id, client_secret = client_credentials()
    try:
        async with client() as http:
            response = await http.post(
                TOKEN_URL, data={**form, "client_id": client_id, "client_secret": client_secret}
            )
            body = response.json()
    except (httpx.HTTPError, ValueError, net.BlockedDestination):
        raise _unreachable() from None
    if not isinstance(body, dict):
        raise _unreachable()
    return response.status_code, body


def _claims(id_token: object, client_id: str) -> dict[str, Any]:
    """The claims of an id token that came straight from Google's token endpoint over TLS,
    which OpenID Connect accepts in place of checking its signature. Its issuer, audience
    and times are checked as for any id token."""
    try:
        return jwt.decode(
            str(id_token),
            options={
                "verify_signature": False,
                "verify_exp": True,
                "verify_iat": True,
                "verify_aud": True,
                "verify_iss": True,
                "require": ["iss", "sub", "aud", "exp", "iat"],
            },
            audience=client_id,
            issuer=ISSUERS,
            leeway=LEEWAY,
        )
    except jwt.PyJWTError:
        raise _unreachable() from None


def _subject_of(id_token: object) -> str | None:
    """The Google account an id token from the token endpoint names, whatever else it says:
    only to tell whose grant is given back, never to accept one."""
    try:
        claims = jwt.decode(
            str(id_token),
            options={
                "verify_signature": False,
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
                "verify_aud": False,
                "verify_iss": False,
            },
        )
    except jwt.PyJWTError:
        return None
    subject = claims.get("sub")
    return subject if isinstance(subject, str) and subject else None


async def exchange_code(*, code: str, redirect_uri: str, verifier: str) -> Grant:
    """The grant of a completed consent. When Google issued a refresh token but the account
    it names cannot be accepted, raises :class:`RejectedGrant` with the token to give back."""
    status, body = await _post_token(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        }
    )
    if status != 200:
        raise GoogleError("google.refused", "Google refused to complete the connection: try again")
    if not isinstance(body.get("refresh_token"), str) or not body["refresh_token"]:
        raise GoogleError("google.refused", "Google gave no lasting access: try again")
    refresh_token = body["refresh_token"]
    try:
        claims = _claims(body.get("id_token"), client_credentials()[0])
        subject, email = claims.get("sub"), claims.get("email")
        if not isinstance(subject, str) or not isinstance(email, str) or "@" not in email:
            raise GoogleError("google.email_missing", "Google did not share the account's address")
    except GoogleError as failure:
        raise RejectedGrant(failure, refresh_token, _subject_of(body.get("id_token"))) from None
    return Grant(
        refresh_token=refresh_token,
        scopes=str(body.get("scope") or "").split(),
        subject=subject,
        email=email.lower(),
    )


async def access_token(refresh_token: str) -> str:
    """A fresh access token for a stored grant."""
    status, body = await _post_token(
        {"grant_type": "refresh_token", "refresh_token": refresh_token}
    )
    if status == 400 and body.get("error") == "invalid_grant":
        raise GoogleError(
            "google.revoked", "Google no longer accepts this connection: connect your account again"
        )
    if status != 200 or not isinstance(body.get("access_token"), str):
        raise GoogleError("google.refused", "Google refused to give access: try again later")
    return body["access_token"]


async def subject_of_grant(refresh_token: str) -> str | None:
    """The Google account a grant belongs to, named by the id token Google may send with a
    fresh access token, or else by the account's ``userinfo``; None when Google no longer
    accepts the grant. Only for the client that issued it. Raises :class:`GoogleError` when
    that cannot be told now."""
    status, body = await _post_token(
        {"grant_type": "refresh_token", "refresh_token": refresh_token}
    )
    if status == 400 and body.get("error") == "invalid_grant":
        return None
    if status != 200 or not isinstance(body.get("access_token"), str):
        raise _unreachable()
    subject = _subject_of(body.get("id_token"))
    return subject if subject is not None else await _userinfo_subject(body["access_token"])


async def _userinfo_subject(access_token: str) -> str:
    try:
        async with client() as http:
            response = await http.get(
                USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}
            )
            body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError, net.BlockedDestination):
        raise _unreachable() from None
    subject = body.get("sub") if isinstance(body, dict) else None
    if not isinstance(subject, str) or not subject:
        raise _unreachable()
    return subject


async def revoke(token: str) -> bool:
    """Revoke a grant at Google: whether Google confirmed it ended, or answered that the
    token is not valid any more (``invalid_token``). Anything else, a timeout or another
    refusal, leaves it to be tried again."""
    try:
        async with client() as http:
            response = await http.post(REVOKE_URL, data={"token": token})
            body = response.json() if response.status_code == 400 else None
    except (httpx.HTTPError, ValueError, net.BlockedDestination):
        return False
    if response.status_code == 200:
        return True
    return isinstance(body, dict) and body.get("error") == "invalid_token"
