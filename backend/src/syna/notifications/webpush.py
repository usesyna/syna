"""The Web Push protocol on the ``cryptography`` package: VAPID and message encryption.

* :func:`encrypt`: the ``aes128gcm`` content coding of RFC 8188 with the keys of
  RFC 8291 (message encryption for Web Push), one record.
* :func:`vapid_authorization`: the ``Authorization`` header of RFC 8292: a JWT
  signed with ES256 by the application server key, and that key.
* :func:`generate_keys`: a new application server key pair, base64url encoded.

Keys travel base64url encoded without padding: a public key is the
uncompressed P-256 point (65 bytes), a private key its 32-byte scalar.
"""

import base64
import json
import os
import struct
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hmac import HMAC

RECORD_SIZE = 4096
# A JWT of RFC 8292 must not live longer than 24 hours.
VAPID_LIFETIME = 12 * 3600


def b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    mac = HMAC(key, hashes.SHA256())
    mac.update(data)
    return mac.finalize()


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    """HKDF-SHA256 (RFC 5869) with one block of output, which is all Web Push needs."""
    prk = _hmac(salt, ikm)
    return _hmac(prk, info + b"\x01")[:length]


def _public_bytes(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def private_key(value: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(b64decode(value), "big"), ec.SECP256R1())


def public_key(value: str) -> ec.EllipticCurvePublicKey:
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64decode(value))


def encrypt(
    payload: bytes,
    user_agent_public: str,
    auth_secret: str,
    *,
    server_private: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
) -> bytes:
    """The body of a push message for a subscription (``keys.p256dh``, ``keys.auth``).

    A new key pair and salt are made for every message; tests pass their own to
    check a known result.
    """
    server_private = server_private or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    ua_public = b64decode(user_agent_public)
    as_public = _public_bytes(server_private.public_key())
    shared = server_private.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    )
    ikm = _hkdf(b64decode(auth_secret), shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    key = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    if len(payload) + 17 > RECORD_SIZE:
        raise ValueError("The payload does not fit in one record")
    # The last (and only) record ends with the delimiter 0x02.
    ciphertext = AESGCM(key).encrypt(nonce, payload + b"\x02", None)
    header = salt + struct.pack("!IB", RECORD_SIZE, len(as_public)) + as_public
    return header + ciphertext


def vapid_authorization(
    endpoint: str, private: str, public: str, subject: str, *, now: float | None = None
) -> str:
    """``vapid t=<JWT>, k=<public key>`` for a push service endpoint."""
    parts = urlsplit(endpoint)
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "exp": int((now or time.time()) + VAPID_LIFETIME),
        "sub": subject,
    }
    header = {"typ": "JWT", "alg": "ES256"}
    signing_input = (
        b64encode(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + b64encode(json.dumps(claims, separators=(",", ":")).encode())
    )
    signature = private_key(private).sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(signature)
    token = signing_input + "." + b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={token}, k={public}"


def generate_keys() -> tuple[str, str]:
    """``(public, private)``, base64url encoded."""
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    return b64encode(_public_bytes(key.public_key())), b64encode(private)
