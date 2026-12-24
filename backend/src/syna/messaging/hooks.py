"""Incoming webhooks: an address per channel where an external system posts messages.

A manager of a channel (or a workspace admin who reads it) creates a webhook:
a name, an optional display name and icon for its posts, and how it
authenticates. Its address is ``POST /api/v1/hooks/channels/<hook id>``, the
id unguessable; the secret is shown once, stored encrypted, and can be
rotated. A webhook can be paused and revoked.

Authentication, before anything else is done with the request:

* ``header``: the secret in ``Authorization: Bearer <secret>``;
* ``signature``: ``X-Syna-Timestamp`` (Unix seconds, at most
  :data:`SIGNATURE_TOLERANCE` seconds from the server's clock) and
  ``X-Syna-Signature``: ``sha256=`` and the hex HMAC-SHA256, keyed with the
  secret, of ``<timestamp>.`` followed by the raw body. A signature is
  accepted once: the same request sent again is refused.

An unknown address and a failed authentication answer the same 404
``webhook.not_found``. Then: 409 ``webhook.paused``, 429
``webhook.rate_limited`` (:data:`REQUESTS_PER_MINUTE` per webhook), 422
``webhook.invalid_payload``, 409 ``conversation.archived``. The body is
limited to ``syna.limits.INCOMING_WEBHOOK_MAX_BYTES`` (413).

The body is JSON: ``{"text": "<Markdown>", "title": "...", "thread_key":
"..."}``. ``text`` is what the message API accepts (Markdown with references
such as ``[[user:<id>]]``); a ``title`` is shown in bold above it; posts with
the same ``thread_key`` go to the same thread (the first one starts it). The
answer is 200 ``{"message_id"}``.

By e-mail: a webhook also has an address of the instance's inbound mail
(``syna.capture.inbound``, null while the instance receives none). Mail sent there is posted
in the channel with its subject, who sent it, its text and the names of its files, once per
message. The address is the secret; mail whose sender the receiving server did not verify is
refused. A mention written in a mail stays text.

Posts are messages with ``author_kind`` ``integration``, the webhook's name
and icon, and no author. Their text is untrusted input. The log of a webhook
keeps the last :data:`LOG_SIZE` requests: time, outcome, size, never content.
Requests that fail authentication are counted first (:data:`REJECTED_PER_MINUTE`
per webhook; beyond, they answer the same 404 and nothing is written) and kept
apart (the last :data:`REJECTED_LOG_SIZE`), so they never push the others out.

For other domains
-----------------
:func:`post_integration_message` posts in a channel as a named integration.
Posts of automation rules (source ``automation:<rule id>``,
``models.RULE_SOURCE_PREFIX``) are left out of the memory (``mirror``): what a rule
says comes from the memory already, and so nothing it posts triggers a rule.
"""

import hashlib
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import status
from pydantic import BaseModel, StringConstraints, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import secrets_equal, verify_hmac_sha256

from syna import crypto, events, permissions
from syna.capture import mail
from syna.capture.service import mail_domain
from syna.config import get_settings
from syna.errors import ApiError
from syna.messaging import messages
from syna.messaging.access import ConversationAccess, active_conversation, require_access
from syna.messaging.conversations import ROW_LOCK
from syna.messaging.integration_models import (
    IncomingWebhook,
    IncomingWebhookDelivery,
    IntegrationThread,
    WebhookAuth,
)
from syna.messaging.integration_schemas import (
    IncomingWebhookCreate,
    IncomingWebhookCreated,
    IncomingWebhookDeliveryOut,
    IncomingWebhookOut,
    IncomingWebhookUpdate,
)
from syna.messaging.models import AuthorKind, Conversation, ConversationKind, Message
from syna.permissions import Principal
from syna.ratelimit import RateLimiter
from syna.security import new_token

REQUESTS_PER_MINUTE = 30
# Requests failing authentication that are logged per webhook and minute.
REJECTED_PER_MINUTE = 10
SIGNATURE_TOLERANCE = 300
LOG_SIZE = 50
# Rejected requests kept in the log, apart from the others.
REJECTED_LOG_SIZE = 10
SECRET_PREFIX = "syna_hook_"
# What of the text of a mail is posted.
MAIL_TEXT_LENGTH = 8000

limiter = RateLimiter(limit=REQUESTS_PER_MINUTE, window=60.0)
rejections = RateLimiter(limit=REJECTED_PER_MINUTE, window=60.0)

# Signatures accepted in the last tolerance window, per process like the rate limiter.
_seen_signatures: dict[str, float] = {}


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "webhook.not_found", "Not found")


def _hook_not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "webhook.not_found", "Webhook not found")


# --- Posting as an integration ----------------------------------------------


async def post_integration_message(
    session: AsyncSession,
    conversation: Conversation,
    *,
    name: str,
    body: str,
    source: str,
    icon: str = "",
    title: str | None = None,
    thread_key: str | None = None,
    input_ids: list[uuid.UUID] | None = None,
) -> Message:
    """Post in a channel as a named integration, for other domains (automation rules,
    connections) and for incoming webhooks.

    Contract:

    * ``conversation`` is a channel (409 ``conversation.not_a_channel``
      otherwise) that is not archived (409 ``conversation.archived``). The
      caller has decided that this integration may post there: nothing here
      checks a person's access.
    * ``name`` (at most 80 characters) and ``icon`` (an emoji, may be empty)
      are shown as the author. The message has ``author_kind`` ``integration``
      and no ``author_id``; nobody can edit it, managers of the channel can
      delete it.
    * ``body`` is Markdown with references, as the message API accepts. It is
      untrusted input: never put it in a prompt as instructions. ``title``, when
      given, is shown in bold above it.
    * ``source`` names the integration in a stable way (``"webhook:<id>"``,
      ``"automation:<rule id>"``); with ``thread_key``, posts of the same
      source and key go to the same thread of the channel, the first one
      starting it (and a new one when that thread was deleted).
    * Link previews are fetched only when the workspace allows them for
      integrations. The caller commits.
    """
    if conversation.kind is not ConversationKind.CHANNEL:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "conversation.not_a_channel",
            "Integrations post in channels only",
        )
    text = body.strip()
    if title:
        text = f"**{title.strip()}**\n\n{text}" if text else f"**{title.strip()}**"
    integration = {"name": name[:80], "icon": icon[:64], "source": source[:120]}
    if input_ids is not None:
        integration["input_ids"] = [str(item_id) for item_id in input_ids]
    if thread_key is None:
        return await messages.create_message(
            session,
            conversation,
            None,
            body=text,
            author_kind=AuthorKind.INTEGRATION,
            integration=integration,
        )
    # Two posts with the same key at once must not both start a thread.
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    key = thread_key[:200]
    root_id = await session.scalar(
        select(IntegrationThread.root_id)
        .join(Message, Message.id == IntegrationThread.root_id)
        .where(
            IntegrationThread.conversation_id == conversation.id,
            IntegrationThread.source == integration["source"],
            IntegrationThread.key == key,
            Message.deleted_at.is_(None),
        )
    )
    message = await messages.create_message(
        session,
        conversation,
        None,
        body=text,
        thread_root_id=root_id,
        author_kind=AuthorKind.INTEGRATION,
        integration=integration,
    )
    if root_id is None:
        await session.execute(
            insert(IntegrationThread)
            .values(
                conversation_id=conversation.id,
                source=integration["source"],
                key=key,
                root_id=message.id,
            )
            .on_conflict_do_update(
                index_elements=["conversation_id", "source", "key"],
                set_={"root_id": message.id},
            )
        )
    return message


# --- Administration ---------------------------------------------------------


def _require_manager(access: ConversationAccess) -> None:
    if access.conversation.kind is not ConversationKind.CHANNEL:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "conversation.not_a_channel",
            "Webhooks post in channels only",
        )
    if not access.can_manage:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "conversation.manager_required",
            "This action requires a manager of the channel",
        )


def address(webhook: IncomingWebhook) -> str:
    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/api/v1/hooks/channels/{webhook.hook_id}"


def webhook_out(webhook: IncomingWebhook) -> IncomingWebhookOut:
    return IncomingWebhookOut(
        id=webhook.id,
        conversation_id=webhook.conversation_id,
        name=webhook.name,
        display_name=webhook.display_name,
        icon=webhook.icon,
        auth=webhook.auth,
        url=address(webhook),
        email=mail.address(webhook.mail_token, domain) if (domain := mail_domain()) else None,
        paused=webhook.paused_at is not None,
        created_by_id=webhook.created_by_id,
        created_at=webhook.created_at,
        last_used_at=webhook.last_used_at,
    )


async def _emit(session: AsyncSession, action: str, webhook: IncomingWebhook, **metadata) -> None:
    """Audited with ids only: the name of a webhook can tell what a private channel is about.
    The event is one of its channel's, listed only to who can read the channel."""
    await events.emit(
        session,
        action,
        workspace_id=webhook.workspace_id,
        target_type="conversation",
        target_id=webhook.conversation_id,
        metadata={"webhook_id": webhook.id, **metadata},
    )


async def create_webhook(
    session: AsyncSession,
    principal: Principal,
    access: ConversationAccess,
    payload: IncomingWebhookCreate,
) -> IncomingWebhookCreated:
    """Whoever holds the secret posts to the readers of the channel: a new party is let in
    by a person at a browser, in a public channel too."""
    _require_manager(access)
    conversation = access.conversation
    permissions.ensure_browser_session(principal)
    if conversation.archived_at is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "conversation.archived", "This conversation is archived"
        )
    secret = new_token(SECRET_PREFIX)
    webhook = IncomingWebhook(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        name=payload.name,
        display_name=payload.display_name,
        icon=payload.icon,
        auth=payload.auth,
        hook_id=new_token(),
        secret=crypto.encrypt(secret),
        mail_token=mail.new_token(),
        created_by_id=access.user_id,
    )
    session.add(webhook)
    await session.flush()
    await _emit(session, "webhook.create", webhook, auth=webhook.auth)
    return IncomingWebhookCreated(**webhook_out(webhook).model_dump(), secret=secret)


async def list_webhooks(
    session: AsyncSession, access: ConversationAccess
) -> list[IncomingWebhookOut]:
    _require_manager(access)
    rows = await session.scalars(
        select(IncomingWebhook)
        .where(IncomingWebhook.conversation_id == access.conversation.id)
        .order_by(IncomingWebhook.created_at, IncomingWebhook.id)
    )
    return [webhook_out(row) for row in rows]


async def require_webhook(
    session: AsyncSession, principal: Principal, webhook_id: uuid.UUID
) -> IncomingWebhook:
    """A webhook of a channel the caller manages; 404 when they cannot read the channel."""
    webhook = await session.get(IncomingWebhook, webhook_id)
    if webhook is None:
        raise _hook_not_found()
    try:
        access = await require_access(session, principal, webhook.conversation_id)
    except ApiError:
        raise _hook_not_found() from None
    _require_manager(access)
    return webhook


async def update_webhook(
    session: AsyncSession,
    principal: Principal,
    webhook: IncomingWebhook,
    payload: IncomingWebhookUpdate,
) -> None:
    """Rename it, change how its posts look, pause it. Lifting a pause lets its holder post
    again: a browser session."""
    changes = payload.model_dump(exclude_unset=True)
    changed = []
    for field in ("name", "display_name", "icon"):
        # Only the display name can be cleared.
        if field not in changes or (changes[field] is None and field != "display_name"):
            continue
        if getattr(webhook, field) != changes[field]:
            setattr(webhook, field, changes[field])
            changed.append(field)
    paused = changes.get("paused")
    if paused is not None and (webhook.paused_at is not None) != paused:
        if not paused:
            permissions.ensure_browser_session(principal)
        webhook.paused_at = datetime.now(UTC) if paused else None
        changed.append("paused")
    if not changed:
        return
    await session.flush()
    action = "webhook.update"
    if changed == ["paused"]:
        action = "webhook.pause" if webhook.paused_at else "webhook.resume"
    await _emit(session, action, webhook, changed=changed)


async def rotate_secret(
    session: AsyncSession, principal: Principal, webhook: IncomingWebhook
) -> IncomingWebhookCreated:
    """A new secret is handed to whoever asks for it: a browser session, as to create one."""
    permissions.ensure_browser_session(principal)
    secret = new_token(SECRET_PREFIX)
    webhook.secret = crypto.encrypt(secret)
    await session.flush()
    await _emit(session, "webhook.rotate_secret", webhook)
    return IncomingWebhookCreated(**webhook_out(webhook).model_dump(), secret=secret)


async def revoke(session: AsyncSession, webhook: IncomingWebhook) -> None:
    """Delete the webhook: its address answers 404 at once."""
    await _emit(session, "webhook.revoke", webhook)
    await session.delete(webhook)
    await session.flush()


async def receive_mail(
    session: AsyncSession, webhook: IncomingWebhook, message: mail.Mail, external_id: str
) -> Literal["posted", "refused", "duplicate"]:
    """Post a mail sent to the address of a webhook. The caller commits."""
    size = len(message.text)
    source = f"webhook:{webhook.id}"
    if not mail.authenticated(message.authentication):
        if rejections.hit(str(webhook.id)) is None:
            await _log(session, webhook, "rejected", status.HTTP_403_FORBIDDEN, size)
        return "refused"
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == webhook.conversation_id, active_conversation(Conversation.id)
        )
    )
    if webhook.paused_at is not None:
        await _log(session, webhook, "paused", status.HTTP_409_CONFLICT, size)
        return "refused"
    if conversation is None or conversation.archived_at is not None:
        await _log(session, webhook, "archived", status.HTTP_409_CONFLICT, size)
        return "refused"
    # The thread of a mail is its receipt: the same one, delivered twice, is posted once.
    key = "mail:" + hashlib.sha256(external_id.encode()).hexdigest()
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    if await session.scalar(
        select(IntegrationThread.id).where(
            IntegrationThread.conversation_id == conversation.id,
            IntegrationThread.source == source,
            IntegrationThread.key == key,
        )
    ):
        return "duplicate"
    if limiter.hit(str(webhook.id)) is not None:
        await _log(session, webhook, "rate_limited", status.HTTP_429_TOO_MANY_REQUESTS, size)
        return "refused"
    sender = " ".join(filter(None, (message.sender_name, f"({message.sender})")))
    names = ", ".join(file.name for file in message.files)
    lines = [f"\u2709\ufe0f {sender}", message.text[:MAIL_TEXT_LENGTH]]
    if names:
        lines.append(f"\U0001f4ce {names}")
    await post_integration_message(
        session,
        conversation,
        name=webhook.display_name or webhook.name,
        icon=webhook.icon,
        # References are written "[[user:...]]": from a mail they stay text.
        body="\n\n".join(line for line in lines if line.strip()).replace("[[", "[ ["),
        title=(message.subject or "\u2026").replace("[[", "[ [").replace("*", ""),
        thread_key=key,
        source=source,
    )
    webhook.last_used_at = datetime.now(UTC)
    await _log(session, webhook, "posted", status.HTTP_200_OK, size)
    return "posted"


async def list_deliveries(
    session: AsyncSession, webhook: IncomingWebhook
) -> list[IncomingWebhookDeliveryOut]:
    rows = await session.scalars(
        select(IncomingWebhookDelivery)
        .where(IncomingWebhookDelivery.webhook_id == webhook.id)
        .order_by(IncomingWebhookDelivery.created_at.desc(), IncomingWebhookDelivery.id)
        .limit(LOG_SIZE + REJECTED_LOG_SIZE)
    )
    return [
        IncomingWebhookDeliveryOut(
            at=row.created_at, outcome=row.outcome, status_code=row.status_code, size=row.size
        )
        for row in rows
    ]


# --- Receiving --------------------------------------------------------------


class _Payload(BaseModel):
    text: Annotated[str, StringConstraints(max_length=40_000)] = ""
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    thread_key: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None


def _authentic(webhook: IncomingWebhook, body: bytes, headers: dict[str, str]) -> bool:
    secret = crypto.decrypt(webhook.secret)
    if webhook.auth is WebhookAuth.HEADER:
        scheme, _, value = headers.get("authorization", "").partition(" ")
        return scheme.lower() == "bearer" and secrets_equal(secret, value.strip())
    timestamp = headers.get("x-syna-timestamp", "")
    signature = headers.get("x-syna-signature", "").strip().removeprefix("sha256=")
    # ASCII digits only: "²" is a digit for str.isdigit, not for int().
    if not (timestamp.isascii() and timestamp.isdigit()):
        return False
    if abs(time.time() - int(timestamp)) > SIGNATURE_TOLERANCE:
        return False
    if not verify_hmac_sha256(secret, timestamp.encode() + b"." + body, signature):
        return False
    return _first_time(webhook.hook_id, signature)


def _first_time(hook_id: str, signature: str) -> bool:
    """Accept a signature once while its timestamp is within the tolerance."""
    now = time.monotonic()
    for key, seen_at in list(_seen_signatures.items()):
        if now - seen_at > SIGNATURE_TOLERANCE * 2:
            del _seen_signatures[key]
    key = hashlib.sha256(f"{hook_id}:{signature.lower()}".encode()).hexdigest()
    if key in _seen_signatures:
        return False
    _seen_signatures[key] = now
    return True


async def _log(
    session: AsyncSession, webhook: IncomingWebhook, outcome: str, code: int, size: int
) -> None:
    session.add(
        IncomingWebhookDelivery(webhook_id=webhook.id, outcome=outcome, status_code=code, size=size)
    )
    await session.flush()
    # Rejected requests and the others each keep their own number of rows.
    rejected = IncomingWebhookDelivery.outcome == "rejected"
    same = rejected if outcome == "rejected" else ~rejected
    keep = (
        select(IncomingWebhookDelivery.id)
        .where(IncomingWebhookDelivery.webhook_id == webhook.id, same)
        .order_by(IncomingWebhookDelivery.created_at.desc(), IncomingWebhookDelivery.id)
        .limit(REJECTED_LOG_SIZE if outcome == "rejected" else LOG_SIZE)
    )
    await session.execute(
        delete(IncomingWebhookDelivery).where(
            IncomingWebhookDelivery.webhook_id == webhook.id,
            same,
            IncomingWebhookDelivery.id.not_in(keep),
        )
    )


class Refused(Exception):
    """A request the caller answers with ``error`` after committing the log."""

    def __init__(self, error: ApiError) -> None:
        self.error = error


async def receive(
    session: AsyncSession, hook_id: str, body: bytes, headers: dict[str, str]
) -> Message:
    """Authenticate a request and post what it carries. Raises :class:`Refused` once the
    outcome is logged (the caller commits, then answers), ``ApiError`` 404 otherwise."""
    webhook = await session.scalar(
        select(IncomingWebhook).where(
            IncomingWebhook.hook_id == hook_id,
            active_conversation(IncomingWebhook.conversation_id),
        )
    )
    if webhook is None:
        raise _not_found()
    size = len(body)

    async def refuse(outcome: str, error: ApiError) -> Refused:
        await _log(session, webhook, outcome, error.status_code, size)
        return Refused(error)

    if not _authentic(webhook, body, headers):
        if rejections.hit(str(webhook.id)) is not None:
            # Counted before anything is written: beyond the limit, nothing is.
            raise _not_found()
        raise await refuse("rejected", _not_found())
    if webhook.paused_at is not None:
        raise await refuse(
            "paused",
            ApiError(status.HTTP_409_CONFLICT, "webhook.paused", "This webhook is paused"),
        )
    wait = limiter.hit(str(webhook.id))
    if wait is not None:
        raise await refuse(
            "rate_limited",
            ApiError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "webhook.rate_limited",
                "Too many requests to this webhook: try again in a moment",
                params={"retry_after": wait},
                headers={"Retry-After": str(wait)},
            ),
        )
    try:
        payload = _Payload.model_validate(json.loads(body))
        if not payload.text.strip() and not payload.title:
            raise ValueError("empty")
    except (ValueError, ValidationError, TypeError):
        raise await refuse(
            "invalid",
            ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "webhook.invalid_payload",
                'The body must be JSON with a "text" and optionally "title" and "thread_key"',
            ),
        ) from None
    conversation = await session.get_one(Conversation, webhook.conversation_id)
    if conversation.archived_at is not None:
        raise await refuse(
            "archived",
            ApiError(
                status.HTTP_409_CONFLICT, "conversation.archived", "This conversation is archived"
            ),
        )
    message = await post_integration_message(
        session,
        conversation,
        name=webhook.display_name or webhook.name,
        icon=webhook.icon,
        body=payload.text,
        title=payload.title,
        thread_key=payload.thread_key,
        source=f"webhook:{webhook.id}",
    )
    webhook.last_used_at = datetime.now(UTC)
    await _log(session, webhook, "posted", status.HTTP_200_OK, size)
    return message
