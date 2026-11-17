"""Credentials of a Google connection and the access tokens they are exchanged for.

Two sign-in methods are supported, chosen by the ``auth`` setting:

- ``service_account``: the JSON key of a service account. The connector signs a short JWT
  with the private key (RS256) and exchanges it for an access token. With ``impersonate``,
  the service account acts as a user of the domain (domain-wide delegation).
- ``oauth``: an OAuth client (``client_id`` and ``client_secret``) and a ``refresh_token``
  granted by a user, exchanged with the refresh-token grant.
"""

import base64
import hashlib
import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import BaseModel, Field, SecretStr, field_validator
from syna_connector_sdk import AuthenticationError, ConnectorError, InvalidConfigurationError

TOKEN_URL = "https://oauth2.googleapis.com/token"
JWT_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
#: Lifetime asked for a signed assertion; Google accepts one hour at most.
ASSERTION_LIFETIME = 3600
#: A cached token is renewed this many seconds before it expires.
RENEW_MARGIN = 60.0

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class GoogleAuthConfig(BaseModel):
    """Sign-in settings. The configuration model of a Google connector extends it."""

    auth: Literal["service_account", "oauth"] = Field(
        title="Sign-in method",
        description=(
            "'service_account' signs in with the JSON key of a Google Cloud service account, "
            "suited to a connection shared by a team. 'oauth' signs in as a Google user "
            "through an OAuth client and a refresh token, suited to a personal connection."
        ),
    )
    impersonate: str | None = Field(
        default=None,
        title="Act as user",
        description=(
            "Service account only: email of a user of your Google Workspace domain the "
            "service account acts as, through domain-wide delegation. Leave empty to read "
            "only what is shared with the service account itself."
        ),
        examples=["ada@acme.example"],
    )
    client_id: str | None = Field(
        default=None,
        title="OAuth client ID",
        description=(
            "OAuth only: the client ID of the OAuth client created in the Google Cloud "
            "console, ending in .apps.googleusercontent.com."
        ),
    )

    @field_validator("impersonate", "client_id")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None

    @field_validator("impersonate")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is not None and not _EMAIL.fullmatch(value):
            raise ValueError("must be an email address such as ada@acme.example")
        return value.lower() if value else None


class GoogleAuthSecrets(BaseModel):
    """Sign-in secrets. The secrets model of a Google connector extends it."""

    service_account_json: SecretStr | None = Field(
        default=None,
        title="Service account key",
        description=(
            "Service account only: the whole content of the JSON key file downloaded from "
            "Google Cloud (IAM & Admin, Service accounts, Keys)."
        ),
    )
    client_secret: SecretStr | None = Field(
        default=None,
        title="OAuth client secret",
        description="OAuth only: the client secret of the OAuth client.",
    )
    refresh_token: SecretStr | None = Field(
        default=None,
        title="Refresh token",
        description=(
            "OAuth only: the refresh token granted by the Google user when authorizing Syna."
        ),
    )


@dataclass(frozen=True)
class ServiceAccount:
    """The parts of a service account key the connector uses."""

    email: str
    client_id: str | None
    key_id: str | None
    private_key: rsa.RSAPrivateKey


def service_account(secrets: GoogleAuthSecrets) -> ServiceAccount:
    """Read the service account key of the connection, or explain what is wrong with it."""
    raw = secrets.service_account_json
    if raw is None or not raw.get_secret_value().strip():
        raise InvalidConfigurationError(
            "The service account key is missing.",
            fix=(
                "Paste the content of the JSON key file of the service account in the "
                "connection, or switch the sign-in method to OAuth."
            ),
        )
    invalid = InvalidConfigurationError(
        "The service account key is not valid.",
        fix=(
            "Paste the whole content of the JSON key file downloaded from Google Cloud, "
            "from the first { to the last }."
        ),
    )
    try:
        data = json.loads(raw.get_secret_value())
        email = data["client_email"]
        pem = data["private_key"].encode()
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, KeyError, TypeError, AttributeError, UnsupportedAlgorithm):
        raise invalid from None
    if data.get("type") != "service_account" or not isinstance(key, rsa.RSAPrivateKey):
        raise invalid
    return ServiceAccount(
        email=str(email),
        client_id=str(data["client_id"]) if data.get("client_id") else None,
        key_id=str(data["private_key_id"]) if data.get("private_key_id") else None,
        private_key=key,
    )


def signed_assertion(
    account: ServiceAccount, scopes: Sequence[str], subject: str | None, now: float
) -> str:
    """The JWT a service account exchanges for an access token, signed with RS256."""
    header: dict[str, Any] = {"alg": "RS256", "typ": "JWT"}
    if account.key_id:
        header["kid"] = account.key_id
    issued = int(now)
    claims: dict[str, Any] = {
        "iss": account.email,
        "scope": " ".join(scopes),
        "aud": TOKEN_URL,
        "iat": issued,
        "exp": issued + ASSERTION_LIFETIME,
    }
    if subject:
        claims["sub"] = subject
    signing_input = f"{_b64(header)}.{_b64(claims)}".encode()
    signature = account.private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input.decode()}.{_b64url(signature)}"


@dataclass
class _Token:
    value: str
    expires_at: float


class GoogleAuth:
    """Gets access tokens for a set of scopes and keeps each one in memory until it expires.

    One instance serves every connection of a connector: tokens are keyed by a digest of the
    credentials, the user acted as and the scopes, never by the credentials themselves.
    """

    def __init__(
        self,
        scopes: Sequence[str],
        *,
        requires_user: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.scopes = tuple(scopes)
        #: A service account must act as a user (Gmail reads the mailbox of a user).
        self.requires_user = requires_user
        self._clock = clock
        self._tokens: dict[str, _Token] = {}

    async def token(self, ctx: Any) -> str:
        """A valid access token for the credentials of ``ctx``."""
        key = self._key(ctx.config, ctx.secrets)
        now = self._clock()
        cached = self._tokens.get(key)
        if cached is not None and cached.expires_at - RENEW_MARGIN > now:
            return cached.value
        value, lifetime = await self._fetch(ctx, now)
        self._tokens[key] = _Token(value, now + lifetime)
        return value

    def forget(self, ctx: Any) -> None:
        """Drop the cached token, for instance after Google refused it."""
        self._tokens.pop(self._key(ctx.config, ctx.secrets), None)

    async def _fetch(self, ctx: Any, now: float) -> tuple[str, float]:
        config: GoogleAuthConfig = ctx.config
        account = None
        if config.auth == "service_account":
            account = service_account(ctx.secrets)
            if self.requires_user and not config.impersonate:
                raise InvalidConfigurationError(
                    "A service account has no mailbox of its own: it must act as a user.",
                    fix=(
                        "Fill 'Act as user' with the address of the mailbox to read and set "
                        "up domain-wide delegation for the service account, or sign in with "
                        "OAuth instead."
                    ),
                )
            form = {
                "grant_type": JWT_GRANT,
                "assertion": signed_assertion(account, self.scopes, config.impersonate, now),
            }
        else:
            form = {
                "grant_type": "refresh_token",
                "client_id": config.client_id or "",
                "client_secret": _secret(ctx.secrets.client_secret),
                "refresh_token": _secret(ctx.secrets.refresh_token),
            }
            missing = [
                name
                for name, label in (
                    ("client_id", "OAuth client ID"),
                    ("client_secret", "OAuth client secret"),
                    ("refresh_token", "refresh token"),
                )
                if not form[name]
            ]
            if missing:
                raise InvalidConfigurationError(
                    f"The OAuth sign-in is incomplete: {', '.join(missing)} missing.",
                    fix=(
                        "Fill the OAuth client ID, the client secret and the refresh token "
                        "in the connection, or switch the sign-in method to service account."
                    ),
                )
        # The token endpoint is safe to call again: a failed exchange grants nothing.
        response = await ctx.request("POST", TOKEN_URL, data=form, allow=(400, 401, 403), retries=2)
        if response.status_code >= 400:
            raise _token_error(response, config, account, self.scopes)
        try:
            body = response.json()
            return str(body["access_token"]), float(body.get("expires_in") or 3600)
        except (ValueError, KeyError, TypeError) as exc:
            raise ConnectorError(
                "Google answered the sign-in with an unexpected response."
            ) from exc

    def _key(self, config: GoogleAuthConfig, secrets: GoogleAuthSecrets) -> str:
        material = [
            config.auth,
            config.impersonate,
            config.client_id,
            _secret(secrets.service_account_json),
            _secret(secrets.client_secret),
            _secret(secrets.refresh_token),
            *self.scopes,
        ]
        return hashlib.sha256(json.dumps(material).encode()).hexdigest()


def delegation_fix(account: ServiceAccount | None, scopes: Sequence[str]) -> str:
    """Where a Workspace admin authorizes a service account to act as users."""
    client = (
        f"the client ID {account.client_id}"
        if account and account.client_id
        else ("the client ID of the service account")
    )
    return (
        "In the Google Admin console, open Security, Access and data control, API controls, "
        f"Manage domain wide delegation, and add {client} with these scopes: "
        f"{', '.join(scopes)}."
    )


def _token_error(
    response: httpx.Response,
    config: GoogleAuthConfig,
    account: ServiceAccount | None,
    scopes: Sequence[str],
) -> ConnectorError:
    try:
        body = response.json()
        code = str(body.get("error") or "")
        description = str(body.get("error_description") or "")
    except (ValueError, AttributeError):
        code, description = "", ""
    with_key = config.auth == "service_account"

    if code == "invalid_grant":
        if with_key and config.impersonate and "email or user id" in description.lower():
            return AuthenticationError(
                f"Google does not know the user {config.impersonate} the service account "
                "should act as.",
                fix="Set 'Act as user' to the email of an existing user of your domain.",
            )
        if with_key:
            return AuthenticationError(
                "Google refused the service account key: it was deleted or disabled, or the "
                "clock of the Syna server is wrong.",
                fix=(
                    "In the Google Cloud console, open IAM & Admin, Service accounts, choose "
                    "the account, then Keys, Add key, Create new key (JSON), and paste the "
                    "new file in the connection. Check that the server clock is right."
                ),
            )
        return AuthenticationError(
            "The Google authorization of this connection was revoked or has expired.",
            fix=(
                "Authorize Syna again with the same Google account and save the new refresh "
                "token in the connection. While the OAuth consent screen of the Google Cloud "
                "project is in Testing, authorizations expire after 7 days: publish it, or "
                "make it Internal for a Google Workspace domain."
            ),
        )
    if code == "unauthorized_client":
        if with_key:
            return AuthenticationError(
                "The service account is not allowed to act as users of your domain with the "
                "access Syna needs.",
                fix=delegation_fix(account, scopes),
            )
        return AuthenticationError(
            "The refresh token was not issued for this OAuth client.",
            fix="Authorize Syna again with the OAuth client ID saved in the connection.",
        )
    if code in ("invalid_client", "deleted_client", "disabled_client"):
        if with_key:
            return AuthenticationError(
                "Google does not recognize the service account of this key: it was deleted "
                "or disabled.",
                fix=(
                    "Enable the service account again in the Google Cloud console, or create "
                    "a new one with a JSON key and paste the key in the connection."
                ),
            )
        return AuthenticationError(
            "Google does not recognize the OAuth client ID and secret.",
            fix=(
                "In the Google Cloud console, open APIs & Services, Credentials, and copy the "
                "client ID and the client secret of the OAuth client again."
            ),
        )
    if code == "invalid_scope":
        return AuthenticationError(
            f"Google refused the access Syna asks for ({', '.join(scopes)}).",
            fix=(
                delegation_fix(account, scopes)
                if with_key
                else "Authorize Syna again and accept every permission it asks for."
            ),
        )
    if code == "admin_policy_enforced":
        return AuthenticationError(
            "Your Google Workspace administrator does not allow this app to access the account.",
            fix=(
                "Ask the administrator to trust the OAuth client in the Google Admin console, "
                "under Security, Access and data control, API controls, App access control."
            ),
        )
    shown = f" ({code})" if re.fullmatch(r"[a-z_]{1,40}", code) else ""
    return AuthenticationError(
        f"Google refused to sign in with these credentials{shown}.",
        fix="Check the sign-in method and the credentials saved in the connection.",
    )


def _secret(value: SecretStr | None) -> str:
    return value.get_secret_value().strip() if value is not None else ""


def _b64(data: dict[str, Any]) -> str:
    return _b64url(json.dumps(data, separators=(",", ":")).encode())


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
