"""Secrets encryption: provider keys, connection secrets and anything else stored encrypted.

Values are encrypted with Fernet (AES-128-CBC with HMAC-SHA256) under a key
derived from ``SYNA_SECRET_KEY`` with HKDF. The secret key is therefore part of
every backup: without it the stored secrets cannot be read.

Public API
----------
* :func:`encrypt`: ``str -> str``, a token safe to store in a text column.
* :func:`decrypt`: the reverse; raises :class:`DecryptionError` when the token
  was not produced with the current secret key or was altered.
* :func:`keyed`: a secret made from another one, the same every time, which only this
  instance can make: for what must be told again and is stored only as a hash.
* :func:`verify_secret_key`: at API and worker startup. The first run stores an
  encrypted canary in ``instance_settings``; later runs decrypt it and raise
  :class:`SecretKeyMismatch` with a message for the operator when the configured
  key is not the one the database was set up with.
"""

import base64
import hashlib
import hmac
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.instance import settings as instance_settings

CANARY_KEY = "secret_key_canary"
_CANARY = "syna"


class DecryptionError(Exception):
    """The token cannot be decrypted with the current secret key."""


class SecretKeyMismatch(RuntimeError):
    """The configured secret key cannot decrypt the secrets stored in the database."""


@lru_cache(maxsize=4)
def _fernet(secret_key: str) -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"syna secrets v1").derive(
        secret_key.encode()
    )
    return Fernet(base64.urlsafe_b64encode(key))


def _current() -> Fernet:
    return _fernet(get_settings().secret_key.get_secret_value())


def encrypt(plaintext: str) -> str:
    return _current().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _current().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError("The value cannot be decrypted with the current secret key") from exc


@lru_cache(maxsize=8)
def _purpose_key(secret_key: str, purpose: str) -> bytes:
    info = f"syna {purpose} v1".encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(
        secret_key.encode()
    )


def keyed(purpose: str, value: str) -> str:
    key = _purpose_key(get_settings().secret_key.get_secret_value(), purpose)
    digest = hmac.new(key, value.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


async def verify_secret_key(session: AsyncSession) -> None:
    """Store the canary on a fresh database, otherwise check it. The caller commits."""
    stored = await instance_settings.get_value(session, CANARY_KEY)
    if stored is None:
        await instance_settings.set_value(session, CANARY_KEY, encrypt(_CANARY), overwrite=False)
        return
    try:
        if decrypt(stored) == _CANARY:
            return
    except DecryptionError:
        pass
    raise SecretKeyMismatch(
        "SYNA_SECRET_KEY cannot decrypt the secrets stored in this database. Start Syna with "
        "the secret key this database was set up with (it is part of every backup); changing "
        "the key would make stored provider keys and connection secrets unreadable."
    )
