"""Time-based one-time codes (RFC 6238) and recovery codes.

Codes have 6 digits, change every 30 seconds and use HMAC-SHA1, the parameters
every authenticator app understands. A code is accepted for the current time
step and the one before and after it, to absorb clock drift; the caller keeps
the last accepted step so that a code is never accepted twice.

Recovery codes are random (80 bits), shown once and stored as SHA-256 hashes,
like the other high-entropy tokens of the application.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

DIGITS = 6
PERIOD = 30
# Steps accepted on each side of the current one.
DRIFT = 1
RECOVERY_CODE_COUNT = 10

_RECOVERY_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_RECOVERY_LENGTH = 16


def new_secret() -> str:
    """A 160-bit secret, base32 without padding as authenticator apps expect it."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // PERIOD)


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def is_code(value: str) -> bool:
    """Whether ``value`` looks like a time-based code rather than a recovery code."""
    return len(value) == DIGITS and value.isascii() and value.isdigit()


def matching_step(
    secret: str, code: str, *, after: int | None = None, now: float | None = None
) -> int | None:
    """The time step ``code`` belongs to, if it is valid now and newer than ``after``."""
    if not is_code(code):
        return None
    current = current_step(now)
    found = None
    # Every candidate is compared, in constant time, whatever matches first.
    for step in range(current - DRIFT, current + DRIFT + 1):
        if hmac.compare_digest(code_at(secret, step), code) and (after is None or step > after):
            found = step
    return found


def provisioning_uri(secret: str, account: str, issuer: str = "Syna") -> str:
    """The ``otpauth://`` URI an authenticator app reads from a QR code."""
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": PERIOD,
        }
    )
    return f"otpauth://totp/{quote(issuer)}:{quote(account, safe='@')}?{query}"


def new_recovery_codes() -> list[str]:
    """Codes formatted for reading, such as ``k3fa-9xq2-mm7d-p4re``."""
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(_RECOVERY_LENGTH))
        codes.append("-".join(raw[i : i + 4] for i in range(0, _RECOVERY_LENGTH, 4)))
    return codes


def normalize_recovery_code(value: str) -> str:
    """What is hashed: lowercase, without the separators people may or may not type."""
    return "".join(value.split()).replace("-", "").lower()
