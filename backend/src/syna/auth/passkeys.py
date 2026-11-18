"""Passkeys (WebAuthn): an additional way to sign in to a local account.

What a passkey is here
----------------------
A credential kept by an authenticator (a phone, a laptop, a security key) for
this instance. It signs a person in without their password, and only after the
device verified them (fingerprint, face or PIN): the session it opens records a
second step. It replaces nothing: the password, two-step verification, the
recovery codes and single sign-on work as before, and "two-step verification
is on" still means the authenticator app (``syna.auth.two_step``), for the
person's flag, for a workspace that requires it and for access tokens.

Who the passkeys belong to
--------------------------
The relying party is the host of ``SYNA_PUBLIC_BASE_URL`` (:func:`relying_party_id`)
and an answer is accepted only from the web origins the instance already
trusts with the session cookie (:func:`expected_origins`). Nothing a request
says about its own origin or host is used. Changing the host name of the
instance makes its passkeys unusable.

Challenges
----------
Every ceremony starts with a random challenge stored here for five minutes
(:func:`create_challenge`). The browser that asked holds an opaque token in a
cookie, of which only the hash is stored. :func:`use_challenge` deletes the
challenge the first time it is presented, whatever comes of the verification.

Verification is the ``webauthn`` package's; this module never reads CBOR, COSE
or signatures itself. Functions add and flush; the caller commits.
"""

import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.authentication.verify_authentication_response import VerifiedAuthentication
from webauthn.helpers import bytes_to_base64url, options_to_json_dict, parse_authenticator_data
from webauthn.helpers.structs import (
    AuthenticationCredential,
    AuthenticatorAssertionResponse,
    AuthenticatorAttestationResponse,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    CredentialDeviceType,
    PublicKeyCredentialDescriptor,
    RegistrationCredential,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from syna import events
from syna.auth.models import (
    Passkey,
    PasskeyChallenge,
    PasskeyPurpose,
    SessionMethod,
    User,
    UserSession,
)
from syna.config import get_settings
from syna.security import hash_token, new_token

# What authenticators show next to the account. The instance has no name of its own:
# this is the issuer the authenticator app shows for two-step verification too.
RELYING_PARTY_NAME = "Syna"

CHALLENGE_LIFETIME = timedelta(minutes=5)
CHALLENGE_COOKIE = "syna_passkey"
# The registration and the sign-in routes, and nothing else, receive the cookie.
CHALLENGE_COOKIE_PATH = "/api/v1/auth"

# The longest credential id the specification allows, in bytes.
_CREDENTIAL_ID_MAX = 1023
_NO_AAGUID = "00000000-0000-0000-0000-000000000000"
_TRANSPORTS = {transport.value: transport for transport in AuthenticatorTransport}


class Refused(Exception):
    """An answer of an authenticator that is not accepted.

    ``reason`` and ``details`` are for the audit log, never for the caller.
    """

    def __init__(self, reason: str, **details: object) -> None:
        super().__init__(reason)
        self.reason = reason
        self.details = details


# --- Who the passkeys belong to ---------------------------------------------


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def relying_party_id() -> str:
    """The host of the instance's public address: the site its passkeys belong to."""
    host = urlsplit(get_settings().public_base_url).hostname
    if not host:
        raise RuntimeError("SYNA_PUBLIC_BASE_URL has no host")
    return host


def expected_origins() -> list[str]:
    """The web origins an answer may come from: the application and the configured CORS
    origins, as for writes that carry the session cookie (``syna.cross_site``), without
    the host a request claims for itself."""
    settings = get_settings()
    return sorted({_origin_of(settings.public_base_url), *map(_origin_of, settings.cors_origins)})


# --- Challenges -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Challenge:
    value: bytes
    purpose: PasskeyPurpose
    # Registration only: who confirmed, and from which session.
    user_id: uuid.UUID | None
    session_id: uuid.UUID | None


async def create_challenge(
    session: AsyncSession,
    purpose: PasskeyPurpose,
    value: bytes,
    *,
    user_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
) -> str:
    """Store a challenge and return the token for the cookie of the browser that asked."""
    # Nobody comes back for the expired ones: they go when the next one is made.
    await session.execute(delete(PasskeyChallenge).where(PasskeyChallenge.expires_at < func.now()))
    token = new_token()
    session.add(
        PasskeyChallenge(
            token_hash=hash_token(token),
            purpose=purpose,
            challenge=value,
            user_id=user_id,
            session_id=session_id,
            expires_at=datetime.now(UTC) + CHALLENGE_LIFETIME,
        )
    )
    await session.flush()
    return token


async def use_challenge(
    session: AsyncSession, token: str | None, purpose: PasskeyPurpose
) -> Challenge | None:
    """Delete the challenge of this browser and return it if it was still good.

    None without a cookie, when the challenge was used before (of two requests,
    only the one that deletes it gets it), when it has expired or when it was
    made for the other ceremony. The caller commits before anything else, so the
    challenge is gone whatever comes of the verification.
    """
    if not token:
        return None
    row = (
        await session.execute(
            delete(PasskeyChallenge)
            .where(PasskeyChallenge.token_hash == hash_token(token))
            .returning(
                PasskeyChallenge.challenge,
                PasskeyChallenge.purpose,
                PasskeyChallenge.user_id,
                PasskeyChallenge.session_id,
                (PasskeyChallenge.expires_at > func.clock_timestamp()).label("valid"),
            )
        )
    ).one_or_none()
    if row is None or not row.valid or row.purpose != purpose:
        return None
    return Challenge(
        value=row.challenge, purpose=row.purpose, user_id=row.user_id, session_id=row.session_id
    )


async def forget_registrations(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Drop the registrations of passkeys this account began and did not finish.

    Each was confirmed with the password, and the second step, the account had then.
    Once either is replaced or turned off, that confirmation stands for nothing: the
    person starts again, and an answer that comes later is one to a challenge that
    is gone. Sessions that end take their registrations with them; this is for the
    ones that stay open. The caller holds the account.
    """
    await session.execute(
        delete(PasskeyChallenge).where(
            PasskeyChallenge.user_id == user_id,
            PasskeyChallenge.purpose == PasskeyPurpose.REGISTRATION,
        )
    )


# --- The passkeys of a person -----------------------------------------------


async def list_passkeys(session: AsyncSession, user_id: uuid.UUID) -> list[Passkey]:
    rows = await session.scalars(
        select(Passkey).where(Passkey.user_id == user_id).order_by(Passkey.created_at, Passkey.id)
    )
    return list(rows)


async def count_passkeys(session: AsyncSession, user_id: uuid.UUID) -> int:
    return await session.scalar(select(func.count()).where(Passkey.user_id == user_id))


async def get_passkey(
    session: AsyncSession, user_id: uuid.UUID, passkey_id: uuid.UUID
) -> Passkey | None:
    """A passkey of this person, locked; None when it is not theirs or does not exist."""
    return await session.scalar(
        select(Passkey)
        .where(Passkey.id == passkey_id, Passkey.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def owner_of(session: AsyncSession, credential_id: bytes) -> uuid.UUID | None:
    """The account a credential id was registered for, if any."""
    return await session.scalar(
        select(Passkey.user_id).where(Passkey.credential_id == credential_id)
    )


async def lock_passkey(
    session: AsyncSession, user_id: uuid.UUID, credential_id: bytes
) -> Passkey | None:
    """The passkey with this credential id, locked and read again: two answers of the same
    authenticator take turns, and a passkey removed meanwhile is gone.

    The account is locked first by the caller, as everywhere else."""
    return await session.scalar(
        select(Passkey)
        .where(Passkey.credential_id == credential_id, Passkey.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def lock_registrant(
    session: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID
) -> User | None:
    """The account that adds a passkey, locked with the session that confirmed it; None
    when the account is no longer active or that session has ended or run out.

    A passkey outlives the session that added it and a new password, so it is added only
    while both still stand, as read under locks kept until the caller commits. The account
    comes first and the session second: the order of everything that ends sessions with the
    account locked (a new password, a deactivation, an operator's reset). Signing out locks
    sessions only. Whatever ended the session first is seen here; what comes later waits
    and finds the passkey added.

    The session is locked as a row that refers to it would lock it: against being deleted,
    not against the changes other requests of the same browser make to it.
    """
    user = await session.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None or not user.is_active:
        return None
    still_open = await session.scalar(
        select(UserSession.id)
        .where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.expires_at > func.clock_timestamp(),
        )
        .with_for_update(read=True, key_share=True)
    )
    return user if still_open is not None else None


async def remove_all(session: AsyncSession, user: User, **metadata: object) -> tuple[int, int]:
    """The operator's path for a lost or stolen device: remove every passkey of a person
    and end the sessions that were opened with one.

    Returns how many passkeys and sessions went. ``user`` must be locked.
    """
    removed = (await session.execute(delete(Passkey).where(Passkey.user_id == user.id))).rowcount
    await session.execute(delete(PasskeyChallenge).where(PasskeyChallenge.user_id == user.id))
    ended = (
        await session.execute(
            delete(UserSession).where(
                UserSession.user_id == user.id, UserSession.method == SessionMethod.PASSKEY
            )
        )
    ).rowcount
    if removed or ended:
        await events.emit(
            session,
            "user.remove_passkeys",
            target_type="user",
            target_id=user.id,
            metadata={"email": user.email, "removed": removed, "ended_sessions": ended, **metadata},
        )
    return removed, ended


# --- Registration -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Attestation:
    """What ``navigator.credentials.create()`` answered."""

    credential_id: bytes
    client_data: bytes
    attestation_object: bytes
    transports: list[str]


def _descriptor(passkey: Passkey) -> PublicKeyCredentialDescriptor:
    transports = [_TRANSPORTS[name] for name in passkey.transports if name in _TRANSPORTS]
    return PublicKeyCredentialDescriptor(id=passkey.credential_id, transports=transports or None)


async def registration_options(
    session: AsyncSession, user: User, session_id: uuid.UUID
) -> tuple[dict[str, Any], str]:
    """The options for ``navigator.credentials.create()`` and the token of their challenge.

    A discoverable credential, the person verified by the device, no attestation,
    and the passkeys the person already has excluded. ``user`` must be locked.
    """
    if user.passkey_handle is None:
        user.passkey_handle = secrets.token_bytes(64)
        await session.flush()
    options = generate_registration_options(
        rp_id=relying_party_id(),
        rp_name=RELYING_PARTY_NAME,
        user_id=user.passkey_handle,
        user_name=user.email,
        user_display_name=user.name,
        timeout=int(CHALLENGE_LIFETIME.total_seconds() * 1000),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[
            _descriptor(passkey) for passkey in await list_passkeys(session, user.id)
        ],
    )
    token = await create_challenge(
        session,
        PasskeyPurpose.REGISTRATION,
        options.challenge,
        user_id=user.id,
        session_id=session_id,
    )
    return options_to_json_dict(options), token


async def register(
    session: AsyncSession, user: User, challenge: bytes, answer: Attestation, name: str
) -> Passkey:
    """Verify the answer of a new authenticator and store its passkey.

    Raises :class:`Refused` unless the answer is for ``challenge``, from an
    expected origin and for this relying party, with the person verified.
    """
    try:
        verified = verify_registration_response(
            credential=RegistrationCredential(
                id=bytes_to_base64url(answer.credential_id),
                raw_id=answer.credential_id,
                response=AuthenticatorAttestationResponse(
                    client_data_json=answer.client_data,
                    attestation_object=answer.attestation_object,
                ),
            ),
            expected_challenge=challenge,
            expected_rp_id=relying_party_id(),
            expected_origin=expected_origins(),
            require_user_verification=True,
        )
    except Exception as failure:
        # Whatever the library raises on an answer it does not accept or cannot read.
        raise Refused("verification_failed", detail=str(failure)[:300]) from failure
    if not verified.user_verified:
        raise Refused("user_not_verified")
    if (
        verified.credential_id != answer.credential_id
        or len(verified.credential_id) > _CREDENTIAL_ID_MAX
    ):
        raise Refused("credential_id_mismatch")
    passkey = Passkey(
        user_id=user.id,
        credential_id=verified.credential_id,
        public_key=verified.credential_public_key,
        sign_count=verified.sign_count,
        transports=[name for name in dict.fromkeys(answer.transports) if name in _TRANSPORTS],
        name=name,
        aaguid=verified.aaguid if verified.aaguid != _NO_AAGUID else None,
        backup_eligible=verified.credential_device_type is CredentialDeviceType.MULTI_DEVICE,
        backed_up=verified.credential_backed_up,
    )
    session.add(passkey)
    await session.flush()
    return passkey


# --- Sign-in ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Assertion:
    """What ``navigator.credentials.get()`` answered."""

    credential_id: bytes
    client_data: bytes
    authenticator_data: bytes
    signature: bytes
    user_handle: bytes | None


async def sign_in_options(session: AsyncSession) -> tuple[dict[str, Any], str]:
    """The options for ``navigator.credentials.get()`` and the token of their challenge.

    No credential is listed: the authenticator offers the passkeys it holds for
    this site, and the person is verified by the device.
    """
    options = generate_authentication_options(
        rp_id=relying_party_id(),
        timeout=int(CHALLENGE_LIFETIME.total_seconds() * 1000),
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    token = await create_challenge(session, PasskeyPurpose.SIGN_IN, options.challenge)
    return options_to_json_dict(options), token


def _presented_sign_count(authenticator_data: bytes) -> int | None:
    try:
        return parse_authenticator_data(authenticator_data).sign_count
    except Exception:
        return None


def verify_assertion(
    passkey: Passkey, user: User, challenge: bytes, answer: Assertion
) -> VerifiedAuthentication:
    """Verify a sign-in answer against the stored passkey of ``user``.

    Raises :class:`Refused` unless: the user handle the authenticator returns is
    the one of the account the credential belongs to; the signature is right for
    the stored public key over ``challenge``, an expected origin and this relying
    party; the device verified the person; and the signature counter moved
    forward when the authenticator keeps one.
    """
    if (
        answer.user_handle is None
        or user.passkey_handle is None
        or passkey.user_id != user.id
        or not hmac.compare_digest(answer.user_handle, user.passkey_handle)
    ):
        raise Refused("user_handle_mismatch")

    def verify(known_sign_count: int) -> VerifiedAuthentication:
        return verify_authentication_response(
            credential=AuthenticationCredential(
                id=bytes_to_base64url(answer.credential_id),
                raw_id=answer.credential_id,
                response=AuthenticatorAssertionResponse(
                    client_data_json=answer.client_data,
                    authenticator_data=answer.authenticator_data,
                    signature=answer.signature,
                    user_handle=answer.user_handle,
                ),
            ),
            expected_challenge=challenge,
            expected_rp_id=relying_party_id(),
            expected_origin=expected_origins(),
            credential_public_key=passkey.public_key,
            credential_current_sign_count=known_sign_count,
            require_user_verification=True,
        )

    try:
        verified = verify(passkey.sign_count)
    except Exception as failure:
        # Whatever the library raises on an answer it does not accept or cannot read.
        # The answer stays refused; what follows only names the reason in the audit log.
        # With a known count of zero the library skips the counter and checks the rest:
        # an answer that then passes was refused for its counter alone, the sign of a
        # copied authenticator.
        if passkey.sign_count > 0:
            try:
                verify(0)
            except Exception:
                pass
            else:
                raise Refused(
                    "sign_count_not_increased",
                    stored_sign_count=passkey.sign_count,
                    presented_sign_count=_presented_sign_count(answer.authenticator_data),
                ) from None
        raise Refused("verification_failed", detail=str(failure)[:300]) from failure
    if not verified.user_verified:
        raise Refused("user_not_verified")
    return verified


async def record_use(
    session: AsyncSession, passkey: Passkey, verified: VerifiedAuthentication
) -> None:
    """Keep the counter and the backup state of an accepted answer."""
    passkey.sign_count = verified.new_sign_count
    passkey.backed_up = verified.credential_backed_up
    passkey.last_used_at = datetime.now(UTC)
    await session.flush()
