"""Passkeys: adding one, signing in with it, and everything that must refuse.

The authenticator is software written here: an ES256 key per credential, the
authenticator data and a "none" attestation built by hand, signed assertions.
The server side under test verifies them with the ``webauthn`` package.
"""

import asyncio
import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import AsyncClient, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, encode_cbor

from syna import cli, limits
from syna.auth import passkey_routes, passkeys, throttle, totp
from syna.auth import service as auth_service
from syna.auth.models import (
    Passkey,
    PasskeyChallenge,
    SessionMethod,
    User,
    UserSession,
)
from syna.config import get_settings
from syna.instance import users as instance_users

from .conftest import PASSWORD, Actor, Api, World, wait_until_blocked

ORIGIN = "http://localhost:5180"
RP_ID = "localhost"

REFUSED = {
    "detail": "This passkey cannot sign in here",
    "code": "auth.passkey_refused",
    "params": {},
}

_USER_PRESENT = 0x01
_USER_VERIFIED = 0x04
_BACKUP_ELIGIBLE = 0x08
_BACKED_UP = 0x10
_ATTESTED = 0x40


# --- A software authenticator -----------------------------------------------


@dataclass
class Credential:
    id: bytes
    key: ec.EllipticCurvePrivateKey
    user_handle: bytes
    sign_count: int = 0


@dataclass
class Authenticator:
    """What a device with a passkey does, and every way a test wants it to misbehave."""

    origin: str = ORIGIN
    rp_id: str = RP_ID
    user_verified: bool = True
    backup_eligible: bool = False
    backed_up: bool = False
    # Authenticators without a signature counter always say zero (synced passkeys do).
    counts: bool = True
    credentials: list[Credential] = field(default_factory=list)

    def _flags(self, extra: int = 0) -> int:
        flags = _USER_PRESENT | extra
        if self.user_verified:
            flags |= _USER_VERIFIED
        if self.backup_eligible:
            flags |= _BACKUP_ELIGIBLE
        if self.backed_up:
            flags |= _BACKED_UP
        return flags

    def _authenticator_data(self, flags: int, sign_count: int, attested: bytes = b"") -> bytes:
        rp_id_hash = hashlib.sha256(self.rp_id.encode()).digest()
        return rp_id_hash + bytes([flags]) + sign_count.to_bytes(4, "big") + attested

    def _client_data(self, kind: str, challenge: str) -> bytes:
        return json.dumps(
            {"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}
        ).encode()

    def create(self, options: dict) -> dict:
        """Answer ``navigator.credentials.create()``: a new discoverable credential."""
        key = ec.generate_private_key(ec.SECP256R1())
        numbers = key.public_key().public_numbers()
        cose_key = encode_cbor(
            {
                1: 2,  # kty: EC2
                3: -7,  # alg: ES256
                -1: 1,  # crv: P-256
                -2: numbers.x.to_bytes(32, "big"),
                -3: numbers.y.to_bytes(32, "big"),
            }
        )
        credential = Credential(
            id=secrets.token_bytes(32),
            key=key,
            user_handle=base64url_to_bytes(options["user"]["id"]),
        )
        self.credentials.append(credential)
        attested = (
            uuid.UUID("0a11ce00-0000-4000-8000-00000000cafe").bytes
            + len(credential.id).to_bytes(2, "big")
            + credential.id
            + cose_key
        )
        authenticator_data = self._authenticator_data(self._flags(_ATTESTED), 0, attested)
        attestation_object = encode_cbor(
            {"fmt": "none", "attStmt": {}, "authData": authenticator_data}
        )
        return {
            "credential_id": bytes_to_base64url(credential.id),
            "client_data": bytes_to_base64url(
                self._client_data("webauthn.create", options["challenge"])
            ),
            "attestation_object": bytes_to_base64url(attestation_object),
            "transports": ["internal"],
        }

    def get(
        self,
        options: dict,
        credential: Credential | None = None,
        *,
        sign_count: int | None = None,
        user_handle: bytes | None = None,
        key: ec.EllipticCurvePrivateKey | None = None,
    ) -> dict:
        """Answer ``navigator.credentials.get()`` with a signed assertion."""
        credential = credential or self.credentials[-1]
        if sign_count is None:
            if self.counts:
                credential.sign_count += 1
            sign_count = credential.sign_count
        authenticator_data = self._authenticator_data(self._flags(), sign_count)
        client_data = self._client_data("webauthn.get", options["challenge"])
        signature = (key or credential.key).sign(
            authenticator_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256())
        )
        return {
            "credential_id": bytes_to_base64url(credential.id),
            "client_data": bytes_to_base64url(client_data),
            "authenticator_data": bytes_to_base64url(authenticator_data),
            "signature": bytes_to_base64url(signature),
            "user_handle": bytes_to_base64url(user_handle or credential.user_handle),
        }


# --- Helpers ----------------------------------------------------------------


class Clock:
    """The time step the server sees, pinned so that no test crosses a step boundary."""

    def __init__(self) -> None:
        self.step = int(datetime.now(UTC).timestamp()) // totp.PERIOD

    def code(self, secret: str) -> str:
        """A code nobody used yet: of the next time step."""
        self.step += 1
        return totp.code_at(secret, self.step)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    pinned = Clock()
    monkeypatch.setattr(totp, "current_step", lambda now=None: pinned.step)
    return pinned


@pytest.fixture(autouse=True)
def _no_leftover_counts() -> None:
    passkey_routes._sign_in_starts.clear()


async def enrol(actor: Actor, clock: Clock) -> str:
    """Turn on two-step verification with the authenticator app; returns the secret."""
    started = await actor.client.post("/auth/two-step/setup", json={"password": PASSWORD})
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    enabled = await actor.client.post("/auth/two-step/enable", json={"code": clock.code(secret)})
    assert enabled.status_code == 200, enabled.text
    return secret


async def add_passkey(
    actor: Actor,
    authenticator: Authenticator,
    *,
    name: str | None = None,
    code: str | None = None,
) -> dict:
    """Add a passkey of ``authenticator`` to the account of ``actor`` through the API."""
    confirmation = {"password": PASSWORD} | ({"code": code} if code else {})
    begun = await actor.client.post("/auth/passkeys/registration/begin", json=confirmation)
    assert begun.status_code == 200, begun.text
    answer = authenticator.create(begun.json()["options"])
    finished = await actor.client.post(
        "/auth/passkeys/registration/finish", json=answer | ({"name": name} if name else {})
    )
    assert finished.status_code == 201, finished.text
    return finished.json()


async def begin(client: AsyncClient) -> dict:
    response = await client.post("/auth/login/passkey/begin")
    assert response.status_code == 200, response.text
    return response.json()["options"]


async def sign_in(client: AsyncClient, authenticator: Authenticator, **answer) -> Response:
    """A whole sign-in with a passkey from this browser."""
    options = await begin(client)
    return await client.post(
        "/auth/login/passkey/finish", json=authenticator.get(options, **answer)
    )


def carry_challenge(source: AsyncClient, target: AsyncClient) -> None:
    """Give ``target`` the cookie that ties a challenge to the browser that asked for it."""
    [cookie] = [cookie for cookie in source.cookies.jar if cookie.name == "syna_passkey"]
    target.cookies.jar.set_cookie(cookie)


async def refusals(api: Api, reader: Actor) -> list[dict]:
    """The metadata of the refused sign-ins in the audit log, newest first."""
    events = await api.audit(reader, action="auth.sign_in")
    return [event["metadata"] for event in events if event["outcome"] == "failure"]


def assert_refused(response: Response) -> None:
    assert response.status_code == 401, response.text
    assert response.json() == REFUSED
    assert "syna_session" not in response.cookies


@dataclass
class Signed:
    """An account with one passkey, and a browser that is not signed in."""

    owner: Actor
    authenticator: Authenticator
    passkey: dict
    browser: AsyncClient


@pytest.fixture
async def signed(api: Api) -> Signed:
    owner = await api.setup()
    authenticator = Authenticator()
    passkey = await add_passkey(owner, authenticator, name="Laptop")
    return Signed(owner, authenticator, passkey, api.client())


# --- Who the passkeys belong to ---------------------------------------------


def test_the_site_comes_from_the_public_address_only(monkeypatch: pytest.MonkeyPatch) -> None:
    assert passkeys.relying_party_id() == RP_ID
    assert passkeys.expected_origins() == [ORIGIN]

    settings = get_settings().model_copy(
        update={
            "public_base_url": "https://Syna.Example.com/",
            "cors_origins": ["https://app.example.com"],
        }
    )
    monkeypatch.setattr(passkeys, "get_settings", lambda: settings)

    assert passkeys.relying_party_id() == "syna.example.com"
    assert passkeys.expected_origins() == ["https://app.example.com", "https://syna.example.com"]


# --- Adding -----------------------------------------------------------------


async def test_adding_a_passkey_and_signing_in_with_it(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    authenticator = Authenticator(backup_eligible=True, backed_up=True)

    begun = await owner.client.post(
        "/auth/passkeys/registration/begin", json={"password": PASSWORD}
    )
    assert begun.status_code == 200, begun.text
    options = begun.json()["options"]
    # A discoverable credential of this site, the person verified, no attestation.
    assert options["rp"] == {"name": "Syna", "id": RP_ID}
    assert options["authenticatorSelection"] == {
        "residentKey": "required",
        "requireResidentKey": True,
        "userVerification": "required",
    }
    assert options["attestation"] == "none"
    assert options["excludeCredentials"] == []
    assert (options["user"]["name"], options["user"]["displayName"]) == (
        owner.email,
        "Olivia Owner",
    )
    # The handle authenticators keep is random: not the e-mail, not the id.
    handle = base64url_to_bytes(options["user"]["id"])
    assert len(handle) == 64
    assert handle not in (owner.email.encode(), owner.id.bytes, str(owner.id).encode())
    assert await db.scalar(select(User.passkey_handle).where(User.id == owner.id)) == handle
    cookie = begun.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "path=/api/v1/auth" in cookie
    assert "max-age=300" in cookie

    finished = await owner.client.post(
        "/auth/passkeys/registration/finish",
        json=authenticator.create(options) | {"name": "  Phone  "},
    )
    assert finished.status_code == 201, finished.text
    passkey = finished.json()
    assert (passkey["name"], passkey["synced"], passkey["last_used_at"]) == ("Phone", True, None)
    assert (await owner.client.get("/auth/passkeys")).json() == [passkey]
    [added] = await api.audit(owner, action="passkey.add")
    assert (added["outcome"], added["target_type"], added["target_id"]) == (
        "success",
        "user",
        str(owner.id),
    )
    assert added["metadata"] == {"passkey_id": passkey["id"], "name": "Phone", "synced": True}
    stored = await db.scalar(select(Passkey))
    assert (stored.user_id, stored.transports, stored.backup_eligible) == (
        owner.id,
        ["internal"],
        True,
    )
    assert stored.aaguid == "0a11ce00-0000-4000-8000-00000000cafe"
    # A passkey is not two-step verification.
    me = (await owner.client.get("/auth/me")).json()
    assert me["user"]["two_step_enabled"] is False

    browser = api.client()
    options = await begin(browser)
    assert options["rpId"] == RP_ID
    assert options["userVerification"] == "required"
    assert options["allowCredentials"] == []
    before = datetime.now(UTC)
    response = await browser.post("/auth/login/passkey/finish", json=authenticator.get(options))

    assert response.status_code == 200, response.text
    assert response.json()["user"]["id"] == str(owner.id)
    assert "syna_session" in browser.cookies
    assert (await browser.get("/auth/me")).status_code == 200
    # The session says how it was opened and that a second step was confirmed.
    session = await db.scalar(
        select(UserSession).where(UserSession.method == SessionMethod.PASSKEY)
    )
    assert session.user_id == owner.id
    assert session.two_step_at is not None
    assert session.two_step_at >= before - timedelta(seconds=1)
    methods = {
        row["method"]: row["current"] for row in (await browser.get("/auth/sessions")).json()
    }
    assert methods == {"passkey": True, "password": False}
    await db.refresh(stored)
    assert stored.sign_count == 1
    assert stored.last_used_at is not None
    events = await api.audit(owner, action="auth.sign_in")
    assert events[0]["outcome"] == "success"
    assert events[0]["actor"]["user_id"] == str(owner.id)
    assert events[0]["metadata"] == {"method": "passkey", "passkey_id": passkey["id"]}
    # The challenge is gone.
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0


async def test_adding_needs_a_browser_session_not_an_access_token(api: Api) -> None:
    owner = await api.setup()
    token, _ = await api.token(owner)
    passkey = await add_passkey(owner, Authenticator())

    for response in (
        await token.get("/auth/passkeys"),
        await token.post("/auth/passkeys/registration/begin", json={"password": PASSWORD}),
        await token.post(
            "/auth/passkeys/registration/finish",
            json={"credential_id": "aa", "client_data": "aa", "attestation_object": "aa"},
        ),
        await token.patch(f"/auth/passkeys/{passkey['id']}", json={"name": "Mine"}),
        await token.post(f"/auth/passkeys/{passkey['id']}/remove", json={"password": PASSWORD}),
    ):
        assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")
    anonymous = await api.client().post(
        "/auth/passkeys/registration/begin", json={"password": PASSWORD}
    )
    assert (anonymous.status_code, anonymous.json()["code"]) == (401, "auth.required")
    assert len((await owner.client.get("/auth/passkeys")).json()) == 1


async def test_adding_needs_the_password_and_the_code(
    api: Api, db: AsyncSession, clock: Clock
) -> None:
    owner = await api.setup()
    url = "/auth/passkeys/registration/begin"

    missing = await owner.client.post(url, json={})
    assert missing.status_code == 422
    wrong = await owner.client.post(url, json={"password": "not-the-password"})
    assert (wrong.status_code, wrong.json()["code"]) == (422, "auth.wrong_password")
    [failure] = await api.audit(owner, action="passkey.add")
    assert (failure["outcome"], failure["metadata"]) == ("failure", {"reason": "wrong_password"})

    # With two-step verification on, the code is asked for in the same request, even
    # right after the session confirmed one.
    secret = await enrol(owner, clock)
    confirmed = await owner.client.post("/auth/two-step/confirm", json={"code": clock.code(secret)})
    assert confirmed.status_code == 204
    without = await owner.client.post(url, json={"password": PASSWORD})
    assert (without.status_code, without.json()["code"]) == (403, "passkey.code_required")
    bad = await owner.client.post(url, json={"password": PASSWORD, "code": "000000"})
    assert (bad.status_code, bad.json()["code"]) == (422, "auth.invalid_code")
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0
    assert "syna_passkey" not in owner.client.cookies

    passkey = await add_passkey(owner, Authenticator(), code=clock.code(secret))
    assert passkey["name"] == "Passkey"

    # The same for removing one.
    remove = f"/auth/passkeys/{passkey['id']}/remove"
    wrong = await owner.client.post(remove, json={"password": "not-the-password"})
    assert (wrong.status_code, wrong.json()["code"]) == (422, "auth.wrong_password")
    without = await owner.client.post(remove, json={"password": PASSWORD})
    assert (without.status_code, without.json()["code"]) == (403, "passkey.code_required")
    assert len((await owner.client.get("/auth/passkeys")).json()) == 1
    removed = await owner.client.post(
        remove, json={"password": PASSWORD, "code": clock.code(secret)}
    )
    assert removed.status_code == 204
    assert (await owner.client.get("/auth/passkeys")).json() == []


async def test_wrong_passwords_while_adding_are_throttled_like_a_sign_in(api: Api) -> None:
    owner = await api.setup()
    url = "/auth/passkeys/registration/begin"

    for _ in range(throttle.MAX_FAILURES_PER_EMAIL):
        wrong = await owner.client.post(url, json={"password": "not-the-password"})
        assert wrong.status_code == 422

    blocked = await owner.client.post(url, json={"password": PASSWORD})
    assert (blocked.status_code, blocked.json()["code"]) == (429, "auth.throttled")


async def test_an_account_without_a_password_has_no_passkeys(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    authenticator = Authenticator()
    await add_passkey(owner, authenticator)
    # As an account that only signs in through single sign-on.
    await db.execute(update(User).where(User.id == owner.id).values(password_hash=None))
    await db.commit()

    begun = await owner.client.post("/auth/passkeys/registration/begin", json={"password": "x"})
    assert (begun.status_code, begun.json()["code"]) == (409, "passkey.password_required")
    # A passkey added while it had one does not sign in either.
    assert_refused(await sign_in(api.client(), authenticator))
    assert (await refusals(api, owner))[0]["reason"] == "no_password"


async def test_a_registration_answer_must_verify(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    url = "/auth/passkeys/registration"

    async def attempt(authenticator: Authenticator, client: AsyncClient | None = None) -> Response:
        begun = await owner.client.post(f"{url}/begin", json={"password": PASSWORD})
        assert begun.status_code == 200, begun.text
        return await (client or owner.client).post(
            f"{url}/finish", json=authenticator.create(begun.json()["options"])
        )

    cases = {
        "origin": Authenticator(origin="https://evil.example.com"),
        "RP ID hash": Authenticator(rp_id="evil.example.com"),
        "User verification is required": Authenticator(user_verified=False),
    }
    for expected, authenticator in cases.items():
        refused = await attempt(authenticator)
        assert (refused.status_code, refused.json()["code"]) == (
            422,
            "passkey.registration_refused",
        )
        failure = (await api.audit(owner, action="passkey.add"))[0]
        assert failure["outcome"] == "failure"
        assert failure["metadata"]["reason"] == "verification_failed"
        assert expected in failure["metadata"]["detail"]
    assert await db.scalar(select(func.count()).select_from(Passkey)) == 0
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0


async def test_a_registration_challenge_is_single_use_and_bound(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    url = "/auth/passkeys/registration"
    authenticator = Authenticator()

    async def options_of(client: AsyncClient) -> dict:
        begun = await client.post(f"{url}/begin", json={"password": PASSWORD})
        assert begun.status_code == 200, begun.text
        return begun.json()["options"]

    def expired(response: Response) -> bool:
        return (response.status_code, response.json()["code"]) == (
            409,
            "passkey.registration_expired",
        )

    # Used once, by a failure too.
    options = await options_of(owner.client)
    failed = await owner.client.post(
        f"{url}/finish", json=Authenticator(user_verified=False).create(options)
    )
    assert failed.status_code == 422
    assert expired(await owner.client.post(f"{url}/finish", json=authenticator.create(options)))

    # Expired.
    options = await options_of(owner.client)
    await db.execute(
        update(PasskeyChallenge).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    assert expired(await owner.client.post(f"{url}/finish", json=authenticator.create(options)))

    # Another session of the same person, with the cookie of the browser that confirmed.
    options = await options_of(owner.client)
    other = api.client()
    login = await other.post("/auth/login", json={"email": owner.email, "password": PASSWORD})
    assert login.status_code == 200
    carry_challenge(owner.client, other)
    assert expired(await other.post(f"{url}/finish", json=authenticator.create(options)))
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0

    # Without the cookie of the browser that asked.
    options = await options_of(owner.client)
    owner.client.cookies.delete("syna_passkey")
    assert expired(await owner.client.post(f"{url}/finish", json=authenticator.create(options)))

    # A challenge of a sign-in does not add a passkey.
    sign_in_options = await begin(owner.client)
    sign_in_options["user"] = {"id": bytes_to_base64url(b"x" * 64)}
    assert expired(
        await owner.client.post(f"{url}/finish", json=authenticator.create(sign_in_options))
    )
    assert await db.scalar(select(func.count()).select_from(Passkey)) == 0


async def test_a_registration_challenge_is_of_the_person_who_confirmed(
    db: AsyncSession, world: World
) -> None:
    """Someone else, signed in, with the cookie of the browser that confirmed."""
    begun = await world.editor.client.post(
        "/auth/passkeys/registration/begin", json={"password": PASSWORD}
    )
    assert begun.status_code == 200, begun.text
    carry_challenge(world.editor.client, world.admin.client)

    taken = await world.admin.client.post(
        "/auth/passkeys/registration/finish",
        json=Authenticator().create(begun.json()["options"]),
    )

    assert (taken.status_code, taken.json()["code"]) == (409, "passkey.registration_expired")
    assert await db.scalar(select(func.count()).select_from(Passkey)) == 0


@pytest.mark.parametrize("meanwhile", ["nothing", "session_ended", "new_password", "deactivated"])
async def test_a_passkey_is_added_only_while_the_account_and_its_session_still_stand(
    meanwhile: str, api: Api, db: AsyncSession, world: World
) -> None:
    """The challenge is used up, then the session ends, the password is replaced or the
    account is deactivated, and only then is the answer looked at: no passkey is kept,
    or it would outlive what was done to shut its owner out."""
    editor = world.editor
    begun = await editor.client.post(
        "/auth/passkeys/registration/begin", json={"password": PASSWORD}
    )
    assert begun.status_code == 200, begun.text
    answer = Authenticator().create(begun.json()["options"])
    elsewhere = api.client()
    login = await elsewhere.post("/auth/login", json={"email": editor.email, "password": PASSWORD})
    assert login.status_code == 200

    # The account is held here: the request uses its challenge up, then waits for the account.
    user = await db.scalar(select(User).where(User.id == editor.id).with_for_update())
    finishing = asyncio.create_task(
        editor.client.post("/auth/passkeys/registration/finish", json=answer)
    )
    await wait_until_blocked(finishing)
    assert not finishing.done()
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0

    if meanwhile == "session_ended":
        # "Sign out everywhere else", from another browser of the same person.
        assert (await elsewhere.delete("/auth/sessions")).status_code == 204
    elif meanwhile == "new_password":
        await auth_service.set_password(db, user, "a-brand-new-password")
    elif meanwhile == "deactivated":
        await instance_users.update_user(db, editor.id, is_active=False, is_instance_admin=None)
    await db.commit()

    finished = await finishing
    kept = await db.scalar(select(func.count()).select_from(Passkey))
    if meanwhile == "nothing":
        assert (finished.status_code, kept) == (201, 1), finished.text
    else:
        # The answer of a challenge that expired or was started elsewhere, and nothing else.
        assert (finished.status_code, finished.json()["code"]) == (
            409,
            "passkey.registration_expired",
        )
        assert kept == 0


async def test_the_session_that_adds_a_passkey_does_not_end_unseen(
    api: Api, db: AsyncSession, world: World
) -> None:
    """Once the session was found open, ending it waits until the passkey is added."""
    editor = world.editor
    session_id = await db.scalar(select(UserSession.id).where(UserSession.user_id == editor.id))
    await db.rollback()
    elsewhere = api.client()
    login = await elsewhere.post("/auth/login", json={"email": editor.email, "password": PASSWORD})
    assert login.status_code == 200

    # Not the session of someone else.
    assert await passkeys.lock_registrant(db, world.viewer.id, session_id) is None
    await db.rollback()
    registrant = await passkeys.lock_registrant(db, editor.id, session_id)
    assert registrant is not None
    assert registrant.id == editor.id
    ending = asyncio.create_task(elsewhere.delete(f"/auth/sessions/{session_id}"))
    await wait_until_blocked(ending)
    assert not ending.done()
    await db.commit()
    assert (await ending).status_code == 204

    # Ended: it adds nothing any more. Nor does one that ran out.
    assert await passkeys.lock_registrant(db, editor.id, session_id) is None
    await db.rollback()
    await db.execute(
        update(UserSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    other_session = await db.scalar(select(UserSession.id).where(UserSession.user_id == editor.id))
    assert await passkeys.lock_registrant(db, editor.id, other_session) is None
    await db.rollback()


async def begin_adding(actor: Actor, **confirmation: str) -> dict:
    begun = await actor.client.post("/auth/passkeys/registration/begin", json=confirmation)
    assert begun.status_code == 200, begun.text
    return begun.json()["options"]


async def finish_adding(actor: Actor, options: dict) -> Response:
    return await actor.client.post(
        "/auth/passkeys/registration/finish", json=Authenticator().create(options)
    )


def start_again(response: Response) -> bool:
    """The answer of a registration whose challenge expired, was used or was started elsewhere."""
    return response.status_code == 409 and response.json()["code"] == "passkey.registration_expired"


async def test_a_new_password_drops_the_registrations_the_old_one_confirmed(
    api: Api, db: AsyncSession
) -> None:
    """The session that changes the password stays open: what it began before, it began
    with a password that is no longer the one of the account."""
    owner = await api.setup()
    options = await begin_adding(owner, password=PASSWORD)

    changed = await owner.client.post(
        "/auth/me/password",
        json={"current_password": PASSWORD, "new_password": "a-brand-new-password"},
    )
    assert changed.status_code == 204, changed.text
    assert (await owner.client.get("/auth/me")).status_code == 200

    assert start_again(await finish_adding(owner, options))
    assert await db.scalar(select(func.count()).select_from(Passkey)) == 0
    # One begun with the new password is added.
    options = await begin_adding(owner, password="a-brand-new-password")
    assert (await finish_adding(owner, options)).status_code == 201


@pytest.mark.parametrize("how", ["own_account", "command_line", "admin"])
async def test_two_step_turned_off_drops_the_registrations_its_code_confirmed(
    how: str, db: AsyncSession, world: World, clock: Clock
) -> None:
    """A registration confirmed with a code does not outlive the second step it came from."""
    editor = world.editor
    secret = await enrol(editor, clock)
    options = await begin_adding(editor, password=PASSWORD, code=clock.code(secret))

    if how == "own_account":
        off = await editor.client.post(
            "/auth/two-step/disable", json={"password": PASSWORD, "code": clock.code(secret)}
        )
        assert off.status_code == 204, off.text
    elif how == "command_line":
        await cli.reset_two_step(db, editor.email)
        await db.commit()
    else:
        reset = await world.owner.client.post(
            f"/instance/users/{editor.id}/two-step/reset", json={"password": PASSWORD}
        )
        assert reset.status_code == 204, reset.text

    late = await finish_adding(editor, options)
    if how == "admin":
        # An admin's reset ends the sessions of the person, and what they began goes with them.
        assert late.status_code == 401
        login = await editor.client.post(
            "/auth/login", json={"email": editor.email, "password": PASSWORD}
        )
        assert login.status_code == 200, login.text
        late = await finish_adding(editor, options)
    else:
        # The session stays open.
        assert (await editor.client.get("/auth/me")).status_code == 200
    assert start_again(late)
    assert await db.scalar(select(func.count()).select_from(Passkey)) == 0
    # One begun afterwards, with what the account asks for now, is added.
    options = await begin_adding(editor, password=PASSWORD)
    assert (await finish_adding(editor, options)).status_code == 201


async def test_two_step_turned_on_drops_the_registrations_a_password_alone_confirmed(
    api: Api, db: AsyncSession, clock: Clock
) -> None:
    """Begun when the password was enough, answered when a code is asked for as well."""
    owner = await api.setup()
    options = await begin_adding(owner, password=PASSWORD)

    secret = await enrol(owner, clock)

    assert start_again(await finish_adding(owner, options))
    assert await db.scalar(select(func.count()).select_from(Passkey)) == 0
    # One begun afterwards, with the code the account now asks for, is added.
    options = await begin_adding(owner, password=PASSWORD, code=clock.code(secret))
    assert (await finish_adding(owner, options)).status_code == 201


async def test_a_person_has_at_most_twenty_passkeys_and_none_twice(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "MAX_PASSKEYS_PER_PERSON", 2)
    owner = await api.setup()
    authenticator = Authenticator()
    first = await add_passkey(owner, authenticator)

    # The ones the person has are excluded, so an authenticator does not make a second.
    begun = await owner.client.post(
        "/auth/passkeys/registration/begin", json={"password": PASSWORD}
    )
    [excluded] = begun.json()["options"]["excludeCredentials"]
    assert excluded == {
        "id": bytes_to_base64url(authenticator.credentials[0].id),
        "type": "public-key",
        "transports": ["internal"],
    }
    # The same credential again, from an authenticator that ignores the exclusion.
    replay = authenticator.create(begun.json()["options"])
    stored = await db.scalar(select(Passkey))
    replay["credential_id"] = bytes_to_base64url(stored.credential_id)
    again = await owner.client.post("/auth/passkeys/registration/finish", json=replay)
    assert again.status_code == 422

    await add_passkey(owner, Authenticator())
    full = await owner.client.post("/auth/passkeys/registration/begin", json={"password": PASSWORD})
    assert (full.status_code, full.json()["code"]) == (409, "passkey.limit_reached")
    assert full.json()["params"] == {"limit": 2}
    listed = (await owner.client.get("/auth/passkeys")).json()
    assert [row["id"] for row in listed][0:1] == [first["id"]]
    assert len(listed) == 2


# --- Renaming and removing --------------------------------------------------


async def test_renaming_and_removing_a_passkey(api: Api, signed: Signed) -> None:
    owner, passkey = signed.owner, signed.passkey
    url = f"/auth/passkeys/{passkey['id']}"

    renamed = await owner.client.patch(url, json={"name": "Work laptop"})
    assert (renamed.status_code, renamed.json()["name"]) == (200, "Work laptop")
    [event] = await api.audit(owner, action="passkey.rename")
    assert event["metadata"] == {
        "passkey_id": passkey["id"],
        "from": "Laptop",
        "to": "Work laptop",
    }
    assert (await owner.client.patch(url, json={"name": " "})).status_code == 422

    # Signed in with it, then removed: the session stays, the passkey no longer signs in.
    assert (await sign_in(signed.browser, signed.authenticator)).status_code == 200
    removed = await owner.client.post(f"{url}/remove", json={"password": PASSWORD})
    assert removed.status_code == 204
    [event] = await api.audit(owner, action="passkey.remove")
    assert event["metadata"] == {"passkey_id": passkey["id"], "name": "Work laptop"}
    assert (await owner.client.get("/auth/passkeys")).json() == []
    assert (await signed.browser.get("/auth/me")).status_code == 200

    assert_refused(await sign_in(api.client(), signed.authenticator))
    assert (await refusals(api, owner))[0] == {"method": "passkey", "reason": "unknown_credential"}
    gone = await owner.client.post(f"{url}/remove", json={"password": PASSWORD})
    assert (gone.status_code, gone.json()["code"]) == (404, "passkey.not_found")


async def test_the_passkeys_of_someone_else_look_missing(api: Api, world: World) -> None:
    passkey = await add_passkey(world.editor, Authenticator(), name="Editor's")

    listed = await world.admin.client.get("/auth/passkeys")
    assert listed.json() == []
    renamed = await world.admin.client.patch(f"/auth/passkeys/{passkey['id']}", json={"name": "X"})
    removed = await world.admin.client.post(
        f"/auth/passkeys/{passkey['id']}/remove", json={"password": PASSWORD}
    )
    missing = await world.admin.client.patch(f"/auth/passkeys/{uuid.uuid4()}", json={"name": "X"})
    for response in (renamed, removed, missing):
        assert response.status_code == 404
        assert response.json() == missing.json()
    assert (await world.editor.client.get("/auth/passkeys")).json()[0]["name"] == "Editor's"


# --- Signing in: what is refused ---------------------------------------------


async def test_every_refusal_is_the_same_answer_with_its_reason_in_the_audit_log(
    api: Api, db: AsyncSession, signed: Signed
) -> None:
    owner, authenticator = signed.owner, signed.authenticator
    credential = authenticator.credentials[0]
    stranger = Authenticator()
    stranger.credentials.append(
        Credential(
            id=secrets.token_bytes(32),
            key=ec.generate_private_key(ec.SECP256R1()),
            user_handle=credential.user_handle,
        )
    )

    async def last() -> dict:
        return (await refusals(api, owner))[0]

    async def refused_for(reason: str, response: Response, detail: str | None = None) -> None:
        assert_refused(response)
        refusal = await last()
        assert refusal["reason"] == reason, refusal
        if detail is not None:
            assert detail in refusal["detail"], refusal
        # The throttle has its own tests: here every case starts from nothing.
        throttle.login_throttle.clear()

    def elsewhere(**changes) -> Authenticator:
        """The same device and key, answering as something it should not."""
        return Authenticator(credentials=[credential], **changes)

    browser = signed.browser
    await refused_for("unknown_credential", await sign_in(browser, stranger))
    await refused_for(
        "verification_failed",
        await sign_in(browser, elsewhere(origin="https://evil.example.com")),
        "Unexpected client data origin",
    )
    await refused_for(
        "verification_failed",
        await sign_in(browser, elsewhere(origin="http://localhost:9999")),
        "Unexpected client data origin",
    )
    await refused_for(
        "verification_failed",
        await sign_in(browser, elsewhere(rp_id="evil.example.com")),
        "Unexpected RP ID hash",
    )
    await refused_for(
        "verification_failed",
        await sign_in(browser, elsewhere(user_verified=False)),
        "User verification is required",
    )
    await refused_for(
        "verification_failed",
        await sign_in(browser, authenticator, key=ec.generate_private_key(ec.SECP256R1())),
        "Could not verify authentication signature",
    )
    await refused_for(
        "user_handle_mismatch",
        await sign_in(browser, authenticator, user_handle=secrets.token_bytes(64)),
    )
    # Without the cookie of a browser that asked.
    options = await begin(browser)
    await refused_for(
        "challenge_invalid",
        await api.client().post("/auth/login/passkey/finish", json=authenticator.get(options)),
    )
    # With an answer that is not base64url of anything.
    options = await begin(browser)
    await refused_for(
        "unknown_credential",
        await browser.post(
            "/auth/login/passkey/finish", json=authenticator.get(options) | {"credential_id": "a"}
        ),
    )
    # Every refusal that knew the account names it; none opened a session.
    named = [refusal for refusal in await refusals(api, owner) if "email" in refusal]
    assert len(named) == 7
    assert {refusal["email"] for refusal in named} == {owner.email}
    assert {refusal["passkey_id"] for refusal in named} == {signed.passkey["id"]}
    assert (
        await db.scalar(select(func.count()).where(UserSession.method == SessionMethod.PASSKEY))
        == 0
    )
    # The counter of the stored passkey did not move.
    assert await db.scalar(select(Passkey.sign_count)) == 0


async def test_a_challenge_is_used_once_whether_the_answer_was_right_or_wrong(
    api: Api, db: AsyncSession, signed: Signed
) -> None:
    browser, authenticator = signed.browser, signed.authenticator

    # A wrong answer uses it up: the right one for the same challenge comes too late.
    options = await begin(browser)
    wrong = authenticator.get(options, user_handle=secrets.token_bytes(64))
    assert_refused(await browser.post("/auth/login/passkey/finish", json=wrong))
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0
    assert_refused(
        await browser.post("/auth/login/passkey/finish", json=authenticator.get(options))
    )
    assert (await refusals(api, signed.owner))[0]["reason"] == "challenge_invalid"

    # A right answer signs in once: the same answer again is refused.
    options = await begin(browser)
    answer = authenticator.get(options)
    replayer = api.client()
    carry_challenge(browser, replayer)
    assert (await browser.post("/auth/login/passkey/finish", json=answer)).status_code == 200
    assert_refused(await replayer.post("/auth/login/passkey/finish", json=answer))
    assert (await refusals(api, signed.owner))[0]["reason"] == "challenge_invalid"


async def test_a_challenge_expires(api: Api, db: AsyncSession, signed: Signed) -> None:
    options = await begin(signed.browser)
    await db.execute(
        update(PasskeyChallenge).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()

    assert_refused(
        await signed.browser.post(
            "/auth/login/passkey/finish", json=signed.authenticator.get(options)
        )
    )
    assert (await refusals(api, signed.owner))[0]["reason"] == "challenge_invalid"
    # The next one to ask clears what expired.
    await db.execute(delete(PasskeyChallenge))
    await begin(signed.browser)
    await db.execute(
        update(PasskeyChallenge).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    await begin(api.client())
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 1


async def test_a_challenge_belongs_to_the_browser_that_asked(api: Api, signed: Signed) -> None:
    """The answer to the challenge of one browser, sent from another that asked too."""
    victim, attacker = signed.browser, api.client()
    options = await begin(victim)
    await begin(attacker)

    assert_refused(
        await attacker.post("/auth/login/passkey/finish", json=signed.authenticator.get(options))
    )
    refusal = (await refusals(api, signed.owner))[0]
    assert refusal["reason"] == "verification_failed"
    assert "challenge" in refusal["detail"]
    # The cookie is what makes a browser the one that asked: with it, the answer is taken.
    options = await begin(victim)
    same_browser = api.client()
    carry_challenge(victim, same_browser)
    taken = await same_browser.post(
        "/auth/login/passkey/finish", json=signed.authenticator.get(options)
    )
    assert taken.status_code == 200

    # A challenge made to add a passkey does not sign in.
    begun = await signed.owner.client.post(
        "/auth/passkeys/registration/begin", json={"password": PASSWORD}
    )
    challenge = {"challenge": begun.json()["options"]["challenge"]}
    assert_refused(
        await signed.owner.client.post(
            "/auth/login/passkey/finish", json=signed.authenticator.get(challenge)
        )
    )
    assert (await refusals(api, signed.owner))[0]["reason"] == "challenge_invalid"


async def test_a_signature_counter_that_does_not_move_forward_is_refused(
    api: Api, db: AsyncSession, signed: Signed
) -> None:
    authenticator = signed.authenticator
    for _ in range(3):
        assert (await sign_in(api.client(), authenticator)).status_code == 200
    assert await db.scalar(select(Passkey.sign_count)) == 3

    # A copy of the authenticator that is behind, then one that repeats the last count.
    for presented in (2, 3):
        assert_refused(await sign_in(signed.browser, authenticator, sign_count=presented))
        refusal = (await refusals(api, signed.owner))[0]
        assert refusal == {
            "method": "passkey",
            "reason": "sign_count_not_increased",
            "stored_sign_count": 3,
            "presented_sign_count": presented,
            "email": signed.owner.email,
            "passkey_id": signed.passkey["id"],
        }
    # A wrong signature with a low counter is not mistaken for a copy.
    forged = await sign_in(
        signed.browser, authenticator, sign_count=1, key=ec.generate_private_key(ec.SECP256R1())
    )
    assert_refused(forged)
    assert (await refusals(api, signed.owner))[0]["reason"] == "verification_failed"
    assert await db.scalar(select(Passkey.sign_count)) == 3

    assert (await sign_in(signed.browser, authenticator)).status_code == 200
    assert await db.scalar(select(Passkey.sign_count)) == 4


async def test_an_authenticator_without_a_counter_signs_in_again_and_again(
    api: Api, db: AsyncSession
) -> None:
    owner = await api.setup()
    synced = Authenticator(counts=False, backup_eligible=True, backed_up=True)
    await add_passkey(owner, synced)

    for _ in range(2):
        assert (await sign_in(api.client(), synced)).status_code == 200
    assert await db.scalar(select(Passkey.sign_count)) == 0


async def test_a_credential_with_the_handle_of_another_person_is_refused(
    api: Api, world: World
) -> None:
    editor_device, viewer_device = Authenticator(), Authenticator()
    await add_passkey(world.editor, editor_device)
    await add_passkey(world.viewer, viewer_device)
    viewer_handle = viewer_device.credentials[0].user_handle

    # The editor's credential, rightly signed, claiming to be the viewer's.
    response = await sign_in(api.client(), editor_device, user_handle=viewer_handle)

    assert_refused(response)
    refusal = (await refusals(api, world.owner))[0]
    assert (refusal["reason"], refusal["email"]) == ("user_handle_mismatch", world.editor.email)
    # Each one still signs in to their own account.
    for device, actor in ((editor_device, world.editor), (viewer_device, world.viewer)):
        signed_in = await sign_in(api.client(), device)
        assert signed_in.json()["user"]["id"] == str(actor.id)


async def test_a_deactivated_account_does_not_sign_in_with_its_passkey(
    api: Api, db: AsyncSession, world: World
) -> None:
    device = Authenticator()
    await add_passkey(world.editor, device)
    browser = api.client()
    assert (await sign_in(browser, device)).status_code == 200

    deactivated = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": False}
    )
    assert deactivated.status_code == 200, deactivated.text

    # The session it opened ended with the others, and it opens no new one.
    assert (await browser.get("/auth/me")).status_code == 401
    assert_refused(await sign_in(api.client(), device))
    refusal = (await refusals(api, world.owner))[0]
    assert (refusal["reason"], refusal["email"]) == ("deactivated", world.editor.email)
    assert await db.scalar(select(func.count()).where(UserSession.user_id == world.editor.id)) == 0
    # The passkey is kept, as the password is: it works again once the account is back.
    restored = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": True}
    )
    assert restored.status_code == 200, restored.text
    assert (await sign_in(api.client(), device)).status_code == 200


@pytest.mark.parametrize("meanwhile", ["deactivated", "passkey_removed"])
async def test_a_sign_in_racing_a_deactivation_or_a_removal_opens_no_session(
    meanwhile: str, api: Api, db: AsyncSession, world: World
) -> None:
    """The answer arrives while the account is being deactivated or the passkey removed:
    the sign-in waits for the account, then sees what was done to it."""
    device = Authenticator()
    await add_passkey(world.editor, device)
    browser = api.client()
    options = await begin(browser)

    if meanwhile == "deactivated":
        await instance_users.update_user(
            db, world.editor.id, is_active=False, is_instance_admin=None
        )
    else:
        await db.execute(select(User.id).where(User.id == world.editor.id).with_for_update())
        await db.execute(delete(Passkey))
    answering = asyncio.create_task(
        browser.post("/auth/login/passkey/finish", json=device.get(options))
    )
    await wait_until_blocked(answering)
    assert not answering.done()
    await db.commit()

    assert_refused(await answering)
    assert (await browser.get("/auth/me")).status_code == 401
    assert (
        await db.scalar(
            select(func.count())
            .select_from(UserSession)
            .where(UserSession.method == SessionMethod.PASSKEY)
        )
        == 0
    )
    reason = "deactivated" if meanwhile == "deactivated" else "unknown_credential"
    assert (await refusals(api, world.owner))[0]["reason"] == reason


async def test_an_account_removed_for_good_loses_its_passkeys(
    api: Api, db: AsyncSession, world: World
) -> None:
    device = Authenticator()
    await add_passkey(world.viewer, device)
    await world.viewer.client.post("/auth/passkeys/registration/begin", json={"password": PASSWORD})

    await db.execute(delete(User).where(User.id == world.viewer.id))
    await db.commit()

    assert await db.scalar(select(func.count()).select_from(Passkey)) == 0
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0
    assert_refused(await sign_in(api.client(), device))


async def test_a_new_password_ends_passkey_sessions_and_keeps_the_passkeys(
    api: Api, db: AsyncSession, signed: Signed
) -> None:
    assert (await sign_in(signed.browser, signed.authenticator)).status_code == 200

    await cli.reset_password(db, signed.owner.email, "a-brand-new-password")
    await db.commit()

    assert (await signed.browser.get("/auth/me")).status_code == 401
    assert await db.scalar(select(func.count()).select_from(Passkey)) == 1
    assert (await sign_in(api.client(), signed.authenticator)).status_code == 200


# --- Signing in: the throttle -------------------------------------------------


async def test_refused_answers_are_throttled_per_account(
    api: Api, db: AsyncSession, signed: Signed
) -> None:
    wrong_key = ec.generate_private_key(ec.SECP256R1())

    for _ in range(throttle.MAX_FAILURES_PER_EMAIL):
        assert_refused(await sign_in(api.client(), signed.authenticator, key=wrong_key))

    blocked = await sign_in(api.client(), signed.authenticator)
    assert (blocked.status_code, blocked.json()["code"]) == (429, "auth.throttled")
    assert 0 < int(blocked.headers["retry-after"]) <= throttle.WINDOW.total_seconds()
    # The answer was not even looked at, and its challenge is used up all the same.
    assert await db.scalar(select(func.count()).select_from(PasskeyChallenge)) == 0
    # The password of the account is counted apart, and so is every other account.
    password = await api.client().post(
        "/auth/login", json={"email": signed.owner.email, "password": PASSWORD}
    )
    assert password.status_code == 200


async def test_a_passkey_that_works_does_not_clear_the_failures_of_the_password(
    api: Api, signed: Signed
) -> None:
    wrong = {"email": signed.owner.email, "password": "not-the-password"}
    for _ in range(throttle.MAX_FAILURES_PER_EMAIL - 1):
        assert (await api.client().post("/auth/login", json=wrong)).status_code == 401

    assert (await sign_in(api.client(), signed.authenticator)).status_code == 200

    assert (await api.client().post("/auth/login", json=wrong)).status_code == 401
    blocked = await api.client().post(
        "/auth/login", json={"email": signed.owner.email, "password": PASSWORD}
    )
    assert blocked.status_code == 429


async def test_refused_answers_are_throttled_per_address_with_the_passwords(
    api: Api, signed: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(throttle, "MAX_FAILURES_PER_IP", 3)
    # Unknown passkeys, each one different: nothing but the address ties them together.
    for _ in range(3):
        stranger = Authenticator()
        stranger.credentials.append(
            Credential(secrets.token_bytes(32), ec.generate_private_key(ec.SECP256R1()), b"h" * 64)
        )
        assert_refused(await sign_in(api.client(), stranger))

    blocked = await sign_in(api.client(), signed.authenticator)
    assert (blocked.status_code, blocked.json()["code"]) == (429, "auth.throttled")
    # It is the counter of the password sign-in: the same address is held there too.
    password = await api.client().post(
        "/auth/login", json={"email": signed.owner.email, "password": PASSWORD}
    )
    assert password.status_code == 429


async def test_one_address_starts_a_limited_number_of_sign_ins(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(passkey_routes._sign_in_starts, "limit", 2)
    browser = api.client()

    await begin(browser)
    await begin(browser)
    blocked = await browser.post("/auth/login/passkey/begin")

    assert (blocked.status_code, blocked.json()["code"]) == (429, "auth.throttled")
    assert blocked.json()["params"]["retry_after"] > 0


# --- Two-step verification stays the authenticator app -------------------------


async def test_a_workspace_that_requires_two_step_still_asks_for_the_authenticator_app(
    api: Api, world: World, clock: Clock
) -> None:
    await enrol(world.owner, clock)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text
    device = Authenticator()
    await add_passkey(world.editor, device)

    # Signed in with a passkey, without the authenticator app: held out of Acme.
    browser = api.client()
    me = (await sign_in(browser, device)).json()
    assert me["user"]["two_step_enabled"] is False
    assert world.acme not in [workspace["id"] for workspace in me["workspaces"]]
    assert me["workspaces_requiring_two_step"] == [{"id": world.acme, "name": "Acme"}]
    held = await browser.get(f"/workspaces/{world.acme}")
    assert (held.status_code, held.json()["code"]) == (403, "workspace.two_step_required")
    assert (await browser.get(f"/workspaces/{world.other}")).status_code == 200
    # Neither does a token of that person get in.
    token, _ = await api.token(world.editor)
    held = await token.get(f"/workspaces/{world.acme}")
    assert (held.status_code, held.json()["code"]) == (403, "workspace.two_step_required")

    # With the authenticator app on, a passkey sign-in reaches it.
    await enrol(world.editor, clock)
    browser = api.client()
    me = (await sign_in(browser, device)).json()
    assert world.acme in [workspace["id"] for workspace in me["workspaces"]]
    assert me["workspaces_requiring_two_step"] == []
    assert (await browser.get(f"/workspaces/{world.acme}")).status_code == 200


async def test_a_passkey_sign_in_counts_as_a_recent_second_step(
    api: Api, db: AsyncSession, clock: Clock
) -> None:
    owner = await api.setup()
    secret = await enrol(owner, clock)
    device = Authenticator()
    await add_passkey(owner, device, code=clock.code(secret))
    browser = api.client()
    assert (await sign_in(browser, device)).status_code == 200

    # What needs a recent second step passes, as right after a code.
    created = await browser.post("/auth/tokens", json={"name": "from a passkey session"})
    assert created.status_code == 201, created.text
    # Ten minutes later it asks again, as for any session.
    await db.execute(
        update(UserSession)
        .where(UserSession.method == SessionMethod.PASSKEY)
        .values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    later = await browser.post("/auth/tokens", json={"name": "later"})
    assert (later.status_code, later.json()["code"]) == (
        403,
        "auth.two_step_confirmation_required",
    )
    # The password sign-in of the account still stops at the code.
    password = await api.client().post(
        "/auth/login", json={"email": owner.email, "password": PASSWORD}
    )
    assert (password.status_code, password.json()["code"]) == (401, "auth.two_step_required")


# --- The operator -----------------------------------------------------------


async def test_command_line_removes_the_passkeys_of_a_person(
    api: Api, db: AsyncSession, world: World
) -> None:
    device, other_device = Authenticator(), Authenticator()
    await add_passkey(world.editor, device)
    await add_passkey(world.editor, other_device)
    await add_passkey(world.viewer, Authenticator())
    browser = api.client()
    assert (await sign_in(browser, device)).status_code == 200

    message = await cli.remove_passkeys(db, world.editor.email.upper())
    await db.commit()

    assert "removed: 2" in message
    assert "ended: 1" in message
    assert (await world.editor.client.get("/auth/passkeys")).json() == []
    # The session opened with a passkey ended; the one opened with the password did not.
    assert (await browser.get("/auth/me")).status_code == 401
    assert (await world.editor.client.get("/auth/me")).status_code == 200
    for lost in (device, other_device):
        assert_refused(await sign_in(api.client(), lost))
    assert len((await world.viewer.client.get("/auth/passkeys")).json()) == 1
    login = await api.client().post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    assert login.status_code == 200
    [event] = await api.audit(world.owner, action="user.remove_passkeys")
    assert event["actor"] is None
    assert (event["target_type"], event["target_id"]) == ("user", str(world.editor.id))
    assert event["metadata"] == {
        "email": world.editor.email,
        "removed": 2,
        "ended_sessions": 1,
        "via": "cli",
    }
    assert "no passkeys" in await cli.remove_passkeys(db, world.editor.email)
    with pytest.raises(cli.CommandError, match="No account"):
        await cli.remove_passkeys(db, "nobody@example.com")
    args = cli._parser().parse_args(["admin", "remove-passkeys", "a@example.com"])
    assert (args.command, args.email) == ("remove-passkeys", "a@example.com")
