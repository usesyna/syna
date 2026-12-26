"""Push notifications from the installable web app (Web Push, ``syna.notifications.webpush``).

Push is optional: it is on when the operator set the application server keys
(``SYNA_VAPID_PUBLIC_KEY``, ``SYNA_VAPID_PRIVATE_KEY``, ``SYNA_VAPID_SUBJECT``;
``syna push keys`` makes a pair). The public key is in ``GET /api/v1/instance``
(``push_public_key``) for the browser to subscribe with.

* A subscription belongs to one person and one device. Its endpoint must be
  an https URL of a known push service: the services of the major browsers,
  plus the hosts of ``SYNA_PUSH_SERVICE_HOSTS``. Another endpoint is refused
  when it is registered, and requests go through ``syna.net`` anyway, so they
  never reach a private address. The keys of a subscription are stored
  encrypted (``syna.crypto``).
* A notification is pushed in the background, only to people with no active
  connection to the app, outside their do-not-disturb hours and pause, and
  only while they can still read what it is about. The payload is small: who
  and where, the text only when the workspace and the person allow it (as for
  e-mail), the path to open, and a ``tag`` per place so that the device shows
  one notification per conversation or page (the ``Topic`` header does the same
  for messages still waiting at the push service).
* A subscription the push service reports as gone (404, 410) is removed. A
  failure never reaches the person who caused the notification.
* Only a person at a browser registers a device, never an access token, and the
  device lives as long as that browser session: it is removed when the session
  ends (sign-out, password change, deactivation, ended by its person or an
  admin) and receives nothing once the session expired.
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit

from fastapi import status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, jobs, mail, net, permissions, realtime
from syna.auth.models import User, UserSession
from syna.auth.principal import Principal, principal_of_session
from syna.config import get_settings
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.notifications import channels, preferences, registry, service, webpush
from syna.notifications.email import headline
from syna.notifications.models import Notification, PushSubscription

logger = logging.getLogger("syna.notifications")

PUSH_TASK = "notifications.push"
# Devices one person may register.
MAX_SUBSCRIPTIONS = 20
# Seconds a push service keeps a message for a device that is offline.
TTL = 24 * 3600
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
    """Register a device for the person at this browser session, for as long as it lasts."""
    permissions.ensure_browser_session(principal)
    user_id = principal.user_id
    if not channels.push_available():
        raise _error(
            status.HTTP_409_CONFLICT,
            "push.not_configured",
            "Push notifications are not set up on this instance",
        )
    parts = urlsplit(payload.endpoint)
    try:
        host = net.check_url(payload.endpoint, allow=_allowlist())
    except net.BlockedDestination:
        host = None
    if parts.scheme != "https" or host is None or not known_service(host):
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
    count = await session.scalar(
        select(func.count()).where(
            PushSubscription.user_id == user_id, PushSubscription.endpoint != payload.endpoint
        )
    )
    if (count or 0) >= MAX_SUBSCRIPTIONS:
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


async def deliver(subscription: PushSubscription, data: dict[str, Any], *, topic: str) -> int:
    """Send one message to one device; returns the status of the push service."""
    settings = get_settings()
    body = webpush.encrypt(
        json.dumps(data, separators=(",", ":")).encode(),
        crypto.decrypt(subscription.p256dh),
        crypto.decrypt(subscription.auth),
    )
    host = urlsplit(subscription.endpoint).hostname or ""
    if not known_service(host):
        return status.HTTP_410_GONE
    headers = {
        "Authorization": webpush.vapid_authorization(
            subscription.endpoint,
            settings.vapid_private_key.get_secret_value(),
            settings.vapid_public_key,
            channels.vapid_subject(),
        ),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(TTL),
        "Urgency": "normal",
        # Up to 32 characters of the URL-safe alphabet.
        "Topic": webpush.b64encode(sha256(topic.encode()).digest())[:32],
    }
    async with _client() as client:
        response = await client.post(subscription.endpoint, content=body, headers=headers)
    return response.status_code


async def _push(
    session: AsyncSession, subscription: PushSubscription, data: dict, topic: str
) -> bool:
    try:
        code = await deliver(subscription, data, topic=topic)
    except (OSError, net.BlockedDestination, ValueError) as exc:
        logger.warning("Push to %s failed: %s", urlsplit(subscription.endpoint).hostname, exc)
        return False
    except Exception as exc:  # the HTTP client raises its own errors
        logger.warning("Push to %s failed: %s", urlsplit(subscription.endpoint).hostname, exc)
        return False
    if code in (status.HTTP_404_NOT_FOUND, status.HTTP_410_GONE):
        await session.execute(
            delete(PushSubscription).where(PushSubscription.id == subscription.id)
        )
        return False
    if 200 <= code < 300:
        await session.execute(
            update(PushSubscription)
            .where(PushSubscription.id == subscription.id)
            .values(last_used_at=func.now())
        )
        return True
    logger.warning("Push service answered %s", code)
    return False


async def schedule(session: AsyncSession, created: list[Notification]) -> None:
    """The delivery of ``syna.notifications.registry``: a push job per person."""
    # Due-date reminders reach the bell and the notification e-mail digest.
    created = [row for row in created if row.kind != "assigned_row_due"]
    if not created or not channels.push_available():
        return
    users = {row.user_id for row in created}
    with_devices = set(
        await session.scalars(
            select(PushSubscription.user_id)
            .join(UserSession, UserSession.id == PushSubscription.session_id)
            .where(PushSubscription.user_id.in_(users), UserSession.expires_at > func.now())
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
    }


async def send_push(user_id: uuid.UUID, notification_ids: list[uuid.UUID]) -> None:
    """The task: push what is still unread and readable to the devices of the person."""
    async with SessionLocal() as session:
        await _send(session, user_id, notification_ids)
        await session.commit()


async def _send(session: AsyncSession, user_id: uuid.UUID, notification_ids: list) -> int:
    user = await session.get(User, user_id)
    chosen = await preferences.get_preferences(session, user_id)
    if (
        user is None
        or not user.is_active
        or not chosen.push_enabled
        or not channels.push_available()
        or preferences.held_until(chosen) is not None
        or (await realtime.presence_of(session, [user_id], by_hand=False))[user_id] == "online"
    ):
        return 0
    devices = list(
        await session.scalars(select(PushSubscription).where(PushSubscription.user_id == user_id))
    )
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
    names = dict(
        (
            await session.execute(
                select(User.id, User.name).where(
                    User.id.in_({r.actor_id for r in rows if r.actor_id})
                )
            )
        ).all()
    )
    language = mail.language_of(user.language)
    sent = 0
    for verified, devices in contexts.items():
        principal = Principal(user_id=user_id, two_step_verified=verified)
        shown = await service.render(session, principal, rows)
        # One message per place on each device, using the newest it is eligible to receive.
        latest = {(row.source_type, row.source_id): row for row in rows if row.id in shown}
        for row in latest.values():
            detail = await preferences.detail(session, chosen, row.workspace_id)
            data = _payload(row, shown[row.id], names.get(row.actor_id), detail, language)
            for device in devices:
                current = await principal_of_session(session, device.session_id)
                if current and current.user_id == user_id and current.two_step_verified == verified:
                    sent += await _push(session, device, data, data["tag"])
    return sent


async def send_test(session: AsyncSession, subscription: PushSubscription) -> PushTestResult:
    """Push a test notification to one device, now."""
    if not channels.push_available():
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
    delivered = await _push(session, subscription, data, "test")
    return PushTestResult(
        delivered=delivered,
        detail="Sent to the push service" if delivered else "The push service did not accept it",
    )
