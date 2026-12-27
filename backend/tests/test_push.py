"""Push notifications: the Web Push protocol, subscriptions, and what is sent to whom."""

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli
from syna.auth.models import SessionMethod, UserSession
from syna.auth.service import create_session
from syna.config import get_settings
from syna.db import SessionLocal
from syna.notifications import push, webpush
from syna.notifications.models import Notification, PushSubscription
from syna.realtime.models import RealtimeConnection
from syna.workspaces.models import Workspace, WorkspaceMember

from .conftest import (
    PASSWORD,
    SESSION_COOKIE,
    Actor,
    Api,
    World,
    app_tokens,
    bearer,
    wait_until_blocked,
)
from .messaging import add_member, create_channel, join, mention, open_direct, post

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
        self.headers: dict[str, str] = {}
        # What happens at the relay of the app, when it is not like the others.
        self.relay: Callable[[], Awaitable[httpx.Response]] | None = None

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.relay is not None and str(request.url).startswith(RELAY):
            return await self.relay()
        return httpx.Response(self.status, headers=self.headers)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> PushService:
    public, private = webpush.generate_keys()
    settings = get_settings()
    monkeypatch.setattr(settings, "vapid_public_key", public)
    monkeypatch.setattr(settings, "vapid_private_key", type(settings.secret_key)(private))
    monkeypatch.setattr(settings, "vapid_subject", "mailto:ops@corp-mail.org")
    fake = PushService()
    monkeypatch.setattr(push, "_relay", push._Relay())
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
    assert request.headers["ttl"] == str(4 * 3600)
    data = json.loads(decrypt(request.content, private, subscription["keys"]["auth"]))
    assert data["title"] == "Editor mentioned you in #launch"
    assert data["body"] == ""
    assert data["tag"] == f"conversation:{channel['id']}"
    assert "May 4" not in json.dumps(data)


async def test_push_skips_a_notification_withdrawn_after_the_access_check(
    db: AsyncSession, world: World, service: PushService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.notifications import service as notifications
    from syna.pages import dependencies

    from .test_pages import create
    from .test_private_pages import change

    author, reader = world.owner, world.admin
    channel = await create_channel(author, world.general, "launch")
    await join(reader, channel)
    subscription, _ = device()
    await subscribe(reader, subscription)
    await reader.client.patch("/notifications/settings", json={"message_text": "full"})
    source = await create(author, world.general, "Release plan")
    message = await post(author, channel, f"{mention(reader)} The launch is in May")
    await dependencies.record(
        db, uuid.UUID(world.acme), "message", uuid.UUID(message["id"]), [uuid.UUID(source["id"])]
    )
    await db.commit()
    original = notifications.recheck_delivery
    checked = False

    async def withdraw_after_check(*args):
        nonlocal checked
        shown = await original(*args)
        assert any("The launch is in May" in item.excerpt for item in shown.values())
        checked = True
        await change(author, source, "author")
        return shown

    monkeypatch.setattr(notifications, "recheck_delivery", withdraw_after_check)
    assert await run_push(db, reader) == 0
    assert checked
    assert not await db.scalar(select(Notification.id).where(Notification.user_id == reader.id))
    assert service.requests == []


async def test_merged_thread_push_uses_the_subscription_session(api, db, world, service):
    studio_id = (await api.create_workspace(world.owner, "Studio"))["id"]
    await api.add(world.owner, studio_id, world.editor)
    acme = await open_direct(world.owner, world.acme, world.editor)
    studio = await open_direct(world.owner, studio_id, world.editor)
    workspace = await db.get_one(Workspace, uuid.UUID(studio_id))
    workspace.settings = {**workspace.settings, "require_two_step": True}
    sso = api.client()
    sso.cookies.set(
        SESSION_COOKIE, await create_session(db, world.editor.id, method=SessionMethod.OIDC)
    )
    await db.commit()
    sso_actor = Actor(sso, world.editor.id, world.editor.email)
    assert (
        await sso.patch(f"/conversations/{studio['id']}/preferences", json={"muted": True})
    ).is_success
    password_device, _ = device()
    sso_device, _ = device()
    await subscribe(world.editor, password_device)
    await subscribe(sso_actor, sso_device)

    await post(world.owner, acme, "Only the password session has notifications on")
    assert await run_push(db, world.editor) == 1
    assert [str(request.url) for request in service.requests] == [password_device["endpoint"]]


async def test_push_waits_for_email_to_release_the_unread_notification(
    db: AsyncSession, world: World, service: PushService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.notifications import email

    sending_email, release_email = asyncio.Event(), asyncio.Event()

    async def pause_email(message):
        sending_email.set()
        await release_email.wait()

    monkeypatch.setattr(email.mail, "configured", lambda: True)
    monkeypatch.setattr(email.mail, "deliverable", lambda _: True)
    monkeypatch.setattr(email.mail, "send", pause_email)
    author, reader = world.editor, world.admin
    subscription, _ = device()
    await subscribe(reader, subscription)
    channel = await create_channel(author, world.general, "launch")
    await join(reader, channel)
    await post(author, channel, f"{mention(reader)} Release tonight")
    await db.execute(
        update(Notification)
        .where(Notification.user_id == reader.id)
        .values(created_at=Notification.created_at - timedelta(days=1))
    )
    await db.commit()

    email_task = asyncio.create_task(
        email.send_email(reader.id, "conversation", uuid.UUID(channel["id"]))
    )
    try:
        await asyncio.wait_for(sending_email.wait(), timeout=5)
        push_task = asyncio.create_task(run_push(db, reader))
        await wait_until_blocked(push_task)
        waiting = not push_task.done()
        assert service.requests == []
    finally:
        release_email.set()
        await email_task
    assert await push_task == 1
    assert waiting
    [request] = service.requests
    assert str(request.url) == subscription["endpoint"]
    row = await db.scalar(select(Notification).where(Notification.user_id == reader.id))
    assert row.emailed_at is not None
    assert row.read_at is None


async def test_a_push_comes_in_the_language_of_the_person(
    db: AsyncSession, world: World, service: PushService
) -> None:
    subscription, private = device()
    await subscribe(world.admin, subscription)
    await world.admin.client.patch("/auth/me", json={"language": "it"})
    channel = await create_channel(world.editor, world.general, "lancio")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} ci sei?")
    assert await run_push(db, world.admin) == 1
    [request] = service.requests
    data = json.loads(decrypt(request.content, private, subscription["keys"]["auth"]))
    assert data["title"] == "Editor ti ha menzionato in #lancio"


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


async def _member(db: AsyncSession, world: World, actor: Actor, **values) -> None:
    member = (WorkspaceMember.workspace_id == uuid.UUID(world.acme)) & (
        WorkspaceMember.user_id == actor.id
    )
    await db.execute(update(WorkspaceMember).where(member).values(**values))
    await db.commit()


@pytest.mark.parametrize("app", [False, True])
@pytest.mark.parametrize("how", ["removed", "suspended", "over", "level", "project", "signed out"])
async def test_who_reads_a_page_no_more_is_not_told_of_it_on_any_device(
    api: Api, db: AsyncSession, world: World, service: PushService, how: str, app: bool
) -> None:
    """Told before, delivered after: whatever took the page away, nothing leaves."""
    from .test_comments import text as words
    from .test_pages import create

    reader = world.viewer
    if app:
        await turn_push(world.owner, True)
        tokens = await app_tokens(reader.client)
        client = api.client(headers=bearer(tokens["access_token"]))
        reader = Actor(client, reader.id, reader.email)
    subscription, private = phone() if app else device()
    await subscribe(reader, subscription)
    await reader.client.patch("/notifications/settings", json={"message_text": "full"})
    page = await create(world.owner, world.general, "Release plan", level_rank=0)
    thread = {"target_type": "page", "target_id": page["id"]}
    body = [{"type": "userMention", "attrs": {"userId": str(reader.id)}}, *words("in May")]
    made = await world.owner.client.post("/comment-threads", json={**thread, "body": body})
    assert made.status_code == 201, made.text
    assert await run_push(db, reader) == 1
    told = decrypt(service.requests.pop().content, private, subscription["keys"]["auth"]).decode()
    assert "Release plan" in told
    assert "in May" in told

    owner, member = world.owner.client, f"/workspaces/{world.acme}/members/{reader.id}"
    match how:
        case "removed":
            done = await owner.delete(member)
        case "suspended":
            done = await owner.patch(member, json={"status": "suspended"})
        case "over":
            # The last day went by, and no job noticed.
            await _member(db, world, reader, valid_until=datetime.now(UTC) - timedelta(minutes=1))
            done = None
        case "level":
            done = await owner.put(
                f"/pages/{page['id']}/level", json={"level_rank": 10, "confirm_lowering": True}
            )
        case "project":
            done = await owner.patch(member, json={"all_projects": False, "projects": []})
        case "signed out":
            if app:
                refresh = {"refresh_token": tokens["refresh_token"]}
                done = await api.client().post("/auth/app/sign-out", json=refresh)
            else:
                done = await reader.client.post("/auth/logout")
    assert done is None or done.is_success, done.text
    assert await run_push(db, reader) == 0
    assert service.requests == []


async def test_what_is_closed_between_two_devices_does_not_reach_the_second(
    api: Api, db: AsyncSession, world: World, service: PushService, phoned: tuple[Actor, dict]
) -> None:
    """The relay is asked with nothing held, and may take seconds for each device."""
    second = Actor(await api.app(world.admin, "Tablet"), world.admin.id, world.admin.email)
    await subscribe(second, phone()[0])

    async def closes() -> httpx.Response:
        async with SessionLocal() as other:
            await _member(other, world, world.admin, status="suspended")
        return httpx.Response(201)

    service.relay = closes
    assert await run_push(db, world.admin) == 1
    assert len(service.requests) == 1
    # As they were, for what is checked at the end of every test.
    await _member(db, world, world.admin, status="active")


async def test_paused_notifications_are_recorded_but_not_pushed(
    db: AsyncSession, world: World, service: PushService
) -> None:
    subscription, _ = device()
    await subscribe(world.admin, subscription)
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    until = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    await world.admin.client.patch("/notifications/settings", json={"paused_until": until})
    await post(world.editor, channel, f"{mention(world.admin)} while you rest")

    assert await run_push(db, world.admin) == 0
    assert (await world.admin.client.get("/notifications/counts")).json()["total"] == 1
    assert service.requests == []
    # Resumed by hand: what comes next is pushed again.
    await world.admin.client.patch("/notifications/settings", json={"paused_until": None})
    assert await run_push(db, world.admin) == 1


async def test_away_by_hand_in_the_app_still_gets_no_push(
    db: AsyncSession, world: World, service: PushService
) -> None:
    subscription, _ = device()
    await subscribe(world.admin, subscription)
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.admin.id, active=True))
    await db.commit()
    await world.admin.client.put("/auth/me/away", json={"away": True})
    await post(world.editor, channel, f"{mention(world.admin)} you are here anyway")
    # Shown as away to others, the person is still in the app: it is there for them.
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


# --- Credentials ----------------------------------------------------------------------


async def test_a_token_never_registers_a_device_nor_turns_text_on(
    api: Api, world: World, service: PushService
) -> None:
    # Without the conversations option or with it: a device receives what a person is told.
    client, _ = await api.token(world.editor, include_conversations=True)
    subscription, _ = device()
    response = await client.post("/notifications/push/subscriptions", json=subscription)
    assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")
    for change in ({"push_enabled": True}, {"message_text": "full"}):
        refused = await client.patch("/notifications/settings", json=change)
        assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")
    # The other settings stay open to a read-write token.
    allowed = await client.patch("/notifications/settings", json={"email_delay_minutes": 30})
    assert allowed.status_code == 200, allowed.text
    assert (await world.editor.client.get("/notifications/push/subscriptions")).json() == []


async def signed_in(api: Api, actor: Actor) -> Actor:
    """Another browser session of the same person."""
    client = api.client()
    response = await client.post("/auth/login", json={"email": actor.email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return Actor(client, actor.id, actor.email)


async def devices_of(db: AsyncSession, actor: Actor) -> set[str]:
    rows = await db.scalars(
        select(PushSubscription.endpoint).where(PushSubscription.user_id == actor.id)
    )
    endpoints = set(rows)
    await db.rollback()
    return endpoints


async def test_a_device_goes_when_the_session_that_registered_it_ends(
    api: Api, db: AsyncSession, world: World, service: PushService
) -> None:
    from .test_two_step import enrol

    async def registered(actor: Actor) -> str:
        subscription, _ = device()
        await subscribe(actor, subscription)
        return subscription["endpoint"]

    kept = await registered(world.editor)
    # Signing out.
    browser = await signed_in(api, world.editor)
    gone = await registered(browser)
    assert (await browser.client.post("/auth/logout")).status_code == 204
    assert await devices_of(db, world.editor) == {kept}
    # Ending one session, then all the others.
    browser = await signed_in(api, world.editor)
    gone = await registered(browser)
    sessions = (await world.editor.client.get("/auth/sessions")).json()
    [other] = [row["id"] for row in sessions if not row["current"]]
    assert (await world.editor.client.delete(f"/auth/sessions/{other}")).status_code == 204
    browser = await signed_in(api, world.editor)
    gone = await registered(browser)
    assert (await world.editor.client.delete("/auth/sessions")).status_code == 204
    assert await devices_of(db, world.editor) == {kept}
    # Changing the password ends the other sessions.
    browser = await signed_in(api, world.editor)
    gone = await registered(browser)
    changed = await world.editor.client.post(
        "/auth/me/password",
        json={"current_password": PASSWORD, "new_password": "another-long-password"},
    )
    assert changed.status_code == 204, changed.text
    assert await devices_of(db, world.editor) == {kept}
    assert gone not in await devices_of(db, world.editor)

    # An instance admin turning off a person's two-step verification ends their sessions.
    await enrol(world.viewer)
    await registered(world.viewer)
    reset = await world.owner.client.post(
        f"/instance/users/{world.viewer.id}/two-step/reset", json={"password": PASSWORD}
    )
    assert reset.status_code == 204, reset.text
    assert await devices_of(db, world.viewer) == set()
    # Deactivating an account.
    await registered(world.admin)
    deactivated = await world.owner.client.patch(
        f"/instance/users/{world.admin.id}", json={"is_active": False}
    )
    assert deactivated.status_code == 200, deactivated.text
    assert await devices_of(db, world.admin) == set()


async def test_a_device_of_an_expired_session_receives_nothing_and_goes(
    db: AsyncSession, world: World, service: PushService
) -> None:
    subscription, _ = device()
    await subscribe(world.admin, subscription)
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} hello")
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.admin.id)
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()
    assert await run_push(db, world.admin) == 0
    assert service.requests == []
    assert await devices_of(db, world.admin) == set()


# --- The Syna app ---------------------------------------------------------------------

RELAY = "https://push.usesyna.com"


def phone(address: str = f"{RELAY}/v1/sealed") -> tuple[dict, str]:
    subscription, private = device()
    return {**subscription, "endpoint": f"{address}{uuid.uuid4()}", "label": "iPhone"}, private


async def turn_push(admin: Actor, on: bool) -> None:
    changes = {"push_enabled": on, "app_push_enabled": on}
    changed = await admin.client.patch("/instance/settings", json=changes)
    assert (changed.status_code, changed.json()["push_enabled"]) == (200, on)


@pytest.fixture
def without_keys(service: PushService, monkeypatch: pytest.MonkeyPatch) -> PushService:
    monkeypatch.setattr(get_settings(), "vapid_public_key", None)
    monkeypatch.setattr(get_settings(), "vapid_private_key", None)
    return service


async def test_turning_push_on_makes_the_keys_once_and_keeps_the_private_one_encrypted(
    db: AsyncSession, world: World, without_keys: PushService
) -> None:
    from syna.instance.settings import get_value
    from syna.notifications.channels import PUSH_KEYS, push_keys

    async def public() -> str | None:
        instance = (await world.editor.client.get("/instance")).json()
        assert ("push_notifications" in instance["capabilities"]) is bool(
            instance["push_public_key"]
        )
        return instance["push_public_key"]

    refused = await world.editor.client.patch("/instance/settings", json={"push_enabled": True})
    assert (refused.status_code, await public()) == (403, None)
    await turn_push(world.owner, True)
    made = await public()
    keys = await push_keys(db)
    assert keys is not None
    assert keys.public == made
    assert webpush.private_key(keys.private).public_key() == webpush.public_key(keys.public)
    assert keys.private not in json.dumps(await get_value(db, PUSH_KEYS))
    assert keys.private not in repr(keys)
    settings = (await world.owner.client.get("/instance/settings")).json()
    assert "push_keys" not in settings
    # Off and on again, the devices that subscribed with them still work.
    await turn_push(world.owner, False)
    assert await public() is None
    await turn_push(world.owner, True)
    assert await public() == made


async def test_an_admin_turns_off_push_that_the_configuration_has_keys_for(
    db: AsyncSession, world: World, service: PushService
) -> None:
    from syna.instance.settings import get_value
    from syna.notifications.channels import PUSH_KEYS

    await subscribe(world.admin, device()[0])
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} hello")
    await turn_push(world.owner, False)
    assert await run_push(db, world.admin) == 0
    await turn_push(world.owner, True)
    assert await get_value(db, PUSH_KEYS) is None
    assert await run_push(db, world.admin) == 1


async def test_the_app_subscribes_with_its_own_session_and_loses_it_with_it(
    api: Api, db: AsyncSession, world: World, without_keys: PushService
) -> None:
    await turn_push(world.owner, True)
    app = Actor(await api.app(world.admin), world.admin.id, world.admin.email)
    instance = (await app.client.get("/instance")).json()
    assert instance["push_relay_url"] == RELAY
    subscription, private = phone()
    created = await subscribe(app, subscription)
    assert created["service"] == "push.usesyna.com"
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} hello")
    assert await run_push(db, world.admin) == 1
    [request] = without_keys.requests
    assert request.headers["authorization"].endswith(f"k={instance['push_public_key']}")
    data = json.loads(decrypt(request.content, private, subscription["keys"]["auth"]))
    assert data["unread"] == 1
    assert data["path"].startswith("/")

    # While the app is not allowed, the device is not reached; allowed again, it is.
    allowed = {"app_enabled": False}
    assert (await world.owner.client.patch("/instance/settings", json=allowed)).is_success
    assert (await world.owner.client.get("/instance")).json()["push_relay_url"] is None
    assert await run_push(db, world.admin) == 0
    # Nor by a test, from here or from another device.
    test = f"/notifications/push/subscriptions/{created['id']}/test"
    assert (await world.admin.client.post(test)).json()["code"] == "push.not_configured"
    assert len(without_keys.requests) == 1
    allowed = {"app_enabled": True}
    assert (await world.owner.client.patch("/instance/settings", json=allowed)).is_success
    assert await run_push(db, world.admin) == 1

    # Signed out from the browser, as when the phone is lost.
    sessions = (await world.admin.client.get("/auth/sessions")).json()
    [own] = [row["id"] for row in sessions if row["app"]]
    assert (await world.admin.client.delete(f"/auth/sessions/{own}")).status_code == 204
    assert await devices_of(db, world.admin) == set()
    assert await run_push(db, world.admin) == 0


async def test_the_app_is_off_until_turned_on_also_where_browsers_have_the_keys(
    world: World, service: PushService
) -> None:
    instance = (await world.admin.client.get("/instance")).json()
    assert instance["push_public_key"]
    assert instance["push_relay_url"] is None
    await subscribe(world.admin, device()[0])
    refused = await world.admin.client.post("/notifications/push/subscriptions", json=phone()[0])
    assert refused.json()["code"] == "push.unknown_service"
    on = {"app_push_enabled": True}
    assert (await world.owner.client.patch("/instance/settings", json=on)).is_success
    assert (await world.admin.client.get("/instance")).json()["push_relay_url"] == RELAY


async def test_only_addresses_of_the_relay_in_use_are_accepted(
    db: AsyncSession, world: World, service: PushService, monkeypatch: pytest.MonkeyPatch
) -> None:
    await turn_push(world.owner, True)

    async def answer(endpoint: str) -> int:
        response = await world.admin.client.post(
            "/notifications/push/subscriptions", json={**phone()[0], "endpoint": endpoint}
        )
        return response.status_code

    assert await answer(f"{RELAY}.evil.net/v1/x") == 422
    assert await answer("http://push.usesyna.com/v1/x") == 422
    assert await answer(f"{RELAY}/v1/x") == 201
    # A relay on the private network only when the operator listed it.
    monkeypatch.setattr(get_settings(), "push_relay_url", "http://localhost:8787/")
    assert await answer("http://localhost:8787/v1/x") == 422
    monkeypatch.setattr(get_settings(), "push_service_hosts", ["localhost"])
    assert await answer("http://localhost:8787/v1/x") == 201
    assert await answer("http://localhost:9999/v1/x") == 422
    # Turned off: what was registered is not called any more, and goes.
    monkeypatch.setattr(get_settings(), "push_relay_url", "")
    assert (await world.admin.client.get("/instance")).json()["push_relay_url"] is None
    assert await answer(f"{RELAY}/v1/y") == 422
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} hello")
    assert await run_push(db, world.admin) == 0
    assert service.requests == []
    assert await devices_of(db, world.admin) == set()


async def test_the_mark_of_a_place_differs_on_every_device(
    db: AsyncSession, world: World, service: PushService
) -> None:
    await turn_push(world.owner, True)
    channel = await create_channel(world.editor, world.general, "launch")
    for person in (world.admin, world.owner):
        await subscribe(person, phone()[0])
        await join(person, channel)
    for words in ("one", "two"):
        await post(world.editor, channel, f"{mention(world.admin)} {mention(world.owner)} {words}")
        for person in (world.admin, world.owner):
            assert await run_push(db, person) == 1
    marks = [request.headers["topic"] for request in service.requests]
    assert marks[0] == marks[2] != marks[1] == marks[3]


@pytest.fixture
async def phoned(
    api: Api, db: AsyncSession, world: World, service: PushService
) -> tuple[Actor, dict]:
    """The admin with the app on a phone, and a message that mentions them."""
    await turn_push(world.owner, True)
    app = Actor(await api.app(world.admin), world.admin.id, world.admin.email)
    created = await subscribe(app, phone()[0])
    channel = await create_channel(world.editor, world.general, "launch")
    await join(world.admin, channel)
    await post(world.editor, channel, f"{mention(world.admin)} hello")
    # What the message itself scheduled is not looked at here.
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()
    return app, created


async def waiting_jobs(db: AsyncSession) -> list[tuple[dict, float]]:
    rows = await db.execute(
        text(
            "SELECT args, extract(epoch FROM scheduled_at - now())::float FROM procrastinate_jobs "
            "WHERE task_name = :task AND status = 'todo' ORDER BY id"
        ),
        {"task": push.PUSH_TASK},
    )
    found = [(args, wait) for args, wait in rows]
    await db.rollback()
    return found


async def test_the_app_with_another_address_is_the_same_device(
    db: AsyncSession, world: World, service: PushService, phoned: tuple[Actor, dict]
) -> None:
    app, created = phoned
    for _ in range(push.MAX_SUBSCRIPTIONS - 1):
        await subscribe(world.admin, device()[0])
    # Also when the person has as many devices as they may.
    moved = phone()[0]
    again = await subscribe(app, {**moved, "replaces": created["id"]})
    assert again["id"] == created["id"]
    # An app that lost the answer to the first time does not become another device either.
    moved = phone()[0]
    assert (await subscribe(app, moved))["id"] == created["id"]
    addresses = await devices_of(db, world.admin)
    assert [a for a in addresses if a.startswith(RELAY)] == [moved["endpoint"]]


async def test_a_browser_with_a_new_key_is_the_same_device(
    db: AsyncSession, world: World, service: PushService, phoned: tuple[Actor, dict]
) -> None:
    _, on_phone = phoned
    created = await subscribe(world.admin, device()[0])
    for _ in range(push.MAX_SUBSCRIPTIONS - 2):
        await subscribe(world.admin, device()[0])
    moved = device()[0]
    url = "/notifications/push/subscriptions"
    assert (await world.admin.client.post(url, json=moved)).status_code == 409
    # Neither the browser of somebody else nor the app of theirs.
    theirs = await subscribe(world.editor, device()[0])
    for other in (theirs, on_phone):
        refused = await world.admin.client.post(url, json={**moved, "replaces": other["id"]})
        assert (refused.status_code, refused.json()["code"]) == (404, "push.not_found")
    again = await subscribe(world.admin, {**moved, "replaces": created["id"]})
    assert again["id"] == created["id"]
    addresses = await devices_of(db, world.admin)
    assert len(addresses) == push.MAX_SUBSCRIPTIONS
    assert moved["endpoint"] in addresses


async def test_unread_is_counted_only_for_the_app(
    db: AsyncSession,
    world: World,
    service: PushService,
    phoned: tuple[Actor, dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, created = phoned
    counted, count = [], push.service.counts

    async def counts(*args, **kwargs):
        counted.append(args)
        return await count(*args, **kwargs)

    monkeypatch.setattr(push.service, "counts", counts)
    assert await run_push(db, world.admin) == 1
    assert len(counted) == 1
    url = f"/notifications/push/subscriptions/{created['id']}"
    assert (await world.admin.client.delete(url)).status_code == 204
    await subscribe(world.admin, device()[0])
    assert await run_push(db, world.admin) == 1
    assert len(counted) == 1


async def test_a_device_the_person_removed_does_not_come_back_by_itself(
    db: AsyncSession, world: World, service: PushService, phoned: tuple[Actor, dict]
) -> None:
    app, created = phoned
    url = f"/notifications/push/subscriptions/{created['id']}"
    assert (await world.admin.client.delete(url)).status_code == 204
    refused = await app.client.post(
        "/notifications/push/subscriptions", json={**phone()[0], "replaces": created["id"]}
    )
    assert (refused.status_code, refused.json()["code"]) == (404, "push.not_found")
    assert await devices_of(db, world.admin) == set()
    # Turned on again on the phone, it does.
    await subscribe(app, phone()[0])


async def test_a_dead_address_waits_for_the_app_to_give_another(
    db: AsyncSession, world: World, service: PushService, phoned: tuple[Actor, dict]
) -> None:
    app, created = phoned
    service.status = 410
    assert await run_push(db, world.admin) == 0
    assert await run_push(db, world.admin) == 0
    assert len(service.requests) == 1
    [listed] = (await world.admin.client.get("/notifications/push/subscriptions")).json()
    assert listed["id"] == created["id"]
    service.status = 201
    await subscribe(app, {**phone()[0], "replaces": created["id"]})
    assert await run_push(db, world.admin) == 1
    assert await waiting_jobs(db) == []


async def test_a_relay_that_is_not_there_drops_nothing_and_is_left_alone(
    db: AsyncSession,
    world: World,
    service: PushService,
    phoned: tuple[Actor, dict],
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = await devices_of(db, world.admin)
    service.status = 404
    assert await run_push(db, world.admin) == 0
    assert await run_push(db, world.admin) == 0
    assert len(service.requests) == 1
    assert await devices_of(db, world.admin) == before
    push._relay.rests_until = 0
    assert await run_push(db, world.admin) == 0
    service.status = 201
    push._relay.rests_until = 0
    assert await run_push(db, world.admin) == 1
    told = [r.getMessage() for r in caplog.records if r.name == "syna.notifications"]
    assert told == [
        "The relay of the app is in trouble: it answered 404",
        "The relay of the app works again",
    ]


async def test_a_relay_that_never_answers_holds_nobody(
    api: Api,
    db: AsyncSession,
    world: World,
    service: PushService,
    phoned: tuple[Actor, dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("Tablet", "Other phone"):
        other = Actor(await api.app(world.admin, name), world.admin.id, world.admin.email)
        await subscribe(other, phone()[0])
    await subscribe(world.admin, device()[0])
    asked = asyncio.Event()

    async def silence() -> httpx.Response:
        asked.set()
        await asyncio.Event().wait()
        raise AssertionError

    service.relay = silence
    monkeypatch.setattr(push, "RELAY_TIMEOUT", 2)
    sending = asyncio.create_task(run_push(db, world.admin))
    await asyncio.wait_for(asked.wait(), 5)
    # Meanwhile the notification can be read: nothing of it is locked.
    read = world.admin.client.post("/notifications/read", json={})
    done = await asyncio.wait_for(read, 1.5)
    assert done.is_success, done.text
    assert not sending.done()
    # The browser had it, and of three devices of the app one was waited for.
    assert await asyncio.wait_for(sending, 5) == 1
    assert len(service.requests) == 2


@pytest.mark.parametrize("status", [429, 502])
async def test_what_the_relay_could_not_take_is_tried_again_and_not_for_ever(
    db: AsyncSession,
    world: World,
    service: PushService,
    phoned: tuple[Actor, dict],
    status: int,
) -> None:
    _, created = phoned
    await subscribe(world.admin, device()[0])
    service.relay = lambda: asyncio.sleep(0, httpx.Response(status, headers={"retry-after": "120"}))
    assert await run_push(db, world.admin) == 1
    waits = []
    for attempt in (1, 2, 3):
        [(args, wait)] = await waiting_jobs(db)
        assert (args["subscription_id"], args["attempt"]) == (created["id"], attempt)
        waits.append(round(wait / 60))
        await db.execute(text("DELETE FROM procrastinate_jobs"))
        await db.commit()
        await push.send_push(world.admin.id, args["notification_ids"], created["id"], attempt)
    # At least what the relay asked, then longer.
    assert waits == [2, 5, 15]
    assert await waiting_jobs(db) == []
    # The browser had it once.
    assert len([r for r in service.requests if str(r.url).startswith(RELAY)]) == 4
    assert len(service.requests) == 5


async def test_a_second_try_says_nothing_of_what_was_read_or_is_no_longer_the_last(
    db: AsyncSession, world: World, service: PushService, phoned: tuple[Actor, dict]
) -> None:
    _, created = phoned
    [first] = await db.scalars(
        select(Notification.id).where(Notification.user_id == world.admin.id)
    )
    row = await db.get_one(Notification, first)
    channel = {"id": str(row.source_id)}
    await db.rollback()
    await post(world.editor, channel, f"{mention(world.admin)} and another")
    await push.send_push(world.admin.id, [first], uuid.UUID(created["id"]), 1)
    assert service.requests == []
    await world.admin.client.post("/notifications/read", json={})
    ids = list(await db.scalars(select(Notification.id)))
    await db.rollback()
    await push.send_push(world.admin.id, ids, uuid.UUID(created["id"]), 1)
    assert service.requests == []


async def test_the_log_never_has_the_address_of_a_device(
    db: AsyncSession,
    world: World,
    service: PushService,
    phoned: tuple[Actor, dict],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level("DEBUG")
    await subscribe(world.admin, device()[0])
    assert await run_push(db, world.admin) == 2
    answer = service.handler

    async def fail(request: httpx.Request) -> httpx.Response:
        await answer(request)
        raise httpx.ConnectError(f"no route to {request.url}")

    monkeypatch.setattr(service, "handler", fail)
    assert await run_push(db, world.admin) == 0
    addresses = [str(request.url) for request in service.requests]
    assert len(addresses) == 4
    for address in addresses:
        assert address.split("/", 3)[3] not in caplog.text
