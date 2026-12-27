"""Push notifications from the installable web app (Web Push, ``syna.notifications.webpush``).

Push is optional: it is on when the operator set the application server keys
(``SYNA_VAPID_PUBLIC_KEY``, ``SYNA_VAPID_PRIVATE_KEY``, ``SYNA_VAPID_SUBJECT``;
``syna push keys`` makes a pair) or an instance admin turned it on
(``syna.notifications.channels``). The public key is in ``GET /api/v1/instance``
(``push_public_key``) for the browser to subscribe with.

The Syna app on a phone is a device like the others. Its push service is the relay of
``SYNA_PUSH_RELAY_URL`` (``relay/``), which hands the encrypted message to Apple or Google
and cannot open it.

* A subscription belongs to one person and one device. Its endpoint must be
  an https URL of a known push service: the services of the major browsers,
  the relay of the app, plus the hosts of ``SYNA_PUSH_SERVICE_HOSTS``. Another endpoint is refused
  when it is registered, and requests go through ``syna.net`` anyway, so they
  never reach a private address. The keys of a subscription are stored
  encrypted (``syna.crypto``).
* A notification is pushed in the background, only to people with no active
  connection to the app, outside their do-not-disturb hours and pause, and
  only while they can still read what it is about. The payload is small: who
  and where, the text only when the workspace and the person allow it (as for
  e-mail), the path to open, and a ``tag`` per place so that the device shows
  one notification per conversation or page (the ``Topic`` header does the same
  for messages still waiting at the push service). That header is different on every device:
  a push service cannot tell from it that two people are told of the same place.
* A subscription the push service reports as gone (404, 410) is removed. A
  failure never reaches the person who caused the notification.
* A device of the app receives nothing while the instance does not accept the app, or until an
  admin lets its notifications through the relay. The relay is asked with no lock held and for
  a few seconds at most; after it did not answer it is left alone for a minute, and what it
  could not take is tried again three times. Only its 410 says that a device is gone: that one
  waits for the app to open and give another address, and keeps its place in the list.
* Only a person at a browser or in the app registers a device, never an access token, and the
  device lives as long as that browser session: it is removed when the session
  ends (sign-out, password change, deactivation, ended by its person or an
  admin) and receives nothing once the session expired.
"""

import asyncio
import hmac
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from fastapi import status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import crypto, jobs, mail, net, permissions, realtime
from syna.auth.models import AppDevice, User, UserSession
from syna.auth.principal import Principal, principal_of_session
from syna.config import get_settings
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.notifications import channels, preferences, registry, service, webpush
from syna.notifications.email import headline
from syna.notifications.models import Notification, PushSubscription
from syna.workspaces import people

logger = logging.getLogger("syna.notifications")

PUSH_TASK = "notifications.push"
# Devices one person may register.
MAX_SUBSCRIPTIONS = 20
# Seconds a push service keeps a message for a device that is offline.
TTL = 4 * 3600
# The relay of the app answers at once or is in trouble: nobody waits for it.
RELAY_TIMEOUT = 5
# After it did not answer, seconds without trying it again.
RELAY_REST = 60
# When what it could not take is tried again: a burst, or a relay that starts again.
RETRIES = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
# In place of an address that no longer reaches a device of the app.
GONE = "gone:"
BODY_LENGTH = 180

# The push services of the major browsers. An entry starting with a dot is a suffix.
KNOWN_SERVICES = (
    "fcm.googleapis.com",  # Chrome, Edge, Opera and other Chromium browsers
    "updates.push.services.mozilla.com",  # Firefox
    "web.push.apple.com",  # Safari
    ".notify.windows.com",  # Edge on Windows (WNS)
)


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=80, max_length=100, pattern=r"^[A-Za-z0-9_-]+={0,2}$")
    auth: str = Field(min_length=16, max_length=32, pattern=r"^[A-Za-z0-9_-]+={0,2}$")


class SubscriptionCreate(BaseModel):
    """What ``PushSubscription.toJSON()`` gives in the browser, with a name for the device."""

    endpoint: str = Field(max_length=2048)
    keys: SubscriptionKeys
    label: str = Field(default="", max_length=80, description="For example: Firefox on a laptop.")
    replaces: uuid.UUID | None = Field(
        default=None,
        description="What this device was called, when it registers again with another "
        "address: the Syna app, or a browser that took a new key. It keeps that id. Not found "
        "when the person removed the device in the meantime.",
    )


class SubscriptionOut(BaseModel):
    id: uuid.UUID
    label: str
    service: str = Field(description="The host of the push service.")
    created_at: datetime
    last_used_at: datetime | None


class PushTestResult(BaseModel):
    delivered: bool
    detail: str


def _error(status_code: int, code: str, detail: str) -> ApiError:
    return ApiError(status_code, code, detail)


def known_service(host: str) -> bool:
    host = host.lower().rstrip(".")
    for entry in (*KNOWN_SERVICES, *get_settings().push_service_hosts):
        entry = entry.lower()
        if host == entry.lstrip(".") or (entry.startswith(".") and host.endswith(entry)):
            return True
    return False


def _known(endpoint: str) -> bool:
    """An https address of a known service, or one of the relay of the app. The operator chose
    the relay: as for any host, ``net`` lets it be without https only when they listed it."""
    if _to_app(endpoint):
        return True
    parts = urlsplit(endpoint)
    return parts.scheme == "https" and known_service(parts.hostname or "")


def _to_app(endpoint: str) -> bool:
    relay = channels.push_relay_url()
    return relay is not None and endpoint.startswith(f"{relay}/")


def _allowlist() -> net.Allowlist:
    """Operator-listed hosts are also allowed on a private network, like the other settings."""
    return net.Allowlist.parse(
        h for h in get_settings().push_service_hosts if not h.startswith(".")
    )


def subscription_out(row: PushSubscription) -> SubscriptionOut:
    return SubscriptionOut(
        id=row.id,
        label=row.label,
        service=urlsplit(row.endpoint).hostname or "",
        created_at=row.created_at,
        last_used_at=row.last_used_at,
    )


async def subscribe(
    session: AsyncSession, principal: Principal, payload: SubscriptionCreate
) -> PushSubscription:
    """Register a device for the person at this session, for as long as it lasts. The app has
    one device for each session: with another address it is still the same one."""
    permissions.ensure_browser_session(principal)
    user_id = principal.user_id
    if await channels.push_keys(session) is None:
        raise _error(
            status.HTTP_409_CONFLICT,
            "push.not_configured",
            "Push notifications are not set up on this instance",
        )
    try:
        net.check_url(payload.endpoint, allow=_allowlist())
        known = _known(payload.endpoint)
        if _to_app(payload.endpoint):
            known = await channels.app_relay(session) is not None
    except net.BlockedDestination:
        known = False
    if not known:
        raise _error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "push.unknown_service",
            "This address is not one of a known push service",
        )
    try:
        webpush.public_key(payload.keys.p256dh.rstrip("="))
        if len(webpush.b64decode(payload.keys.auth.rstrip("="))) != 16:
            raise ValueError
    except ValueError:
        raise _error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "push.invalid_keys",
            "The keys of this subscription are not valid",
        ) from None
    # Locked, so that the app registering twice at once does not become two devices.
    app = await session.scalar(
        select(AppDevice.session_id)
        .where(AppDevice.session_id == principal.session_id)
        .with_for_update()
    )
    own = None
    if app is not None:
        own = await session.scalar(
            select(PushSubscription).where(PushSubscription.session_id == app).limit(1)
        )
    elif payload.replaces is not None:
        # A browser with a new key has a new address: the old one is no device any more.
        own = await session.scalar(
            select(PushSubscription)
            .where(
                PushSubscription.id == payload.replaces,
                PushSubscription.user_id == user_id,
                PushSubscription.session_id.not_in(select(AppDevice.session_id)),
            )
            .with_for_update()
        )
    if payload.replaces is not None and (own is None or own.id != payload.replaces):
        raise _error(status.HTTP_404_NOT_FOUND, "push.not_found", "Device not found")
    count = await session.scalar(
        select(func.count()).where(
            PushSubscription.user_id == user_id, PushSubscription.endpoint != payload.endpoint
        )
    )
    if own is None and (count or 0) >= MAX_SUBSCRIPTIONS:
        raise _error(
            status.HTTP_409_CONFLICT,
            "push.too_many_devices",
            f"At most {MAX_SUBSCRIPTIONS} devices receive push notifications: remove one first",
        )
    values = {
        "user_id": user_id,
        "session_id": principal.session_id,
        "p256dh": crypto.encrypt(payload.keys.p256dh.rstrip("=")),
        "auth": crypto.encrypt(payload.keys.auth.rstrip("=")),
        "label": payload.label.strip(),
        "last_used_at": func.now(),
    }
    if own is not None:
        await session.execute(
            delete(PushSubscription).where(
                PushSubscription.endpoint == payload.endpoint, PushSubscription.id != own.id
            )
        )
        return await session.scalar(
            update(PushSubscription)
            .where(PushSubscription.id == own.id)
            .values(endpoint=payload.endpoint, **values)
            .returning(PushSubscription)
            .execution_options(populate_existing=True)
        )
    # A browser that registers again (or for another account) keeps one subscription.
    return await session.scalar(
        insert(PushSubscription)
        .values(endpoint=payload.endpoint, **values)
        .on_conflict_do_update(index_elements=[PushSubscription.endpoint], set_=values)
        .returning(PushSubscription)
    )


async def list_subscriptions(session: AsyncSession, user_id: uuid.UUID) -> list[SubscriptionOut]:
    rows = await session.scalars(
        select(PushSubscription)
        .where(PushSubscription.user_id == user_id)
        .order_by(PushSubscription.created_at, PushSubscription.id)
    )
    return [subscription_out(row) for row in rows]


async def get_own(
    session: AsyncSession, user_id: uuid.UUID, subscription_id: uuid.UUID
) -> PushSubscription:
    row = await session.scalar(
        select(PushSubscription).where(
            PushSubscription.id == subscription_id, PushSubscription.user_id == user_id
        )
    )
    if row is None:
        raise _error(status.HTTP_404_NOT_FOUND, "push.not_found", "Device not found")
    return row


# --- Sending -------------------------------------------------------------------------


def _client() -> Any:
    """The HTTP client of push requests: guarded, no redirects. Tests replace it."""
    return net.guarded_client(_allowlist(), timeout=10)


def _topic(auth: str, topic: str) -> str:
    """The mark of a place on one device, which only that device could work out as well."""
    digest = hmac.digest(webpush.b64decode(auth), topic.encode(), "sha256")
    # Up to 32 characters of the URL-safe alphabet.
    return webpush.b64encode(digest)[:32]


async def deliver(
    subscription: PushSubscription, data: dict[str, Any], keys: channels.PushKeys, *, topic: str
) -> tuple[int, int]:
    """Send one message to one device; returns the status of the push service, and the seconds
    it asks to wait before another."""
    if not _known(subscription.endpoint):
        return status.HTTP_410_GONE, 0
    auth = crypto.decrypt(subscription.auth)
    body = webpush.encrypt(
        # Not escaped: a push service takes a few kilobytes, and an escaped emoji is 12 bytes.
        json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode(),
        crypto.decrypt(subscription.p256dh),
        auth,
    )
    headers = {
        "Authorization": webpush.vapid_authorization(
            subscription.endpoint,
            keys.private,
            keys.public,
            channels.vapid_subject(),
        ),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(TTL),
        "Urgency": "normal",
        "Topic": _topic(auth, topic),
    }
    # The address is a capability: only its host may be in the log.
    with net.address_hidden():
        async with _client() as client:
            response = await client.post(subscription.endpoint, content=body, headers=headers)
    wait = response.headers.get("retry-after", "")
    return response.status_code, int(wait) if wait.isdecimal() and len(wait) < 6 else 0


async def _drop(session: AsyncSession, subscription: PushSubscription) -> None:
    """The address reaches nobody. A browser is forgotten; a device of the app stays without
    one until the app opens and gives another, or it would look as if the person removed it.
    One that gave another address in the meantime is left alone."""
    this = (
        PushSubscription.id == subscription.id,
        PushSubscription.endpoint == subscription.endpoint,
    )
    of_app = PushSubscription.session_id.in_(select(AppDevice.session_id))
    await session.execute(
        update(PushSubscription)
        .where(*this, of_app)
        .values(endpoint=f"{GONE}{subscription.id}")
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        delete(PushSubscription).where(*this).execution_options(synchronize_session=False)
    )


class Result(NamedTuple):
    delivered: bool
    # Seconds after which the relay may take it, when it is worth another try.
    again: int | None = None


class _Relay:
    """What this process knows of the relay: every device of the app depends on it."""

    rests_until = 0.0
    in_trouble = False

    def trouble(self, reason: str) -> None:
        if not self.in_trouble:
            logger.warning("The relay of the app is in trouble: %s", reason)
        self.in_trouble = True

    def well(self) -> None:
        if self.in_trouble:
            logger.warning("The relay of the app works again")
        self.in_trouble = False


_relay = _Relay()


async def _push_app(
    session: AsyncSession,
    subscription: PushSubscription,
    data: dict,
    keys: channels.PushKeys,
    topic: str,
) -> Result:
    """Like ``_push``, for a device of the app. Call it with no lock held."""
    if monotonic() < _relay.rests_until:
        return Result(False, 0)
    try:
        async with asyncio.timeout(RELAY_TIMEOUT):
            code, wait = await deliver(subscription, data, keys, topic=topic)
    except Exception as exc:  # the HTTP client raises its own errors
        code, wait = 0, 0
        reason = type(exc).__name__
    else:
        reason = f"it answered {code}"
    if 200 <= code < 300:
        _relay.well()
        await _used(session, subscription)
        return Result(True)
    if code == status.HTTP_410_GONE:
        await _drop(session, subscription)
        return Result(False)
    if code == status.HTTP_429_TOO_MANY_REQUESTS:
        return Result(False, wait)
    _relay.trouble(reason)
    if code == status.HTTP_502_BAD_GATEWAY:
        # Apple or Google: the other one may be well.
        return Result(False, wait)
    # A 404 too: the relay says 410 of an address, so this is not the relay.
    if code in (0, status.HTTP_404_NOT_FOUND) or code >= 500:
        _relay.rests_until = monotonic() + RELAY_REST
        return Result(False, wait)
    return Result(False)


async def _used(session: AsyncSession, subscription: PushSubscription) -> None:
    await session.execute(
        update(PushSubscription)
        .where(PushSubscription.id == subscription.id)
        .values(last_used_at=func.now())
    )


async def _push(
    session: AsyncSession,
    subscription: PushSubscription,
    data: dict,
    keys: channels.PushKeys,
    topic: str,
) -> bool:
    try:
        code, _ = await deliver(subscription, data, keys, topic=topic)
    except Exception as exc:  # the HTTP client raises its own errors
        # Not its words: they may have the address.
        host = urlsplit(subscription.endpoint).hostname
        logger.warning("Push to %s failed: %s", host, type(exc).__name__)
        return False
    if code in (status.HTTP_404_NOT_FOUND, status.HTTP_410_GONE):
        await _drop(session, subscription)
        return False
    if 200 <= code < 300:
        await _used(session, subscription)
        return True
    logger.warning("Push service answered %s", code)
    return False


async def schedule(session: AsyncSession, created: list[Notification]) -> None:
    """The delivery of ``syna.notifications.registry``: a push job per person."""
    # Due-date reminders reach the bell and the notification e-mail digest.
    created = [row for row in created if row.kind != "assigned_row_due"]
    if not created or await channels.push_keys(session) is None:
        return
    users = {row.user_id for row in created}
    with_devices = set(
        await session.scalars(
            select(PushSubscription.user_id)
            .join(UserSession, UserSession.id == PushSubscription.session_id)
            .where(
                PushSubscription.user_id.in_(users),
                UserSession.expires_at > func.now(),
                PushSubscription.endpoint.not_like(f"{GONE}%"),
            )
            .distinct()
        )
    )
    for user_id in sorted(with_devices, key=str):
        ids = [str(row.id) for row in created if row.user_id == user_id]
        await jobs.enqueue(session, PUSH_TASK, user_id=user_id, notification_ids=ids)


registry.add_delivery(schedule)


def _payload(
    notification: Notification,
    shown: registry.Rendered,
    actor: str | None,
    detail: str,
    language: str,
    unread: int | None,
) -> dict[str, Any]:
    title = headline(language, actor, notification.kind, shown.place, shown.count, shown.mentions)
    body = (shown.excerpt or "")[:BODY_LENGTH] if detail == "full" else ""
    return {
        "title": title[:120],
        "body": body,
        "path": shown.path,
        "tag": f"{notification.source_type}:{notification.source_id}",
        "kind": notification.kind,
        "notification_id": str(notification.id),
        "workspace_id": str(notification.workspace_id),
        # For the number on the icon of the app: null when no device of these is one.
        "unread": unread,
    }


async def send_push(
    user_id: uuid.UUID,
    notification_ids: list[uuid.UUID],
    subscription_id: uuid.UUID | None = None,
    attempt: int = 0,
) -> None:
    """The task: push what is still unread and readable to the devices of the person, or to
    the one that could not be reached before."""
    async with SessionLocal() as session:
        await _send(session, user_id, notification_ids, subscription_id, attempt)
        await session.commit()


async def _send(
    session: AsyncSession,
    user_id: uuid.UUID,
    notification_ids: list,
    subscription_id: uuid.UUID | None = None,
    attempt: int = 0,
) -> int:
    user = await session.get(User, user_id)
    chosen = await preferences.get_preferences(session, user_id)
    keys = await channels.push_keys(session)
    if (
        user is None
        or not user.is_active
        or not chosen.push_enabled
        or keys is None
        or preferences.held_until(chosen) is not None
        or (await realtime.presence_of(session, [user_id], by_hand=False))[user_id] == "online"
    ):
        return 0
    found = select(PushSubscription).where(
        PushSubscription.user_id == user_id, PushSubscription.endpoint.not_like(f"{GONE}%")
    )
    if subscription_id is not None:
        found = found.where(PushSubscription.id == subscription_id)
    if await channels.app_relay(session) is None:
        found = found.where(PushSubscription.session_id.not_in(select(AppDevice.session_id)))
    devices = list(await session.scalars(found))
    contexts: dict[bool, list[PushSubscription]] = {}
    for device in devices:
        principal = await principal_of_session(session, device.session_id)
        if principal is not None and principal.user_id == user_id:
            contexts.setdefault(principal.two_step_verified, []).append(device)
        elif principal is None:
            await session.delete(device)
    if not contexts:
        return 0

    query = (
        select(Notification)
        .where(
            Notification.id.in_([uuid.UUID(str(value)) for value in notification_ids]),
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .order_by(Notification.created_at, Notification.id)
    )
    if attempt:
        # What came meanwhile about the same place says more, and is on the phone already.
        newer = aliased(Notification)
        query = query.where(
            ~select(newer.id)
            .where(
                newer.user_id == user_id,
                newer.source_type == Notification.source_type,
                newer.source_id == Notification.source_id,
                newer.created_at > Notification.created_at,
            )
            .exists()
        )
    rows = list(await session.scalars(query))
    eligible_ids: set[uuid.UUID] = set()
    for verified in contexts:
        principal = Principal(user_id=user_id, two_step_verified=verified)
        shown = await service.render(session, principal, rows)
        eligible_ids.update(
            await service.recheck_delivery(session, user_id, rows, shown, principal)
        )
    if not eligible_ids:
        return 0
    # Take grant locks before notification locks, in the same order as email and withdrawals.
    rows = list(
        await session.scalars(
            query.where(Notification.id.in_(eligible_ids))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not rows:
        return 0
    names = await people.names(
        session, Principal(user_id=user_id, two_step_verified=True), [row.actor_id for row in rows]
    )
    language = mail.language_of(user.language)
    sent = 0
    to_app: list[tuple[PushSubscription, Notification, registry.Rendered, dict[str, Any]]] = []
    for verified, devices in contexts.items():
        principal = Principal(user_id=user_id, two_step_verified=verified)
        shown = await service.render(session, principal, rows)
        app = any(_to_app(device.endpoint) for device in devices)
        unread = (await service.counts(session, principal)).total if app else None
        # One message per place on each device, using the newest it is eligible to receive.
        latest = {(row.source_type, row.source_id): row for row in rows if row.id in shown}
        for row in latest.values():
            detail = await preferences.detail(session, chosen, row.workspace_id)
            data = _payload(row, shown[row.id], names.get(row.actor_id), detail, language, unread)
            for device in devices:
                current = await principal_of_session(session, device.session_id)
                if (
                    current is None
                    or current.user_id != user_id
                    or current.two_step_verified != verified
                ):
                    continue
                if _to_app(device.endpoint):
                    to_app.append((device, row, shown[row.id], data))
                else:
                    sent += await _push(session, device, data, keys, data["tag"])
    # The locks go before the relay is asked: one for all, it must not hold up what others do.
    await session.commit()
    for device, row, shown_before, data in to_app:
        # The devices before this one may have taken seconds, with nothing held.
        principal = await principal_of_session(session, device.session_id)
        if principal is None or principal.user_id != user_id:
            continue
        if (await service.render(session, principal, [row])).get(row.id) != shown_before:
            continue
        delivered, again = await _push_app(session, device, data, keys, data["tag"])
        sent += delivered
        if again is not None and attempt < len(RETRIES):
            await jobs.enqueue(
                session,
                PUSH_TASK,
                delay=max(RETRIES[attempt], timedelta(seconds=min(again, 900))),
                user_id=user_id,
                notification_ids=[data["notification_id"]],
                subscription_id=device.id,
                attempt=attempt + 1,
            )
        await session.commit()
    return sent


async def send_test(session: AsyncSession, subscription: PushSubscription) -> PushTestResult:
    """Push a test notification to one device, now."""
    keys = await channels.push_keys(session)
    off = _to_app(subscription.endpoint) and await channels.app_relay(session) is None
    if keys is None or off:
        raise _error(
            status.HTTP_409_CONFLICT,
            "push.not_configured",
            "Push notifications are not set up on this instance",
        )
    data = {
        "title": "Syna",
        "body": "Notifications reach this device.",
        "path": "/",
        "tag": "test",
        "kind": "test",
        "sent_at": datetime.now(UTC).isoformat(),
    }
    if _to_app(subscription.endpoint):
        delivered = (await _push_app(session, subscription, data, keys, "test")).delivered
    else:
        delivered = await _push(session, subscription, data, keys, "test")
    return PushTestResult(
        delivered=delivered,
        detail="Sent to the push service" if delivered else "The push service did not accept it",
    )
