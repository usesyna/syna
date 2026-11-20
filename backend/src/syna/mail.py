"""E-mail: SMTP through the settings, one plain template, sending in the background.

E-mail is optional. Without ``SYNA_SMTP_HOST`` it is off: :func:`configured` is
false, ``GET /api/v1/instance`` reports the service ``email`` as not configured,
and every feature that would send something does nothing instead (an
invitation keeps its copyable link). Nothing is ever an error for the person.

Public API
----------
* :func:`configured`: whether e-mail is on.
* :func:`deliverable`: whether an address may receive e-mail at all. Reserved
  domains (``.example``, ``.test``, ``.invalid``, ``.localhost``, ``example.com``
  and its siblings) never do.
* :func:`language_of` and :func:`format_date`: the language of an e-mail (English or
  Italian) and dates written in it.
* :func:`compose`: an :class:`Email` from the one template: a title, a few
  paragraphs, an optional button and a footer, as plain text and as minimal
  HTML. No remote image, no tracking.
* :func:`enqueue`: send in the background, in the transaction of the caller,
  with retries (task ``mail.send``). The message is stored encrypted until it
  is sent: it can carry an invitation link.
* :func:`send`: send now (the test command, the test action, background jobs).
* :func:`set_transport`: replace the SMTP transport (tests use a recording one).
"""

import asyncio
import html
import json
import re
import smtplib
import ssl
from dataclasses import asdict, dataclass, field
from datetime import date
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from typing import Protocol
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, jobs
from syna.config import get_settings
from syna.instance import services

__all__ = [
    "Email",
    "MailError",
    "SmtpTransport",
    "compose",
    "configured",
    "deliverable",
    "enqueue",
    "format_date",
    "language_of",
    "send",
    "set_transport",
    "test_message",
]

SEND_TASK = "mail.send"

# Domains reserved for documentation and tests (RFC 2606, RFC 6761): never written to.
_RESERVED_TLDS = ("example", "test", "invalid", "localhost")
_RESERVED_DOMAINS = ("example.com", "example.net", "example.org")


class MailError(Exception):
    """The message could not be handed to the SMTP server."""


@dataclass(slots=True)
class Email:
    to: str
    subject: str
    text: str
    html: str
    headers: dict[str, str] = field(default_factory=dict)


class Transport(Protocol):
    async def deliver(self, message: EmailMessage) -> None: ...


def configured() -> bool:
    return bool(get_settings().smtp_host)


services.register("email", configured)


def deliverable(address: str) -> bool:
    _, email = parseaddr(address)
    domain = email.rpartition("@")[2].lower().rstrip(".")
    if not email or "@" not in email or not domain:
        return False
    if domain.rsplit(".", 1)[-1] in _RESERVED_TLDS:
        return False
    return not any(domain == name or domain.endswith(f".{name}") for name in _RESERVED_DOMAINS)


def sender() -> str:
    settings = get_settings()
    if settings.smtp_sender:
        return settings.smtp_sender
    host = urlsplit(settings.public_base_url).hostname or "localhost"
    return formataddr(("Syna", f"no-reply@{host}"))


# --- Language -------------------------------------------------------------------

LANGUAGES = ("en", "it")
DEFAULT_LANGUAGE = "en"

_MONTHS = {
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
    "it": [
        "gennaio",
        "febbraio",
        "marzo",
        "aprile",
        "maggio",
        "giugno",
        "luglio",
        "agosto",
        "settembre",
        "ottobre",
        "novembre",
        "dicembre",
    ],
}


def language_of(*preferred: str | None) -> str:
    """The first language of the list that e-mails are written in (``it``, ``it-IT``),
    English when none is."""
    for value in preferred:
        code = re.split(r"[-_]", (value or "").strip().lower())[0]
        if code in LANGUAGES:
            return code
    return DEFAULT_LANGUAGE


def format_date(value: date, language: str) -> str:
    """``27 novembre``, ``November 27``."""
    month = _MONTHS[language_of(language)][value.month - 1]
    if language_of(language) == "it":
        return f"{value.day} {month}"
    return f"{month} {value.day}"


# --- The template ---------------------------------------------------------------

_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{title}</title></head>
<body style="margin:0;padding:24px;background:#f6f6f4;color:#1c1c1a;\
font-family:-apple-system,'Segoe UI',Helvetica,Arial,sans-serif;font-size:15px;line-height:1.5">
<div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e4e4e0;\
border-radius:8px;padding:24px">
<h1 style="font-size:18px;margin:0 0 16px">{title}</h1>
{paragraphs}{action}
</div>
<p style="max-width:560px;margin:16px auto 0;color:#6b6b66;font-size:12px">{footer}</p>
</body></html>
"""


def compose(
    to: str,
    subject: str,
    *,
    title: str,
    paragraphs: list[str],
    action: tuple[str, str] | None = None,
    footer: str = "",
    footer_link: tuple[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> Email:
    """An e-mail from the one template. Every value is text: it is escaped in the HTML."""
    text = [title, "", *[f"{paragraph}\n" for paragraph in paragraphs]]
    if action is not None:
        text += [f"{action[0]}: {action[1]}", ""]
    if footer or footer_link:
        text.append("--")
        if footer:
            text.append(footer)
        if footer_link is not None:
            text.append(f"{footer_link[0]}: {footer_link[1]}")
    body = "".join(
        f'<p style="margin:0 0 12px;white-space:pre-wrap">{html.escape(paragraph)}</p>\n'
        for paragraph in paragraphs
    )
    button = ""
    if action is not None:
        button = (
            f'<p style="margin:20px 0 0"><a href="{html.escape(action[1], quote=True)}" '
            'style="display:inline-block;background:#1c1c1a;color:#ffffff;text-decoration:none;'
            f'padding:10px 16px;border-radius:6px">{html.escape(action[0])}</a></p>'
        )
    small = html.escape(footer)
    if footer_link is not None:
        link = (
            f'<a href="{html.escape(footer_link[1], quote=True)}" style="color:#6b6b66">'
            f"{html.escape(footer_link[0])}</a>"
        )
        small = f"{small} {link}" if small else link
    return Email(
        to=to,
        subject=subject,
        text="\n".join(text).strip() + "\n",
        html=_HTML.format(title=html.escape(title), paragraphs=body, action=button, footer=small),
        headers=dict(headers or {}),
    )


def test_message(to: str) -> Email:
    """The e-mail of ``syna mail test`` and of the test action of instance admins."""
    return compose(
        to,
        "Syna test e-mail",
        title="E-mail works",
        paragraphs=["This test e-mail shows that Syna can send e-mail with its SMTP settings."],
    )


def _message(email: Email) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender()
    message["To"] = email.to
    # A subject is one line.
    message["Subject"] = re.sub(r"[\r\n]+", " ", email.subject)[:200]
    message["Message-ID"] = make_msgid(domain=parseaddr(sender())[1].rpartition("@")[2] or None)
    message["Auto-Submitted"] = "auto-generated"
    for name, value in email.headers.items():
        message[name] = value
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    return message


# --- Transports -----------------------------------------------------------------


class SmtpTransport:
    """``smtplib`` in a thread, with the settings of the instance."""

    async def deliver(self, message: EmailMessage) -> None:
        await asyncio.to_thread(self._deliver, message)

    def _deliver(self, message: EmailMessage) -> None:
        settings = get_settings()
        timeout = settings.smtp_timeout_seconds
        context = ssl.create_default_context()
        try:
            if settings.smtp_tls == "tls":
                client: smtplib.SMTP = smtplib.SMTP_SSL(
                    settings.smtp_host, settings.smtp_port, timeout=timeout, context=context
                )
            else:
                client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
            with client:
                client.ehlo()
                if settings.smtp_tls == "starttls":
                    client.starttls(context=context)
                    client.ehlo()
                if settings.smtp_user:
                    password = settings.smtp_password
                    client.login(
                        settings.smtp_user, password.get_secret_value() if password else ""
                    )
                client.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            raise MailError(f"{type(exc).__name__}: {exc}") from exc


_transport: Transport = SmtpTransport()


def set_transport(transport: Transport) -> Transport:
    """Use another transport; returns the previous one."""
    global _transport
    previous, _transport = _transport, transport
    return previous


async def send(email: Email) -> bool:
    """Send now. False when e-mail is off or the address never receives e-mail."""
    if not configured() or not deliverable(email.to):
        return False
    await _transport.deliver(_message(email))
    return True


async def enqueue(session: AsyncSession, email: Email) -> bool:
    """Send in the background once the caller commits. False when nothing will be sent."""
    if not configured() or not deliverable(email.to):
        return False
    await jobs.enqueue(session, SEND_TASK, envelope=crypto.encrypt(json.dumps(asdict(email))))
    return True


async def send_envelope(envelope: str) -> None:
    """The task ``mail.send`` (declared in ``syna.notifications.tasks``)."""
    await send(Email(**json.loads(crypto.decrypt(envelope))))
