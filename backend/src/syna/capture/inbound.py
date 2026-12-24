"""Capture by e-mail: mail sent to capture addresses, from a provider's webhook or a mailbox.

Addresses
---------
Every person may have a private address, ``capture+<token>@<domain>``
(``SYNA_CAPTURE_MAIL_DOMAIN``), and so may every connection of the ``email``
connector (a workspace address, managed by who manages the connection). A new token
replaces the old one at once. The token is the secret: it is never shown to anyone
but who manages it.

Where mail comes from
---------------------
* ``POST /capture/mail/inbound``: any provider or relay that posts the raw message
  (RFC 5322) authenticates with ``SYNA_CAPTURE_MAIL_WEBHOOK_SECRET``, as a Bearer
  token or the password of basic authentication. Envelope recipients may be given as
  ``to`` query parameters.
* ``POST /capture/mail/resend``: Resend inbound. The request is checked against
  ``SYNA_CAPTURE_MAIL_RESEND_SIGNING_SECRET`` (Svix signatures, five minutes of
  tolerance); a job then reads the message with ``SYNA_CAPTURE_MAIL_RESEND_API_KEY``
  and downloads its raw source, through ``syna.net`` (public addresses only).
* A mailbox the worker polls every minute over IMAP, read-only, with the IMAP
  connector's client (``SYNA_CAPTURE_MAIL_IMAP_*``; a private server must be allowed
  in ``SYNA_CONNECTOR_ALLOWED_HOSTS``). It reads what arrived since the last poll.

* An incoming webhook's of a channel: the message is posted there
  (``syna.messaging.hooks``).

The answer to a provider never says whether an address exists or what happened to
the mail.

What happens to a message
-------------------------
For each capture address among its recipients:

* A person's: only mail from the address of their account is kept, and only when the
  receiving server verified that address (``mail.authenticated``: DMARC, or SPF or DKIM
  for the sender's own domain; ``SYNA_CAPTURE_MAIL_AUTHSERV_ID`` names the server whose
  results count). It lands in their captures with its subject, its text and its files,
  once per Message-ID (or source, without one) for :data:`RECEIPT_TTL`, even when its
  capture was filed or deleted in the meantime.
* A workspace's: the connection must be active. Mail claiming an allowed sender that
  the receiving server did not verify is refused. Other senders are refused, or held
  (the item is restricted: it stays at the top level of the workspace, or waits
  unrouted for a person when the connection routes). The message
  becomes one ``email`` item, queued as a delivery of the connection and written
  through its routing rules (``syna.connections.routing``), with the fields
  ``sender``, ``sender_domain``, ``sender_known``, ``subject``, ``recipients``,
  ``attachments`` and ``has_attachments``. Its files are named, not stored.

The text of a mail is untrusted content everywhere: kept, searched and shown, never
followed as instructions.
"""

import asyncio
import base64
import binascii
import hashlib
import hmac
import imaplib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import getaddresses
from typing import Any
from urllib.parse import quote, urljoin

import httpx
from pydantic import SecretStr, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_email import EmailConfig
from syna_connector_imap.config import ImapConfig, ImapSecrets
from syna_connector_imap.wire import examine, protocol_error, selected
from syna_connector_imap.wire import session as imap_session
from syna_connector_sdk import Author, ConnectorError, Item, ItemType, ItemUpsert

from syna import net, permissions
from syna.auth.models import User
from syna.capture import mail, service
from syna.capture.models import Capture, CaptureAddress, CaptureReceipt
from syna.config import get_settings
from syna.connections import engine
from syna.connections.errors import Sentence
from syna.connections.models import Connection, ConnectionState
from syna.instance import settings as instance_settings
from syna.messaging import hooks
from syna.messaging.integration_models import IncomingWebhook
from syna.ratelimit import RateLimiter
from syna.storage.service import upload_limit_bytes

logger = logging.getLogger(__name__)

CLIENT_NAME = "email"
CONNECTOR = "email"
RESEND_API = "https://api.resend.com"
# How far a Svix timestamp may be from now.
SIGNATURE_TOLERANCE = timedelta(minutes=5)
# A Resend event names the message, it does not carry it: a few KB.
RESEND_MAX_EVENT_BYTES = 64 * 2**10
FETCH_TIMEOUT = 20.0
MAX_REDIRECTS = 3
# Messages one poll of the mailbox reads; the rest waits for the next minute.
POLL_BATCH = 25
# On the first poll, or when the server renumbered the folder: mail of the last day.
FIRST_POLL_WINDOW = timedelta(days=1)
IMAP_CURSOR_KEY = "capture_mail_imap_cursor"
# How long a personal address remembers a message it took, to keep it once.
RECEIPT_TTL = timedelta(days=30)
# Polls that try a message which fails to be delivered before it is passed over for good.
MAX_DELIVERY_ATTEMPTS = 5
_PUBLIC_ONLY = net.Allowlist()
_POLL_LOCK = "capture.poll_mailbox"
# Wrong webhook secrets one client may try in a minute; beyond them it waits, right or not.
SECRET_FAILURES_PER_MINUTE = 10
secret_failures = RateLimiter(SECRET_FAILURES_PER_MINUTE, 60.0)


@dataclass(slots=True)
class Outcome:
    """What became of a message, for logs and tests; never told to the sender."""

    kept: int = 0
    refused: int = 0
    duplicate: int = 0


# --- Delivering a message ---------------------------------------------------


async def deliver(
    session: AsyncSession,
    raw: bytes,
    *,
    recipients: Sequence[str] = (),
    authentication: dict[str, str] | None = None,
) -> Outcome:
    """Hand a raw message to every capture address among its recipients. The caller commits.

    ``recipients`` adds the envelope recipients a provider reports; ``authentication``
    replaces the results read from the message when the provider judged it itself.
    """
    outcome = Outcome()
    domain = service.mail_domain()
    if domain is None:
        return outcome
    try:
        # Up to MAX_MAIL_BYTES of MIME: parsed off the event loop.
        message = await asyncio.to_thread(mail.parse, raw)
    except mail.Unreadable as exc:
        logger.info("An inbound mail was refused: %s", exc)
        outcome.refused += 1
        return outcome
    if authentication is not None:
        message.authentication = authentication
    candidates = [address.lower() for address in recipients] + message.recipients
    tokens = mail.tokens_in(candidates, domain)
    if not tokens:
        return outcome
    addresses = await session.scalars(
        select(CaptureAddress).where(CaptureAddress.token.in_(tokens)).order_by(CaptureAddress.id)
    )
    for address in list(addresses):
        address.last_used_at = datetime.now(UTC)
        if address.user_id is not None:
            await _to_inbox(session, address.user_id, message, raw, outcome)
        elif address.connection_id is not None:
            await _to_connection(session, address.connection_id, message, raw, outcome)
    for webhook in list(
        await session.scalars(
            select(IncomingWebhook)
            .where(IncomingWebhook.mail_token.in_(tokens))
            .order_by(IncomingWebhook.id)
        )
    ):
        result = await hooks.receive_mail(session, webhook, message, _external_id(message, raw))
        outcome.kept += result == "posted"
        outcome.refused += result == "refused"
        outcome.duplicate += result == "duplicate"
    await session.flush()
    return outcome


def _refuse(outcome: Outcome, reason: str) -> None:
    """Count a message a personal address does not keep, and say why in the log: the
    sender is never told, and nothing in it is worth retrying."""
    logger.info("Mail to a personal capture address was refused: %s", reason)
    outcome.refused += 1


async def _to_inbox(
    session: AsyncSession, user_id: uuid.UUID, message: mail.Mail, raw: bytes, outcome: Outcome
) -> None:
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        _refuse(outcome, "the person cannot sign in")
        return
    if message.sender is None or message.sender != user.email.lower():
        _refuse(outcome, "it is not from the address of the account")
        return
    if not mail.authenticated(message.authentication):
        _refuse(outcome, "the receiving server did not verify the sender")
        return
    key = message.message_id or "sha256:" + hashlib.sha256(raw).hexdigest()
    await session.execute(
        delete(CaptureReceipt).where(
            CaptureReceipt.owner_id == user_id,
            CaptureReceipt.created_at < datetime.now(UTC) - RECEIPT_TTL,
        )
    )
    if await session.scalar(
        select(CaptureReceipt.id).where(
            CaptureReceipt.owner_id == user_id, CaptureReceipt.message_key == key
        )
    ):
        outcome.duplicate += 1
        return
    limit = upload_limit_bytes()
    files = [file for file in message.files if len(file.data) <= limit]
    if not (message.subject or message.text or files):
        _refuse(outcome, "it is empty")
        return
    if service.hourly_limiter.hit(str(user_id)) is not None:
        _refuse(outcome, "the person added too many captures in the last hour")
        return
    try:
        async with session.begin_nested():
            session.add(CaptureReceipt(owner_id=user_id, message_key=key))
            capture = Capture(
                owner_id=user_id,
                title=message.subject or None,
                selection=message.text or None,
                client_name=CLIENT_NAME,
                sender=message.sender,
                message_id=message.message_id,
            )
            session.add(capture)
            await session.flush()
            for file in files:
                await service.add_file(session, capture, file)
    except IntegrityError:
        # The same message, delivered twice at once.
        outcome.duplicate += 1
        return
    outcome.kept += 1


def _external_id(message: mail.Mail, raw: bytes) -> str:
    if message.message_id and len(message.message_id) <= 255:
        return message.message_id
    return "mail:" + hashlib.sha256(raw).hexdigest()


def mail_item(message: mail.Mail, external_id: str, *, known: bool) -> Item:
    """The item a workspace address keeps of a message: its text and its routing fields."""
    sender = message.sender
    lines = [
        f"From: {message.sender_name} <{sender}>" if message.sender_name else f"From: {sender}"
    ]
    if message.addressed:
        lines.append("To: " + ", ".join(message.addressed))
    if message.date:
        lines.append(f"Date: {message.date:%Y-%m-%d %H:%M UTC}")
    names = [file.name for file in message.files]
    if names:
        lines.append("Attachments: " + ", ".join(names))
    body = "\n".join(lines) + "\n\n" + (message.text or "(no text)")
    return Item(
        external_id=external_id,
        type=ItemType.EMAIL,
        title=message.subject or "(no subject)",
        body=body,
        body_format="text",
        author=Author(name=message.sender_name or sender, external_id=sender) if sender else None,
        created_at=message.date,
        updated_at=message.date,
        # Held: kept at the top level, or waiting for a person, until someone decides.
        restricted=not known,
        metadata={
            "sender": sender or "",
            "sender_domain": message.sender_domain or "",
            "sender_known": known,
            "subject": message.subject,
            "recipients": list(message.addressed),
            "attachments": names,
            "has_attachments": bool(names),
        },
    )


async def _to_connection(
    session: AsyncSession,
    connection_id: uuid.UUID,
    message: mail.Mail,
    raw: bytes,
    outcome: Outcome,
) -> None:
    connection = await session.scalar(
        select(Connection).where(
            Connection.id == connection_id,
            Connection.connector_key == CONNECTOR,
            Connection.state.in_((ConnectionState.ACTIVE, ConnectionState.ERROR)),
            permissions.active_tenancy(Connection.workspace_id, Connection.project_id),
        )
    )
    if connection is None or not await engine.target_is_active(session, connection):
        outcome.refused += 1
        return
    try:
        config = EmailConfig.model_validate(connection.config)
    except ValidationError:
        outcome.refused += 1
        return
    known = config.allows(message.sender)
    if known and not mail.authenticated(message.authentication):
        # The From of an allowed sender is only believed when the receiving server says so.
        await engine.record_refusal(
            session,
            connection,
            Sentence(
                "connection.delivery.sender_unverified",
                "Refused: the receiving server did not verify the sender's address.",
            ),
        )
        outcome.refused += 1
        return
    if not known and config.unknown_senders == "refuse":
        sender = message.sender or "?"
        await engine.record_refusal(
            session,
            connection,
            Sentence(
                "connection.delivery.sender_refused",
                f"Refused mail from {sender}: the sender is not allowed.",
                {"sender": sender},
            ),
        )
        outcome.refused += 1
        return
    external_id = _external_id(message, raw)
    queued = await engine.queue_events(
        session,
        connection,
        [ItemUpsert(mail_item(message, external_id, known=known))],
        delivery_id=external_id,
    )
    if queued is None:
        outcome.duplicate += 1
    else:
        outcome.kept += 1


# --- Provider webhooks ------------------------------------------------------


def _secret(value: SecretStr | None) -> str | None:
    return value.get_secret_value() if value is not None and value.get_secret_value() else None


def webhook_secret() -> str | None:
    return _secret(get_settings().capture_mail_webhook_secret)


def shared_secret_matches(authorization: str | None, secret: str) -> bool:
    """A Bearer token, or basic authentication whose password is the secret."""
    scheme, _, value = (authorization or "").partition(" ")
    value = value.strip()
    if scheme.lower() == "bearer":
        given = value
    elif scheme.lower() == "basic":
        try:
            given = base64.b64decode(value, validate=True).decode().partition(":")[2]
        except (binascii.Error, UnicodeDecodeError):
            return False
    else:
        return False
    return hmac.compare_digest(given.encode(), secret.encode())


def resend_configured() -> bool:
    settings = get_settings()
    return bool(
        _secret(settings.capture_mail_resend_signing_secret)
        and _secret(settings.capture_mail_resend_api_key)
    )


def svix_fresh(headers: dict[str, str], *, now: float | None = None) -> bool:
    """Whether a request has the Svix headers and a timestamp within the tolerance: checked
    before its body is read."""
    timestamp = headers.get("svix-timestamp", "")
    if not (
        headers.get("svix-id")
        and headers.get("svix-signature")
        and timestamp.isascii()
        and timestamp.isdigit()
    ):
        return False
    current = time.time() if now is None else now
    return abs(current - int(timestamp)) <= SIGNATURE_TOLERANCE.total_seconds()


def svix_signed(
    secret: str, headers: dict[str, str], body: bytes, *, now: float | None = None
) -> bool:
    """Whether a request carries a valid Svix signature of ``body`` (how Resend signs)."""
    if not svix_fresh(headers, now=now):
        return False
    message_id = headers["svix-id"]
    timestamp = headers["svix-timestamp"]
    signatures = headers["svix-signature"]
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except binascii.Error:
        return False
    signed = f"{message_id}.{timestamp}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    return any(
        version == "v1" and hmac.compare_digest(signature, expected)
        for version, _, signature in (entry.partition(",") for entry in signatures.split())
    )


def resend_email_id(body: bytes) -> str | None:
    """The received message an ``email.received`` event names; None for any other event."""
    try:
        event = json.loads(body)
    except ValueError:
        return None
    if not isinstance(event, dict) or event.get("type") != "email.received":
        return None
    data = event.get("data")
    email_id = data.get("email_id") if isinstance(data, dict) else None
    if isinstance(email_id, str) and re.fullmatch(r"[A-Za-z0-9-]{1,100}", email_id):
        return email_id
    return None


class FetchFailed(Exception):
    """The message could not be read from the provider; the job tries again."""


async def _get(
    client: httpx.AsyncClient, url: str, *, headers: dict[str, str] | None = None
) -> bytes:
    """A body of at most :data:`mail.MAX_MAIL_BYTES`, redirects followed and checked again."""
    for _ in range(MAX_REDIRECTS + 1):
        try:
            net.check_url(url, allow=_PUBLIC_ONLY)
            async with client.stream("GET", url, headers=headers) as response:
                if response.is_redirect and (location := response.headers.get("location")):
                    url, headers = urljoin(url, location), None
                    continue
                if response.status_code != 200:
                    raise FetchFailed(f"The provider answered {response.status_code}")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > mail.MAX_MAIL_BYTES:
                        raise FetchFailed("The message is too large")
                return bytes(body)
        except net.BlockedDestination as exc:
            raise FetchFailed(f"The provider cannot be reached: {exc}") from exc
        except httpx.HTTPError as exc:
            raise FetchFailed("The provider could not be reached") from exc
    raise FetchFailed("The provider redirects too many times")


def _results(value: Any) -> dict[str, str] | None:
    """The authentication results Resend reports, as ``mail.authentication`` reads them.

    Resend does not say which domain SPF and DKIM checked, so only its DMARC verdict can
    vouch for the From address; their passes count as unaligned.
    """
    if not isinstance(value, dict):
        return None
    results = {}
    for method in ("spf", "dkim", "dmarc"):
        result = value.get(method)
        if isinstance(result, dict):
            result = result.get("result") or result.get("status")
        if isinstance(result, str):
            result = result.lower()
            results[method] = mail.UNALIGNED if result == "pass" and method != "dmarc" else result
    return results or None


async def fetch_resend(
    email_id: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[bytes, list[str], dict[str, str] | None]:
    """The raw message Resend received, its envelope recipients and how it judged it."""
    api_key = _secret(get_settings().capture_mail_resend_api_key)
    if api_key is None:
        raise FetchFailed("Resend is not set up")
    async with (
        asyncio.timeout(FETCH_TIMEOUT),
        httpx.AsyncClient(
            transport=transport or net.guarded_transport(_PUBLIC_ONLY),
            follow_redirects=False,
            trust_env=False,
            timeout=FETCH_TIMEOUT,
        ) as client,
    ):
        details = await _get(
            client,
            f"{RESEND_API}/emails/receiving/{quote(email_id, safe='')}",
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        )
        try:
            received = json.loads(details)
            download = received["raw"]["download_url"]
        except (ValueError, KeyError, TypeError) as exc:
            raise FetchFailed("The provider did not say where the message is") from exc
        if not isinstance(download, str):
            raise FetchFailed("The provider did not say where the message is")
        raw = await _get(client, download)
    listed = [
        value
        for field in ("to", "cc", "received_for")
        for value in (received.get(field) or [])
        if isinstance(value, str)
    ]
    recipients = [address for _, address in getaddresses(listed) if "@" in address]
    return raw, recipients, _results(received.get("authentication"))


async def receive_from_resend(
    session: AsyncSession,
    email_id: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Outcome:
    """Read a message Resend received and deliver it. The caller commits."""
    raw, recipients, results = await fetch_resend(email_id, transport=transport)
    return await deliver(session, raw, recipients=recipients, authentication=results)


# --- The mailbox ------------------------------------------------------------


def mailbox() -> tuple[ImapConfig, ImapSecrets] | None:
    """The IMAP mailbox to poll, from the settings; None when there is none."""
    settings = get_settings()
    password = _secret(settings.capture_mail_imap_password)
    if not (settings.capture_mail_imap_host and settings.capture_mail_imap_username and password):
        return None
    try:
        return (
            ImapConfig(
                host=settings.capture_mail_imap_host,
                port=settings.capture_mail_imap_port,
                security=settings.capture_mail_imap_security,
                username=settings.capture_mail_imap_username,
                folders=[settings.capture_mail_imap_folder],
            ),
            ImapSecrets(password=SecretStr(password)),
        )
    except ValidationError:
        logger.warning("The capture mailbox settings are not valid")
        return None


def _uids(client: imaplib.IMAP4, *criteria: str) -> list[int]:
    status, rows = client.uid("SEARCH", None, *criteria)
    if status != "OK":
        raise protocol_error()
    return sorted(int(uid) for uid in (rows[0] or b"").split())


def _fetch(client: imaplib.IMAP4, uid: int, query: str) -> list:
    status, rows = client.uid("FETCH", str(uid), f"({query})")
    if status != "OK":
        raise protocol_error()
    return rows


def read_mailbox(
    config: ImapConfig, secrets: ImapSecrets, cursor: dict[str, Any], *, limit: int = POLL_BATCH
) -> tuple[dict[str, Any], list[tuple[int, bytes]]]:
    """What arrived in the mailbox since ``cursor``, read-only, by UID, and the cursor after it.

    Blocking: run it in a thread. A message larger than :data:`mail.MAX_MAIL_BYTES` is
    passed over, and logged.
    """
    with imap_session(config, secrets) as client:
        wire = selected(client, config)[config.folders[0]]
        validity, _ = examine(client, wire)
        if cursor.get("uidvalidity") == validity:
            last = int(cursor.get("last_uid", 0))
            uids = _uids(client, "UID", f"{last + 1}:*")
        else:
            last = 0
            day = datetime.now(UTC) - FIRST_POLL_WINDOW
            uids = _uids(client, "SINCE", f"{day.day:02}-{imaplib.Months[day.month]}-{day.year}")
        # "n:*" names the last message even when its UID is below n.
        uids = [uid for uid in uids if uid > last][:limit]
        messages = []
        for uid in uids:
            rows = _fetch(client, uid, "RFC822.SIZE")
            info = b" ".join(row if isinstance(row, bytes) else row[0] for row in rows if row)
            size = re.search(rb"RFC822\.SIZE (\d+)", info)
            if size is None or int(size[1]) > mail.MAX_MAIL_BYTES:
                logger.warning("Message %s of the capture mailbox is too large: passed over", uid)
                continue
            raw = next(
                (row[1] for row in _fetch(client, uid, "BODY.PEEK[]") if isinstance(row, tuple)),
                None,
            )
            if raw is None:
                logger.warning("Message %s of the capture mailbox has no body: passed over", uid)
                continue
            messages.append((uid, raw))
        return {"uidvalidity": validity, "last_uid": uids[-1] if uids else last}, messages


type Reader = Callable[
    [ImapConfig, ImapSecrets, dict[str, Any]], tuple[dict[str, Any], list[tuple[int, bytes]]]
]


async def poll_mailbox(session: AsyncSession, *, read: Reader = read_mailbox) -> int:
    """Deliver what arrived in the capture mailbox since the last poll; how many messages.

    One poll at a time on the instance. The caller commits. The cursor stops before a
    message that could not be delivered, so the next poll tries it again, up to
    :data:`MAX_DELIVERY_ATTEMPTS` polls; Message-IDs keep a retry from adding it twice.
    """
    found = mailbox()
    if found is None or service.mail_domain() is None:
        return 0
    if not await session.scalar(
        select(func.pg_try_advisory_xact_lock(func.hashtextextended(_POLL_LOCK, 0)))
    ):
        return 0
    config, secrets = found
    cursor = await instance_settings.get_value(session, IMAP_CURSOR_KEY) or {}
    try:
        after, messages = await asyncio.to_thread(read, config, secrets, cursor)
    except ConnectorError as exc:
        logger.warning("The capture mailbox could not be read: %s", exc)
        return 0
    delivered = 0
    for uid, raw in messages:
        try:
            async with session.begin_nested():
                await deliver(session, raw)
        except Exception:
            attempts = cursor.get("attempts", 0) + 1 if cursor.get("failed_uid") == uid else 1
            if attempts < MAX_DELIVERY_ATTEMPTS:
                logger.exception(
                    "Message %s of the capture mailbox could not be delivered: tried again "
                    "at the next poll",
                    uid,
                )
                after = {
                    "uidvalidity": after["uidvalidity"],
                    "last_uid": uid - 1,
                    "failed_uid": uid,
                    "attempts": attempts,
                }
                break
            # One message that can never be kept does not hold back the others for good.
            logger.exception(
                "Message %s of the capture mailbox could not be delivered in %s polls: passed over",
                uid,
                attempts,
            )
            continue
        delivered += 1
    await instance_settings.set_value(session, IMAP_CURSOR_KEY, after)
    return delivered
