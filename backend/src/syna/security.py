"""Password hashing and opaque token helpers."""

import hashlib
import json
import secrets
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

PAT_PREFIX = "syna_pat_"
# Tokens issued to MCP clients through OAuth (``syna.oauth``).
OAUTH_ACCESS_PREFIX = "syna_oat_"
OAUTH_REFRESH_PREFIX = "syna_ort_"
# Tokens of the Syna app on a device (``syna.auth.app_access``).
APP_ACCESS_PREFIX = "syna_app_"
APP_REFRESH_PREFIX = "syna_apr_"

_hasher = PasswordHasher()
# Verified when the account does not exist, so a failed login costs the same either way.
_DUMMY_HASH = _hasher.hash("syna-dummy-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def new_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Tokens are random and high-entropy: a plain SHA-256 is enough to store them."""
    return hashlib.sha256(token.encode()).hexdigest()


def attempt_digest(*parts: Any) -> str:
    """What a client sent with an ``attempt_id``, to tell a retry from the same identifier
    used for something else."""
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()
