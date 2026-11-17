"""Test helpers for Google connectors: throwaway credentials and a mocked token endpoint.

Nothing here talks to Google. The service account key is generated on the fly and is
worthless outside the tests.
"""

import base64
import json
from functools import cache
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from syna_connector_sdk.testing import MockSource

from .auth import TOKEN_URL

__all__ = [
    "ACCESS_TOKEN",
    "OAUTH_CONFIG",
    "OAUTH_SECRETS",
    "SERVICE_ACCOUNT_EMAIL",
    "TOKEN_URL",
    "add_token",
    "jwt_parts",
    "private_key",
    "service_account_key",
]

ACCESS_TOKEN = "ya29.test-access-token"
SERVICE_ACCOUNT_EMAIL = "syna-reader@acme-project.iam.gserviceaccount.com"
OAUTH_CONFIG = {"auth": "oauth", "client_id": "1234-test.apps.googleusercontent.com"}
OAUTH_SECRETS = {"client_secret": "GOCSPX-test-client-secret", "refresh_token": "1//test-refresh"}


@cache
def private_key() -> rsa.RSAPrivateKey:
    """An RSA key generated once per test session."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def service_account_key(email: str = SERVICE_ACCOUNT_EMAIL) -> str:
    """The content of a service account JSON key file, around a throwaway key."""
    pem = private_key().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "acme-project",
            "private_key_id": "0123456789abcdef",
            "private_key": pem.decode(),
            "client_email": email,
            "client_id": "109876543210987654321",
            "token_uri": TOKEN_URL,
        }
    )


def add_token(source: MockSource, *, token: str = ACCESS_TOKEN, expires_in: int = 3600) -> None:
    """Answer token requests with ``token``, whatever the grant."""
    source.add(
        "POST",
        TOKEN_URL,
        json={"access_token": token, "expires_in": expires_in, "token_type": "Bearer"},
    )


def jwt_parts(assertion: str) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
    """Header, claims, signed input and signature of a JWT, without verifying it."""
    header, claims, signature = assertion.split(".")
    return (
        json.loads(_unb64(header)),
        json.loads(_unb64(claims)),
        f"{header}.{claims}".encode(),
        _unb64(signature),
    )


def _unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
