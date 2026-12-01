"""Reading an inbound mail: who sent it, to which capture addresses, its text and its files.

Everything here is untrusted: the text of a mail is content, kept and shown, never
followed as instructions. Parsing is bounded: the raw message is at most
:data:`MAX_MAIL_BYTES`, the text is cut at :data:`MAX_TEXT_CHARS`, and at most
:data:`MAX_FILES` files are kept.
"""

import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

from syna_connector_imap.text import html_to_text

from syna.storage.service import safe_content_type, safe_file_name

MAX_MAIL_BYTES = 40 * 2**20
MAX_TEXT_CHARS = 100_000
MAX_FILES = 20
LOCAL_PART = "capture"
# Lowercase letters and digits without the look-alikes: a token survives mail clients that
# change the case of an address, and reads well aloud. 24 of them hold about 120 bits.
_TOKEN_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
TOKEN_LENGTH = 24
# Where the receiving servers write who the message was delivered to, besides To and Cc.
_RECIPIENT_HEADERS = (
    "Delivered-To",
    "X-Original-To",
    "Envelope-To",
    "X-Envelope-To",
    "X-Forwarded-To",
    "To",
    "Cc",
)
_AUTH_RESULT = re.compile(r"\b(spf|dkim|dmarc)\s*=\s*([a-z]+)", re.IGNORECASE)


def new_token() -> str:
    return "".join(secrets.choice(_TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))


def address(token: str, domain: str) -> str:
    return f"{LOCAL_PART}+{token}@{domain}"


def tokens_in(addresses: list[str], domain: str) -> list[str]:
    """The tokens of the capture addresses of ``domain`` among ``addresses``, in order."""
    pattern = re.compile(
        rf"{LOCAL_PART}\+([{_TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})@{re.escape(domain)}",
        re.IGNORECASE,
    )
    found = [match[1].lower() for value in addresses if (match := pattern.fullmatch(value))]
    return list(dict.fromkeys(found))


@dataclass(frozen=True, slots=True)
class MailFile:
    name: str
    content_type: str
    data: bytes


@dataclass(slots=True)
class Mail:
    sender: str | None
    sender_name: str | None
    subject: str
    # Every address the message names as a recipient, the envelope ones included.
    recipients: list[str]
    # The addresses of To and Cc alone, as the routing fields show them.
    addressed: list[str]
    text: str
    files: list[MailFile]
    message_id: str | None
    date: datetime | None
    # spf, dkim and dmarc as the receiving server judged them: pass, fail, none...
    authentication: dict[str, str] = field(default_factory=dict)
    # Files left out: beyond MAX_FILES.
    files_dropped: int = 0

    @property
    def sender_domain(self) -> str | None:
        return self.sender.rpartition("@")[2] if self.sender else None


class Unreadable(Exception):
    """The message is not a mail Syna can read."""


def _addresses(message: EmailMessage, names: tuple[str, ...]) -> list[str]:
    values = [str(value) for name in names for value in message.get_all(name, [])]
    return list(
        dict.fromkeys(
            address.strip().lower() for _, address in getaddresses(values) if "@" in address
        )
    )


def authentication(message: EmailMessage) -> dict[str, str]:
    """The results the server that received the message wrote, from its topmost
    ``Authentication-Results``. A forged one further down is never read; a forged one on
    top can only claim what a missing one would let through anyway."""
    header = message.get("Authentication-Results")
    if header is None:
        return {}
    results: dict[str, str] = {}
    for method, result in _AUTH_RESULT.findall(str(header)):
        method, result = method.lower(), result.lower()
        # Several DKIM signatures: one that passes is enough.
        if results.get(method) != "pass":
            results[method] = result
    return results


def authenticated(results: dict[str, str]) -> bool:
    """Whether the receiving server's judgement leaves the sender's address believable.

    A DMARC failure refuses; so do SPF and DKIM both judged and neither passing, unless
    DMARC passed. Without any result (a server that does not say) the mail is read.
    """
    if results.get("dmarc") == "fail":
        return False
    judged = [results[method] for method in ("spf", "dkim") if method in results]
    return not judged or "pass" in judged or results.get("dmarc") == "pass"


def _text(message: EmailMessage) -> str:
    body = message.get_body(preferencelist=("plain", "html"))
    if body is None:
        return ""
    try:
        content = body.get_content()
    except (LookupError, ValueError, AssertionError):
        payload = body.get_payload(decode=True) or b""
        content = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else ""
    if not isinstance(content, str):
        return ""
    if body.get_content_type() == "text/html":
        # A forwarded mail is the content: its quoted history is kept.
        content = html_to_text(content, trim=False)
    return content.replace("\r\n", "\n").strip()[:MAX_TEXT_CHARS]


def _files(message: EmailMessage) -> tuple[list[MailFile], int]:
    files: list[MailFile] = []
    dropped = 0
    for part in message.iter_attachments():
        content_type = part.get_content_type()
        name = part.get_filename()
        # Pictures of a signature or a layout, not files someone attached.
        if (
            content_type.startswith("image/")
            and not name
            and part.get_content_disposition() != "attachment"
        ):
            continue
        if content_type == "message/rfc822":
            inner = part.get_payload(0) if part.is_multipart() else None
            data = inner.as_bytes() if inner is not None else b""
            subject = str(inner.get("Subject", "")) if inner is not None else ""
            name = name or f"{subject or 'message'}.eml"
        else:
            payload = part.get_payload(decode=True)
            data = payload if isinstance(payload, bytes) else b""
        if len(files) >= MAX_FILES:
            dropped += 1
            continue
        files.append(MailFile(safe_file_name(name), safe_content_type(content_type), data))
    return files, dropped


def _date(message: EmailMessage) -> datetime | None:
    try:
        date = parsedate_to_datetime(str(message.get("Date", "")))
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    return date.astimezone(UTC) if date.tzinfo else date.replace(tzinfo=UTC)


def parse(raw: bytes) -> Mail:
    """Read a raw RFC 5322 message; raises :class:`Unreadable`."""
    if len(raw) > MAX_MAIL_BYTES:
        raise Unreadable("The message is too large")
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)
    except Exception as exc:  # The parser is lenient; anything left is a broken message.
        raise Unreadable("The message cannot be read") from exc
    assert isinstance(message, EmailMessage)
    if not message.keys():
        raise Unreadable("The message has no headers")
    try:
        name, sender = parseaddr(str(message.get("From", "")))
        subject = " ".join(str(message.get("Subject", "")).split())
        message_id = str(message.get("Message-ID", "")).strip() or None
        files, dropped = _files(message)
        return Mail(
            sender=sender.strip().lower() if "@" in sender else None,
            sender_name=name.strip() or None,
            subject=subject[:500],
            recipients=_addresses(message, _RECIPIENT_HEADERS),
            addressed=_addresses(message, ("To", "Cc")),
            text=_text(message),
            files=files,
            files_dropped=dropped,
            message_id=message_id[:255] if message_id else None,
            date=_date(message),
            authentication=authentication(message),
        )
    except Unreadable:
        raise
    except Exception as exc:
        raise Unreadable("The message cannot be read") from exc
