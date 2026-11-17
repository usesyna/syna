"""Push notifications: the Web Push protocol, subscriptions, and what is sent to whom."""

import json
import uuid

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli
from syna.config import get_settings
from syna.notifications import push, webpush
from syna.notifications.models import Notification, PushSubscription
from syna.realtime.models import RealtimeConnection

from .conftest import Actor, World
from .messaging import add_member, create_channel, join, mention, post

# RFC 8291, Appendix A.
RFC = {
    "plaintext": b"When I grow up, I want to be a watermelon",
    "as_private": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
    "ua_private": "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94",
    "ua_public": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6"
    "SRpkNtoIAiw4",
    "salt": "DGv6ra1nlYgDCS1FRnbzlw",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    "header": "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
    "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8",
    "ciphertext": "8pfeW0KbunFT06SuDKoJH9Ql87S1QUrdirN6GcG7sFz1y1sqLgVi1VhjVkHsUoEsbI_0LpXMuGvnzQ",
}


def decrypt(body: bytes, ua_private: str, auth: str) -> bytes:
    """What the browser does (RFC 8291), to read what the server sent."""
    salt, key_length = body[:16], body[20]
    as_public = body[21 : 21 + key_length]
    ciphertext = body[21 + key_length :]
    private = webpush.private_key(ua_private)
    ua_public = webpush._public_bytes(private.public_key())
    shared = private.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public)
    )
    ikm = webpush._hkdf(
        webpush.b64decode(auth), shared, b"WebPush: info\x00" + ua_public + as_public, 32
    )
    key = webpush._hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = webpush._hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    plain = AESGCM(key).decrypt(nonce, ciphertext, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


def test_encryption_matches_the_rfc_8291_example() -> None:
    body = webpush.encrypt(
        RFC["plaintext"],
        RFC["ua_public"],
        RFC["auth"],
        server_private=webpush.private_key(RFC["as_private"]),
        salt=webpush.b64decode(RFC["salt"]),
    )
    assert body[:86] == webpush.b64decode(RFC["header"])
    assert body[86:] == webpush.b64decode(RFC["ciphertext"])
    assert decrypt(body, RFC["ua_private"], RFC["auth"]) == RFC["plaintext"]


def test_vapid_authorization_is_a_signed_jwt_for_the_push_service() -> None:
    public, private = webpush.generate_keys()
    header = webpush.vapid_authorization(
        "https://fcm.googleapis.com/fcm/send/abc", private, public, "mailto:ops@corp-mail.org"
    )
    token = header.removeprefix("vapid t=").split(", k=")[0]
    assert header.endswith(f", k={public}")
    head, claims, signature = token.split(".")
    assert json.loads(webpush.b64decode(claims))["aud"] == "https://fcm.googleapis.com"
    raw = webpush.b64decode(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    webpush.public_key(public).verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


def test_the_keys_command_prints_a_usable_pair(capsys: pytest.CaptureFixture) -> None:
    assert cli.main(["push", "keys"]) == 0
    lines = dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines() if "=" in line)
    public, private = lines["SYNA_VAPID_PUBLIC_KEY"], lines["SYNA_VAPID_PRIVATE_KEY"]
    assert webpush.private_key(private).public_key().public_numbers() == (
        webpush.public_key(public).public_numbers()
    )


# --- Subscriptions and sending ---------------------------------------------------------


class PushService:
    """A recording push service behind the HTTP client of the push module."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 201

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> PushService:
    public, private = webpush.generate_keys()
    settings = get_settings()
    monkeypatch.setattr(settings, "vapid_public_key", public)
    monkeypatch.setattr(settings, "vapid_private_key", type(settings.secret_key)(private))
    monkeypatch.setattr(settings, "vapid_subject", "mailto:ops@corp-mail.org")
    fake = PushService()
    monkeypatch.setattr(
        push, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    )
    return fake


def device() -> tuple[dict, str]:
    """A browser subscription and its private key."""
    key = ec.generate_private_key(ec.SECP256R1())
    private = webpush.b64encode(key.private_numbers().private_value.to_bytes(32, "big"))
    return {
        "endpoint": f"https://fcm.googleapis.com/fcm/send/{uuid.uuid4()}",
        "keys": {
            "p256dh": webpush.b64encode(webpush._public_bytes(key.public_key())),
            "auth": webpush.b64encode(uuid.uuid4().bytes),
        },
        "label": "Laptop",
    }, private


async def subscribe(actor: Actor, subscription: dict) -> dict:
    response = await actor.client.post("/notifications/push/subscriptions", json=subscription)
    assert response.status_code == 201, response.text
    return response.json()


async def run_push(db: AsyncSession, user: Actor) -> int:
    ids = list(await db.scalars(select(Notification.id).where(Notification.user_id == user.id)))
    sent = await push._send(db, user.id, ids)
    await db.commit()
    return sent


async def test_without_keys_push_is_off(world: World) -> None:
    subscription, _ = device()
    response = await world.editor.client.post(
        "/notifications/push/subscriptions", json=subscription
    )
    assert response.json()["code"] == "push.not_configured"
    assert (await world.editor.client.get("/instance")).json()["push_public_key"] is None


async def test_devices_are_registered_listed_and_removed(
    world: World, service: PushService
) -> None:
    subscription, _ = device()
    created = await subscribe(world.editor, subscription)
    assert (created["label"], created["service"]) == ("Laptop", "fcm.googleapis.com")
    # Registering again keeps one device.
    await subscribe(world.editor, subscription)
    devices = (await world.editor.client.get("/notifications/push/subscriptions")).json()
    assert [d["id"] for d in devices] == [created["id"]]
    url = f"/notifications/push/subscriptions/{created['id']}"
    assert (await world.admin.client.delete(url)).status_code == 404
    assert (await world.editor.client.delete(url)).status_code == 204
    instance = (await world.editor.client.get("/instance")).json()
    assert instance["push_public_key"] == get_settings().vapid_public_key


async def test_endpoints_outside_known_push_services_are_refused(
    world: World, service: PushService
) -> None:
    for endpoint in (
        "https://10.0.0.5/push/abc",
        "https://127.0.0.1:8443/push",
        "https://169.254.169.254/latest/meta-data",
        "http://fcm.googleapis.com/fcm/send/x",
        "https://attacker.example.net/fcm.googleapis.com",
        "https://fcm.googleapis.com.evil.net/x",
    ):
        subscription, _ = device()
        subscription["endpoint"] = endpoint
        response = await world.editor.client.post(
            "/notifications/push/subscriptions", json=subscription
        )
        assert response.status_code == 422, endpoint
        assert response.json()["code"] == "push.unknown_service"
    assert service.requests == []


async def test_a_mention_is_pushed_without_its_text_and_decrypts(
    db: AsyncSession, world: World, service: PushService
) -> None:
    subscription, private = device()
    await subscribe(world.admin, subscription)
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} the launch date is May 4")
    assert await run_push(db, world.admin) == 1
    [request] = service.requests
    assert request.headers["content-encoding"] == "aes128gcm"
    assert request.headers["authorization"].startswith("vapid t=")
    assert len(request.headers["topic"]) <= 32
    data = json.loads(decrypt(request.content, private, subscription["keys"]["auth"]))
    assert data["title"] == "Editor mentioned you in #launch"
    assert data["body"] == ""
    assert data["tag"] == f"conversation:{channel['id']}"
    assert "May 4" not in json.dumps(data)


async def test_no_push_to_people_in_the_app_or_who_lost_access(
    db: AsyncSession, world: World, service: PushService
) -> None:
    subscription, _ = device()
    await subscribe(world.admin, subscription)
    channel = await create_channel(world.editor, world.general, "inner", is_private=True)
    assert (await add_member(world.editor, channel, world.admin)).status_code == 200
    await post(world.editor, channel, f"{mention(world.admin)} secret")
    db.add(
        RealtimeConnection(
            id=uuid.uuid4(), hub_id=uuid.uuid4(), user_id=world.admin.id, active=True
        )
    )
    await db.commit()
    assert await run_push(db, world.admin) == 0
    await db.execute(RealtimeConnection.__table__.delete())
    await db.commit()
    await world.editor.client.delete(f"/conversations/{channel['id']}/members/{world.admin.id}")
    assert await run_push(db, world.admin) == 0
    assert service.requests == []


async def test_a_gone_subscription_is_removed_and_a_failure_blocks_nothing(
    db: AsyncSession, world: World, service: PushService
) -> None:
    subscription, _ = device()
    await subscribe(world.admin, subscription)
    service.status = 410
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} hello")
    assert await run_push(db, world.admin) == 0
    assert await db.scalar(select(PushSubscription.id)) is None


async def test_a_test_notification_reaches_one_device(world: World, service: PushService) -> None:
    subscription, private = device()
    created = await subscribe(world.editor, subscription)
    tested = await world.editor.client.post(
        f"/notifications/push/subscriptions/{created['id']}/test"
    )
    assert tested.json()["delivered"] is True
    data = json.loads(decrypt(service.requests[0].content, private, subscription["keys"]["auth"]))
    assert data["kind"] == "test"
    other = await world.admin.client.post(f"/notifications/push/subscriptions/{created['id']}/test")
    assert other.status_code == 404
