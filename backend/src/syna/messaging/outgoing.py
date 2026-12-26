"""Signed outgoing events: the events of a bot's conversations, sent to an address it registers.

An admin gives a bot an address (``PUT /bots/{bot_id}/events``). From then on
every event the bot could read on the realtime stream among :data:`FORWARDED`
is also sent to that address by a background job, as a ``POST`` with a JSON
body::

    {"id": "<delivery id>", "type": "message.created", "at": "<ISO 8601>",
     "workspace_id": "<id>", "bot_id": "<id>", "data": {...}}

``data`` is exactly the ``data`` of the realtime frame of the same type (see
``syna.messaging``, ``syna.messaging.bots`` and ``syna.messaging.commands``).
The bot's own messages and reactions are not sent back to it.

Headers:

* ``X-Syna-Delivery``: the delivery id, the same on every retry: a receiver
  drops an id it has already handled.
* ``X-Syna-Event``: the type.
* ``X-Syna-Timestamp``: Unix seconds of this attempt.
* ``X-Syna-Signature``: ``sha256=`` and the hex HMAC-SHA256, keyed with the
  bot's events secret, of ``<timestamp>.`` followed by the raw body bytes.

A receiver recomputes the signature over the raw body, compares it in
constant time, and refuses a timestamp more than :data:`SIGNATURE_TOLERANCE`
seconds away from its clock: a captured request cannot be replayed later.

Sending: through ``syna.net`` (https on public addresses only, unless the
operator allows the host in ``SYNA_BOT_ALLOWED_HOSTS``; no redirects, a 3xx
counts as a failure), :data:`SEND_TIMEOUT` seconds per attempt, the answer's
body is never read. A 2xx answer is a success. Otherwise the delivery is
retried after each delay of :data:`BACKOFF`, then marked failed. After
:data:`PAUSE_AFTER_FAILURES` failed attempts in a row spanning at least
:data:`PAUSE_AFTER`, the events of the bot are paused with the reason; waiting
deliveries are dropped and nothing is recorded until an admin resumes them.

The delivery log (``GET /bots/{bot_id}/deliveries``) keeps the type, status,
attempts, last answer code and a plain-language error, never the content or
the conversation. The content waits in the row only until the delivery is
settled, and a delivery whose message was edited or deleted meanwhile is
dropped with its content, as the stored realtime events are (the bot receives
``message.updated`` or ``message.deleted`` instead). What waits for a bot is
dropped when it is removed from the conversation the event comes from, when it
is deactivated and when its address changes, and checked again when it is sent.
"""

import json
import time
import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import status
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import hmac_sha256

from syna import crypto, events, jobs, net, permissions
from syna.auth import two_step
from syna.auth.principal import Principal
from syna.config import get_settings
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.messaging.access import active_conversation
from syna.messaging.integration_models import Bot, BotDelivery, BotDeliveryStatus, ConversationBot
from syna.messaging.integration_schemas import BotDeliveryOut, BotEventsOut
from syna.messaging.models import Conversation, Message
from syna.messaging.references import filter_message_payload
from syna.realtime import Recipients
from syna.realtime.publishing import on_forget, on_publish

DELIVER_TASK = "messaging.deliver_bot_event"

# The events of a conversation a bot receives at its address.
FORWARDED = frozenset(
    {
        "message.created",
        "message.updated",
        "message.deleted",
        "reaction.added",
        "reaction.removed",
        "membership.added",
        "membership.removed",
        "bot.added",
        "bot.removed",
        "command.invoked",
        "button.pressed",
    }
)
# How far the timestamp of a request may be from the receiver's clock, in seconds.
SIGNATURE_TOLERANCE = 300
SEND_TIMEOUT = 10.0
# The wait before each retry: six attempts over about three hours.
BACKOFF = (
    timedelta(seconds=30),
    timedelta(minutes=2),
    timedelta(minutes=10),
    timedelta(minutes=30),
    timedelta(hours=2),
)
MAX_ATTEMPTS = len(BACKOFF) + 1
PAUSE_AFTER_FAILURES = 10
PAUSE_AFTER = timedelta(hours=1)
# Settled deliveries are kept this long in the log.
LOG_RETENTION = timedelta(days=7)
SECRET_PREFIX = "syna_whsec_"

_ERROR_LENGTH = 300


def allowlist() -> net.Allowlist:
    return net.Allowlist.parse(get_settings().bot_allowed_hosts)


def client() -> httpx.AsyncClient:
    """The HTTP client of every attempt (replaced in tests)."""
    return net.guarded_client(allowlist(), timeout=httpx.Timeout(SEND_TIMEOUT))


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The value of ``X-Syna-Signature`` for a body sent at ``timestamp``."""
    return "sha256=" + hmac_sha256(secret, timestamp.encode() + b"." + body)


# --- Configuration ----------------------------------------------------------


def events_out(bot: Bot, secret: str | None = None) -> BotEventsOut:
    return BotEventsOut(
        url=bot.events_url,
        active=bot.events_url is not None and bot.events_paused_at is None,
        paused_at=bot.events_paused_at,
        pause_reason=bot.events_pause_reason,
        failing_since=bot.failing_since,
        failure_count=bot.failure_count,
        secret=secret,
    )


def delivery_out(delivery: BotDelivery) -> BotDeliveryOut:
    return BotDeliveryOut(
        id=delivery.id,
        event_type=delivery.event_type,
        status=delivery.status,
        attempts=delivery.attempts,
        response_status=delivery.response_status,
        error=delivery.error,
        created_at=delivery.created_at,
        last_attempt_at=delivery.last_attempt_at,
        next_attempt_at=delivery.next_attempt_at,
        delivered_at=delivery.delivered_at,
    )


async def _emit(session: AsyncSession, action: str, bot: Bot, **metadata: object) -> None:
    """Audited, without the address's path or the secret."""
    await events.emit(
        session,
        action,
        workspace_id=bot.workspace_id,
        target_type="bot",
        target_id=bot.id,
        metadata={"name": bot.name, **metadata},
    )


def _new_secret() -> str:
    from syna.security import new_token

    return new_token(SECRET_PREFIX)


async def _drop_pending(session: AsyncSession, bot: Bot, reason: str) -> None:
    await session.execute(
        update(BotDelivery)
        .where(BotDelivery.bot_id == bot.id, BotDelivery.status == BotDeliveryStatus.PENDING)
        .values(status=BotDeliveryStatus.DROPPED, payload=None, next_attempt_at=None, error=reason)
        .execution_options(synchronize_session=False)
    )


async def _ensure_confirmed(session: AsyncSession, principal: Principal) -> None:
    """Where the events go decides who reads the bot's conversations: a person at a browser
    with, when they use two-step verification, a recent second step (as for a bot token)."""
    permissions.ensure_browser_session(principal)
    await two_step.ensure_recently_confirmed(session, principal)


async def configure(session: AsyncSession, principal: Principal, bot: Bot, url: str) -> str | None:
    """Send the bot's events to ``url``. Returns the secret when one was just created.

    A new address drops the deliveries waiting for the previous one.
    """
    await _ensure_confirmed(session, principal)
    try:
        await net.check_destination(url, allow=allowlist())
    except net.BlockedDestination as exc:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "bot.events_url_blocked",
            str(exc),
        ) from None
    secret = None
    if bot.events_secret is None:
        secret = _new_secret()
        bot.events_secret = crypto.encrypt(secret)
    previous = bot.events_url
    changed = {}
    if previous is not None and previous != url:
        await _drop_pending(session, bot, "Not sent: the address of the events changed")
        changed["previous_host"] = net.check_url(previous, allow=allowlist())
    bot.events_url = url
    await session.flush()
    await _emit(
        session,
        "bot.events_configure",
        bot,
        host=net.check_url(url, allow=allowlist()),
        **changed,
    )
    return secret


async def rotate_secret(session: AsyncSession, principal: Principal, bot: Bot) -> str:
    """A new events secret: requests are signed with it from now on."""
    await _ensure_confirmed(session, principal)
    if bot.events_url is None:
        raise _not_configured()
    secret = _new_secret()
    bot.events_secret = crypto.encrypt(secret)
    await session.flush()
    await _emit(session, "bot.events_rotate_secret", bot)
    return secret


async def turn_off(session: AsyncSession, bot: Bot) -> None:
    """Stop sending events: the address and the secret are forgotten."""
    if bot.events_url is None:
        return
    bot.events_url = bot.events_secret = None
    bot.events_paused_at = bot.events_pause_reason = bot.failing_since = None
    bot.failure_count = 0
    await _drop_pending(session, bot, "Not sent: the events of this bot were turned off")
    await session.flush()
    await _emit(session, "bot.events_disable", bot)


async def resume(session: AsyncSession, principal: Principal, bot: Bot) -> None:
    """Send events again after a pause; what happened meanwhile is not sent."""
    permissions.ensure_browser_session(principal)
    if bot.events_url is None:
        raise _not_configured()
    if bot.events_paused_at is None:
        return
    bot.events_paused_at = bot.events_pause_reason = bot.failing_since = None
    bot.failure_count = 0
    await session.flush()
    await _emit(session, "bot.events_resume", bot)


def _not_configured() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "bot.events_not_configured",
        "This bot has no address for its events",
    )


def _conversation_not_trashed():
    hidden = select(Conversation.id).where(~active_conversation(Conversation.id))
    return or_(BotDelivery.conversation_id.is_(None), BotDelivery.conversation_id.not_in(hidden))


async def list_deliveries(session: AsyncSession, bot: Bot, *, limit: int) -> list[BotDelivery]:
    rows = await session.scalars(
        select(BotDelivery)
        .where(BotDelivery.bot_id == bot.id, _conversation_not_trashed())
        .order_by(BotDelivery.created_at.desc(), BotDelivery.id)
        .limit(limit)
    )
    return list(rows)


# --- Recording events -------------------------------------------------------


def _is_system(data: Any) -> bool:
    message = data.get("message") if isinstance(data, dict) else None
    return isinstance(message, dict) and message.get("author_kind") == "system"


def _own(bot: Bot, type: str, data: Any) -> bool:
    """What the bot did itself is not sent back to it."""
    if not isinstance(data, dict):
        return False
    author = (data.get("message") or {}).get("author_id") if "message" in data else None
    if type in ("message.created", "message.updated") and author == str(bot.user_id):
        return True
    return type.startswith("reaction.") and data.get("user_id") == str(bot.user_id)


async def _record(
    session: AsyncSession,
    bot: Bot,
    type: str,
    data: Any,
    *,
    workspace_id: uuid.UUID | None,
    subject: str | None = None,
    conversation_id: uuid.UUID | None = None,
) -> BotDelivery:
    delivery = BotDelivery(
        bot_id=bot.id,
        event_type=type,
        conversation_id=conversation_id,
        subject=subject,
        payload={
            "type": type,
            "at": datetime.now(UTC).isoformat(),
            "workspace_id": str(workspace_id) if workspace_id else None,
            "data": data,
        },
        status=BotDeliveryStatus.PENDING,
        next_attempt_at=func.now(),
    )
    session.add(delivery)
    await session.flush()
    return delivery


async def _enqueue(
    session: AsyncSession, delivery: BotDelivery, delay: timedelta | None = None
) -> None:
    await jobs.enqueue(
        session,
        DELIVER_TASK,
        idempotency_key=f"bot-delivery:{delivery.id}",
        delay=delay,
        delivery_id=delivery.id,
    )


_RECEIVING = (
    Bot.deactivated_at.is_(None),
    Bot.events_url.is_not(None),
    Bot.events_paused_at.is_(None),
)


@on_publish
async def _forward(
    session: AsyncSession,
    type: str,
    data: Any,
    recipients: Recipients,
    subject: str | None,
) -> None:
    """Record a delivery for every bot with an address that receives this event."""
    if type not in FORWARDED:
        return
    if _is_system(data):
        # What happened to the conversation is not something a bot is told.
        return
    conversation_id = None
    if recipients.kind == "conversation" and recipients.user_ids:
        # Addressed to some people of the conversation (an answer of the assistant).
        return
    if recipients.kind == "conversation":
        conversation_id = recipients.id
        stmt = (
            select(Bot)
            .join(ConversationBot, ConversationBot.bot_id == Bot.id)
            .where(ConversationBot.conversation_id == recipients.id, *_RECEIVING)
        )
    elif recipients.kind == "bot":
        stmt = select(Bot).where(Bot.id == recipients.id, *_RECEIVING)
    else:
        return
    for bot in list(await session.scalars(stmt)):
        if _own(bot, type, data):
            continue
        delivery = await _record(
            session,
            bot,
            type,
            data,
            workspace_id=recipients.workspace_id,
            subject=subject,
            conversation_id=conversation_id,
        )
        await _enqueue(session, delivery)


async def _drop_on_leave(session: AsyncSession, event: events.Event) -> None:
    """A bot removed from a conversation, or deactivated, gets nothing of what waits."""
    if event.action == "bot.deactivate":
        bot_id = uuid.UUID(str(event.target_id))
        where = []
        reason = "Not sent: the bot is deactivated"
    else:
        bot_id = uuid.UUID(str(event.metadata["bot_id"]))
        where = [BotDelivery.conversation_id == uuid.UUID(str(event.target_id))]
        reason = "Not sent: the bot was removed from the conversation"
    await session.execute(
        update(BotDelivery)
        .where(
            BotDelivery.bot_id == bot_id,
            BotDelivery.status == BotDeliveryStatus.PENDING,
            *where,
        )
        .values(status=BotDeliveryStatus.DROPPED, payload=None, next_attempt_at=None, error=reason)
        .execution_options(synchronize_session=False)
    )


events.subscribe(_drop_on_leave, actions=("conversation_bot.remove", "bot.deactivate"))


@on_forget
async def _drop_forgotten(session: AsyncSession, subjects: Collection[str]) -> None:
    """Drop the waiting deliveries carrying content that was just replaced or deleted. One
    being sent at this moment is left to its attempt, which is never waited for."""
    waiting = (
        select(BotDelivery.id)
        .where(BotDelivery.subject.in_(subjects), BotDelivery.status == BotDeliveryStatus.PENDING)
        .with_for_update(skip_locked=True)
    )
    await session.execute(
        update(BotDelivery)
        .where(BotDelivery.id.in_(waiting.scalar_subquery()))
        .values(
            status=BotDeliveryStatus.DROPPED,
            payload=None,
            next_attempt_at=None,
            error="Not sent: the message was edited or deleted meanwhile",
        )
        .execution_options(synchronize_session=False)
    )


# --- Sending ----------------------------------------------------------------


def _body(bot: Bot, delivery: BotDelivery) -> bytes:
    envelope = {"id": str(delivery.id), "bot_id": str(bot.id), **(delivery.payload or {})}
    return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode()


async def _send(bot: Bot, delivery: BotDelivery) -> tuple[int | None, str | None]:
    """One attempt: ``(status of the answer, error in plain language or None)``."""
    if bot.events_url is None or bot.events_secret is None:
        return None, "The bot has no address for its events"
    body = _body(bot, delivery)
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Syna-Events/1",
        "X-Syna-Delivery": str(delivery.id),
        "X-Syna-Event": delivery.event_type,
        "X-Syna-Timestamp": timestamp,
        "X-Syna-Signature": sign(crypto.decrypt(bot.events_secret), timestamp, body),
    }
    try:
        async with (
            client() as http,
            http.stream("POST", bot.events_url, content=body, headers=headers) as response,
        ):
            code = response.status_code
    except net.BlockedDestination:
        return None, "The address points into a private network: events are not sent there"
    except httpx.TimeoutException:
        return None, f"The address did not answer within {int(SEND_TIMEOUT)} seconds"
    except (httpx.HTTPError, OSError):
        return None, "The address could not be reached"
    if 200 <= code < 300:
        return code, None
    if 300 <= code < 400:
        return code, f"The address answered with a redirect ({code}), which is not followed"
    return code, f"The address answered with the status {code}"


def _undeliverable(bot: Bot | None) -> str | None:
    if bot is None or bot.deactivated_at is not None:
        return "Not sent: the bot is deactivated"
    if bot.events_url is None:
        return "Not sent: the events of this bot were turned off"
    if bot.events_paused_at is not None:
        return "Not sent: the events of this bot are paused"
    return None


async def _still_in(session: AsyncSession, delivery: BotDelivery) -> bool:
    """Whether the bot is still in the conversation the event comes from."""
    if delivery.conversation_id is None:
        return True
    link = await session.scalar(
        select(ConversationBot.bot_id).where(
            ConversationBot.bot_id == delivery.bot_id,
            ConversationBot.conversation_id == delivery.conversation_id,
        )
    )
    return link is not None


async def _deleted(session: AsyncSession, subject: str | None) -> bool:
    """Whether the message an event carries was deleted since."""
    if subject is None or not subject.startswith("message:"):
        return False
    deleted_at = await session.scalar(
        select(Message.deleted_at).where(Message.id == uuid.UUID(subject.split(":", 1)[1]))
    )
    return deleted_at is not None


async def _pause(session: AsyncSession, bot: Bot, error: str) -> None:
    since = f"{bot.failing_since:%Y-%m-%d %H:%M} UTC" if bot.failing_since else "a while"
    bot.events_paused_at = datetime.now(UTC)
    bot.events_pause_reason = (
        f"Paused after {bot.failure_count} failed attempts in a row since {since}. "
        f"Last error: {error}"
    )[:_ERROR_LENGTH]
    await _drop_pending(session, bot, "Not sent: the events of this bot were paused")
    await session.flush()
    await _emit(session, "bot.events_pause", bot, failures=bot.failure_count)


async def _settle(
    session: AsyncSession,
    bot: Bot,
    delivery: BotDelivery,
    code: int | None,
    error: str | None,
) -> None:
    """Record an attempt and decide what comes next."""
    now = datetime.now(UTC)
    delivery.attempts += 1
    delivery.last_attempt_at = now
    delivery.response_status = code
    delivery.error = error[:_ERROR_LENGTH] if error else None
    if error is None:
        delivery.status = BotDeliveryStatus.DELIVERED
        delivery.delivered_at = now
        delivery.payload = None
        delivery.next_attempt_at = None
        bot.failure_count = 0
        bot.failing_since = None
        await session.flush()
        return
    bot.failure_count += 1
    bot.failing_since = bot.failing_since or now
    if delivery.attempts >= MAX_ATTEMPTS:
        delivery.status = BotDeliveryStatus.FAILED
        delivery.payload = None
        delivery.next_attempt_at = None
    else:
        delay = BACKOFF[delivery.attempts - 1]
        delivery.next_attempt_at = now + delay
        await _enqueue(session, delivery, delay)
    await session.flush()
    if bot.failure_count >= PAUSE_AFTER_FAILURES and now - bot.failing_since >= PAUSE_AFTER:
        await _pause(session, bot, delivery.error or "")


async def attempt(delivery_id: uuid.UUID) -> None:
    """Send a waiting delivery once. Safe to run twice: a settled delivery is left alone."""
    async with SessionLocal() as session:
        delivery = await session.scalar(
            select(BotDelivery)
            .join(Bot, Bot.id == BotDelivery.bot_id)
            .where(
                BotDelivery.id == delivery_id,
                BotDelivery.status == BotDeliveryStatus.PENDING,
                permissions.active_workspace(Bot.workspace_id),
                _conversation_not_trashed(),
            )
            .with_for_update(of=BotDelivery, skip_locked=True)
        )
        if delivery is None:
            return
        bot = await session.get(Bot, delivery.bot_id)
        reason = _undeliverable(bot)
        if reason is None and not await _still_in(session, delivery):
            reason = "Not sent: the bot was removed from the conversation"
        if reason is None and await _deleted(session, delivery.subject):
            reason = "Not sent: the message was deleted meanwhile"
        if reason is not None or bot is None:
            delivery.status = BotDeliveryStatus.DROPPED
            delivery.payload = None
            delivery.next_attempt_at = None
            delivery.error = reason
            await session.commit()
            return
        if delivery.payload:
            await filter_message_payload(
                session, Principal(user_id=bot.user_id, is_bot=True), delivery.payload["data"]
            )
        code, error = await _send(bot, delivery)
        # Attempts of the same bot settle one at a time: the run of failures is counted right.
        await session.refresh(bot, with_for_update={"key_share": True})
        await _settle(session, bot, delivery, code, error)
        await session.commit()


async def send_test(session: AsyncSession, principal: Principal, bot: Bot) -> BotDelivery:
    """Send a ``ping`` event now, also while the events are paused, and record the outcome.

    It does not count towards pausing the events.
    """
    permissions.ensure_browser_session(principal)
    if bot.events_url is None:
        raise _not_configured()
    delivery = await _record(
        session, bot, "ping", {"bot_id": str(bot.id)}, workspace_id=bot.workspace_id
    )
    code, error = await _send(bot, delivery)
    now = datetime.now(UTC)
    delivery.attempts = 1
    delivery.last_attempt_at = now
    delivery.response_status = code
    delivery.error = error
    delivery.status = BotDeliveryStatus.FAILED if error else BotDeliveryStatus.DELIVERED
    delivery.delivered_at = None if error else now
    delivery.payload = None
    delivery.next_attempt_at = None
    await session.flush()
    await session.refresh(delivery)
    return delivery


@jobs.task(DELIVER_TASK, retries=0)
async def deliver_bot_event(*, delivery_id: str) -> None:
    await attempt(uuid.UUID(delivery_id))


@jobs.sweeper("messaging.sweep_bot_deliveries", cron="* * * * *")
async def sweep_bot_deliveries(session: AsyncSession) -> int:
    """Enqueue again the deliveries whose attempt is overdue, and forget old settled ones."""
    await session.execute(
        BotDelivery.__table__.delete().where(
            BotDelivery.status != BotDeliveryStatus.PENDING,
            BotDelivery.created_at < func.now() - LOG_RETENTION,
        )
    )
    overdue = list(
        await session.scalars(
            select(BotDelivery)
            .join(Bot, Bot.id == BotDelivery.bot_id)
            .where(
                BotDelivery.status == BotDeliveryStatus.PENDING,
                BotDelivery.next_attempt_at < func.now() - timedelta(minutes=2),
                permissions.active_workspace(Bot.workspace_id),
                _conversation_not_trashed(),
            )
            .limit(500)
        )
    )
    for delivery in overdue:
        await _enqueue(session, delivery)
    return len(overdue)
