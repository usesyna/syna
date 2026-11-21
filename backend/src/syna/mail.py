"""E-mail: SMTP through the settings, one template, sending in the background.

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
* :func:`compose`: an :class:`Email` from the one template (logo band, card with an
  optional sender, a list of items and a button, footer), as plain text and as HTML for
  light and dark mode. No tracking: the only remote content is the logo of the web app
  and the web fonts.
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
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from hashlib import sha256
from typing import Protocol
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, jobs
from syna.config import get_settings
from syna.db import SessionLocal
from syna.instance import services
from syna.instance import settings as instance_settings
from syna.palette_colors import COLOURS

__all__ = [
    "Email",
    "Item",
    "MailError",
    "Person",
    "SmtpTransport",
    "compose",
    "configured",
    "deliverable",
    "enqueue",
    "format_date",
    "language_of",
    "paint",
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
    # The person it is sent on behalf of: the sender is shown as "<name> via Syna".
    from_name: str = ""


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

_TEXT = {
    "en": {
        "subject": "Syna test e-mail",
        "title": "E-mail works",
        "body": "This test e-mail shows that Syna can send e-mail with its SMTP settings.",
    },
    "it": {
        "subject": "Email di prova di Syna",
        "title": "L'email funziona",
        "body": "Questa email di prova mostra che Syna può inviare email con le impostazioni SMTP.",
    },
}

_SANS = "-apple-system,'Segoe UI',Helvetica,Arial,sans-serif"
_DISPLAY = f"'Bricolage Grotesque',{_SANS}"
_BODY = f"Figtree,{_SANS}"
_FONTS = (
    "https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600"
    "&amp;family=Figtree:wght@400;500;600&amp;display=swap"
)

# The light colors are inline; these classes override them in dark mode.
_STYLE = """
@media (prefers-color-scheme: dark) {
.em-bg { background: #0F1513 !important; }
.em-card { background: #151D1A !important; border-color: #26322D !important; }
.em-fg { color: #E6EEE9 !important; }
.em-muted { color: #B4C2BA !important; }
.em-subtle { color: #8FA097 !important; }
.em-rule { border-color: #26322D !important; }
.em-quote { background: #1B2622 !important; border-left-color: #1B7F65 !important;
  color: #E6EEE9 !important; }
.em-chip { background: #1B2622 !important; border-color: #26322D !important;
  color: #E6EEE9 !important; }
.em-btn { background: #1B7F65 !important; }
.em-link { color: #74D1B5 !important; }
.em-av1 { background: #13322A !important; color: #74D1B5 !important; }
.em-av2 { background: #3B1D14 !important; color: #FF8F73 !important; }
}
"""

# The two palettes of initials, light; the dark ones are in ``_STYLE``.
_AVATARS = (("em-av1", "#D9EAE2", "#0D5C4B"), ("em-av2", "#FCE4DC", "#B93A1B"))

_STRONG = '<b class="em-fg" style="color:#17221E;">'
_TABLE = 'role="presentation" cellpadding="0" cellspacing="0"'


@dataclass(frozen=True, slots=True)
class Person:
    """Someone shown with their initials. ``key`` (their id) picks the color, always the same."""

    name: str
    key: str = ""


@dataclass(frozen=True, slots=True)
class Item:
    """One entry of a list: who did what, when, with a quote and a link of its own."""

    person: Person
    phrase: str
    time: str = ""
    quote: str | None = None
    link: tuple[str, str] | None = None


def _e(value: str) -> str:
    return html.escape(value, quote=True)


def initials(name: str) -> str:
    words = name.split()
    letters = [words[0][0], words[-1][0]] if len(words) > 1 else [word[0] for word in words]
    return "".join(letters).upper() or "?"


def _avatar(person: Person, size: int, font: int) -> str:
    cls, background, color = _AVATARS[sha256(person.key.encode()).digest()[0] & 1]
    return (
        f'<div class="{cls}" style="width:{size}px;height:{size}px;border-radius:{size // 2}px;'
        f"background:{background};color:{color};text-align:center;line-height:{size}px;"
        f'font-size:{font}px;font-weight:600;">{_e(initials(person.name))}</div>'
    )


def _rich(text: str, strong: str, open_tag: str) -> str:
    """``text`` escaped, with the part ``strong`` in bold."""
    out = _e(text)
    if strong and _e(strong) in out:
        out = out.replace(_e(strong), f"{open_tag}{_e(strong)}</b>", 1)
    return out


def _short(link: str) -> str:
    shown = re.sub(r"^https?://", "", link)
    return shown if len(shown) <= 44 else shown[:40] + "…"


def _host() -> str:
    return urlsplit(get_settings().public_base_url).hostname or "localhost"


def _item_html(item: Item, last: bool) -> str:
    rich = bool(item.quote or item.link)
    pad = 16 if rich else 14
    valign = "top" if rich else "middle"
    border = "border-top:1px solid #E3EAE5;" + ("border-bottom:1px solid #E3EAE5;" if last else "")
    time = (
        ' <span class="em-subtle" style="font-size:12px;color:#5C6A63;">'
        f"&nbsp;{_e(item.time)}</span>"
        if item.time
        else ""
    )
    quote = (
        '<div class="em-quote" style="margin:8px 0;padding:9px 12px;background:#F2F6F2;'
        "border-left:3px solid #9FCDBD;border-radius:0 6px 6px 0;font-size:14.5px;"
        f'line-height:1.5;color:#17221E;white-space:pre-wrap;">{_e(item.quote)}</div>'
        if item.quote
        else ""
    )
    link = (
        f'<div style="margin-top:{0 if item.quote else 6}px;">'
        f'<a href="{_e(item.link[1])}" class="em-link" style="font-size:13px;font-weight:600;'
        f'text-decoration:none;color:#0D5C4B;">{_e(item.link[0])}</a></div>'
        if item.link
        else ""
    )
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'class="em-rule" style="{border}"><tr>'
        f'<td style="width:32px;padding:{pad}px 0;vertical-align:{valign};">'
        f"{_avatar(item.person, 32, 12)}</td>"
        f'<td style="padding:{pad}px 0 {pad}px 12px;vertical-align:{valign};">'
        f'<div class="em-fg" style="font-size:14px;line-height:1.4;color:#17221E;">'
        f'<b>{_e(item.person.name)}</b> <span class="em-muted" style="color:#44524C;">'
        f"{_e(item.phrase)}</span>{time}</div>{quote}{link}</td></tr></table>"
    )


def _html(
    *,
    language: str,
    title: str,
    preheader: str,
    band: str | None,
    sender: tuple[Person, str] | None,
    paragraphs: Sequence[str],
    info: tuple[str, str] | None,
    subtitle: str,
    subtitle_strong: str,
    items: Sequence[Item],
    action: tuple[str, str] | None,
    note: str,
    note_strong: str,
    note_link: str | None,
    footer: str,
    footer_links: Sequence[tuple[str, str]],
) -> str:
    base = get_settings().public_base_url.rstrip("/")
    hidden = (
        '<div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;'
        f'font-size:1px;line-height:1px;">{_e(preheader)}</div>'
        if preheader
        else ""
    )
    band_label = (
        f'<td class="em-subtle" style="vertical-align:middle;padding-left:10px;font-size:13px;'
        f'color:#8FA097;">{_e(band)}</td>'
        if band
        else ""
    )
    top = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:#17221E;"><tr><td style="padding:16px 24px;">'
        f"<table {_TABLE}><tr>"
        f'<td style="vertical-align:middle;"><img src="{_e(base)}/email-logo.png" width="24" '
        f'height="24" alt="Syna" style="display:block;border:0;"></td>'
        f'<td style="vertical-align:middle;padding-left:9px;font-family:{_DISPLAY};'
        f'font-size:16px;font-weight:600;color:#E6EEE9;">Syna</td>{band_label}'
        f"</tr></table></td></tr></table>"
    )
    parts = []
    if sender is not None:
        person, line = sender
        parts.append(
            f'<table {_TABLE} style="margin-bottom:18px;"><tr>'
            f'<td style="width:40px;vertical-align:middle;">{_avatar(person, 40, 14)}</td>'
            f'<td style="padding-left:12px;vertical-align:middle;">'
            f'<div class="em-fg" style="font-size:15px;font-weight:600;line-height:1.3;'
            f'color:#17221E;">{_e(person.name)}</div>'
            f'<div class="em-subtle" style="font-size:13px;line-height:1.3;color:#5C6A63;">'
            f"{_e(line)}</div></td></tr></table>"
        )
    big = "26px" if sender is not None else "24px"
    parts.append(
        f'<h1 class="em-fg" style="margin:0 0 {"4px" if subtitle else "10px"};'
        f"font-family:{_DISPLAY};font-size:{big};line-height:1.2;font-weight:600;"
        f'letter-spacing:-0.015em;color:#17221E;">{_e(title)}</h1>'
    )
    if subtitle:
        parts.append(
            '<p class="em-subtle" style="margin:0 0 20px;font-size:13.5px;line-height:1.5;'
            f'color:#5C6A63;">{_rich(subtitle, subtitle_strong, _STRONG)}</p>'
        )
    for paragraph in paragraphs:
        parts.append(
            f'<p class="em-muted" style="margin:0 0 20px;font-size:15px;line-height:1.55;'
            f'color:#44524C;white-space:pre-wrap;">{_e(paragraph)}</p>'
        )
    if info is not None:
        parts.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'class="em-chip" style="background:#F2F6F2;border:1px solid #DDE5DF;'
            f'border-radius:8px;margin:0 0 24px;"><tr><td style="padding:12px 14px;'
            f'font-size:13.5px;line-height:1.45;">'
            f'<span class="em-fg" style="font-weight:600;color:#17221E;">{_e(info[0])}</span><br>'
            f'<span class="em-muted" style="color:#44524C;">{_e(info[1])}</span>'
            f"</td></tr></table>"
        )
    parts.extend(_item_html(item, index == len(items) - 1) for index, item in enumerate(items))
    if action is not None:
        parts.append(
            f'<table {_TABLE} style="margin:{22 if items else 0}px 0 0;"><tr>'
            f'<td class="em-btn" style="background:#0D5C4B;border-radius:8px;">'
            f'<a href="{_e(action[1])}" style="display:inline-block;padding:12px 20px;'
            f"font-size:15px;font-weight:600;text-decoration:none;color:#FFFFFF;"
            f'">{_e(action[0])}</a></td></tr></table>'
        )
    if note or note_link:
        fallback = (
            f' <a href="{_e(note_link)}" class="em-link" style="color:#0D5C4B;'
            f'word-break:break-all;">{_e(_short(note_link))}</a>'
            if note_link
            else ""
        )
        parts.append(
            f'<p class="em-subtle" style="margin:14px 0 0;font-size:12.5px;line-height:1.5;'
            f'color:#5C6A63;">{_rich(note, note_strong, "<b>")}{fallback}</p>'
        )
    links = " &nbsp;·&nbsp; ".join(
        f'<a href="{_e(url)}" class="em-link" style="text-decoration:none;color:#0D5C4B;">'
        f"{_e(label)}</a>"
        for label, url in footer_links
    )
    small = "<br>".join(part for part in (_e(footer).replace("\n", "<br>"), links) if part)
    foot = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        f'<td class="em-rule em-subtle" style="border-top:1px solid #E3EAE5;'
        f'padding:14px 28px 18px;font-size:12px;line-height:1.55;color:#5C6A63;">'
        f"{small}</td></tr></table>"
        if small
        else ""
    )
    return (
        f'<!doctype html>\n<html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="supported-color-schemes" content="light dark">'
        f"<title>{_e(title)}</title>"
        f'<link href="{_FONTS}" rel="stylesheet"><style>{_STYLE}</style></head>\n'
        f'<body class="em-bg" style="margin:0;padding:0;background:#EEF3EF;font-family:{_BODY};">'
        f"{hidden}"
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="em-bg" '
        'style="background:#EEF3EF;"><tr><td align="center" style="padding:36px 16px 32px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:520px;"><tr>'
        '<td class="em-card" style="background:#FCFDFB;border:1px solid #DDE5DF;'
        f'border-radius:12px;overflow:hidden;font-family:{_BODY};">{top}'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        f'<td style="padding:28px 28px 28px;">{"".join(parts)}</td></tr></table>{foot}</td></tr>'
        '<tr><td class="em-subtle" style="padding:16px 8px 0;text-align:center;font-size:11.5px;'
        f'line-height:1.5;color:#5C6A63;">Syna · {_e(_host())}</td></tr>'
        "</table></td></tr></table></body></html>\n"
    )


def compose(
    to: str,
    subject: str,
    *,
    title: str,
    language: str = DEFAULT_LANGUAGE,
    preheader: str = "",
    band: str | None = None,
    sender: tuple[Person, str] | None = None,
    from_name: str = "",
    paragraphs: Sequence[str] = (),
    info: tuple[str, str] | None = None,
    subtitle: str = "",
    subtitle_strong: str = "",
    items: Sequence[Item] = (),
    action: tuple[str, str] | None = None,
    note: str = "",
    note_strong: str = "",
    note_link: str | None = None,
    footer: str = "",
    footer_links: Sequence[tuple[str, str]] = (),
    headers: dict[str, str] | None = None,
) -> Email:
    """An e-mail from the one template, as plain text and as HTML for light and dark mode.

    A band with the logo (and ``band``, a name next to it), the card (an optional ``sender``
    with a line, the ``title``, a ``subtitle``, ``paragraphs``, an ``info`` box of heading and
    text, a list of ``items``, the ``action`` button and a small ``note`` with an optional
    fallback link), a ``footer`` with links, and the line "Syna · host". ``from_name`` is the
    person on behalf of whom it is sent (shown as "<name> via Syna"). ``subtitle_strong`` and
    ``note_strong`` are parts of those texts shown in bold. Every value is text: it is
    escaped in the HTML. The only remote content is the logo, served by the web app, and the
    web fonts.
    """
    text = [band, band and "", title, subtitle, ""]
    if sender is not None:
        text += [f"{sender[0].name} {sender[1]}", ""]
    text += [f"{paragraph}\n" for paragraph in paragraphs]
    if info is not None:
        text += [info[0], f"{info[1]}\n"]
    for item in items:
        when = f" ({item.time})" if item.time else ""
        text.append(f"* {item.person.name} {item.phrase}{when}")
        if item.quote:
            text += [f"  > {line}" for line in item.quote.splitlines()]
        if item.link:
            text.append(f"  {item.link[0]}: {item.link[1]}")
    if items:
        text.append("")
    if action is not None:
        text += [action[0], action[1], ""]
    # The fallback link of the note is the one of the button: once in plain text is enough.
    fallback = note_link if action is None or note_link != action[1] else None
    if note or fallback:
        text += [" ".join(part for part in (note, fallback) if part), ""]
    text.append("--")
    if footer:
        text.append(footer)
    text += [f"{label}: {url}" for label, url in footer_links]
    text.append(f"Syna · {_host()}")
    return Email(
        to=to,
        subject=subject,
        text=re.sub(r"\n{3,}", "\n\n", "\n".join(line for line in text if line is not None))
        .lstrip("\n")
        .rstrip()
        + "\n",
        html=_html(
            language=language_of(language),
            title=title,
            preheader=preheader,
            band=band,
            sender=sender,
            paragraphs=paragraphs,
            info=info,
            subtitle=subtitle,
            subtitle_strong=subtitle_strong,
            items=items,
            action=action,
            note=note,
            note_strong=note_strong,
            note_link=note_link,
            footer=footer,
            footer_links=footer_links,
        ),
        headers=dict(headers or {}),
        from_name=from_name,
    )


def test_message(to: str, language: str) -> Email:
    """The e-mail of ``syna mail test`` and of the test action of instance admins."""
    text = _TEXT[language_of(language)]
    return compose(
        to,
        text["subject"],
        language=language,
        title=text["title"],
        paragraphs=[text["body"]],
    )


def _from(on_behalf_of: str) -> str:
    """The configured sender; with a name, its display name becomes "<name> via Syna"."""
    name = re.sub(r"[\x00-\x1f\x7f<>\"\\@,;:]+", " ", on_behalf_of)
    name = re.sub(r"\s+", " ", name).strip()[:60].strip()
    if not name:
        return sender()
    return formataddr((f"{name} via Syna", parseaddr(sender())[1]))


def _message(email: Email) -> EmailMessage:
    message = EmailMessage()
    message["From"] = _from(email.from_name)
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


_HEX = re.compile(r"#[0-9A-Fa-f]{6}\b")
# The colours of the template are in ``style`` attributes and in its ``<style>`` block; what people
# wrote is escaped and never is one of them, so a hex code in a text stays what it was.
_STYLED = re.compile(r'<style\b[^>]*>.*?</style>|\sstyle="[^"]*"', re.DOTALL | re.IGNORECASE)


def paint(html_text: str, palette: str) -> str:
    """The HTML of an e-mail with the colours of ``palette``; pine is the template as it is."""
    colours = COLOURS.get(palette)
    if not colours:
        return html_text

    def recolour(styled: re.Match[str]) -> str:
        return _HEX.sub(
            lambda hex_: colours.get(hex_.group(0).upper(), hex_.group(0)), styled.group(0)
        )

    return _STYLED.sub(recolour, html_text)


async def _palette() -> str:
    async with SessionLocal() as session:
        return (await instance_settings.get_settings(session)).palette


async def send(email: Email) -> bool:
    """Send now. False when e-mail is off or the address never receives e-mail."""
    if not configured() or not deliverable(email.to):
        return False
    email = replace(email, html=paint(email.html, await _palette()))
    await _transport.deliver(_message(email))
    return True


async def enqueue(
    session: AsyncSession,
    email: Email,
    *,
    invitation: tuple[uuid.UUID, str] | None = None,
) -> bool:
    """Send in the background once the caller commits. False when nothing will be sent."""
    if not configured() or not deliverable(email.to):
        return False
    args = {"envelope": crypto.encrypt(json.dumps(asdict(email)))}
    if invitation is not None:
        invite_id, token_hash = invitation
        args.update(invite_id=str(invite_id), token_hash=token_hash)
    await jobs.enqueue(session, SEND_TASK, **args)
    return True


def open_envelope(envelope: str) -> Email:
    """Read the message stored by :func:`enqueue`."""
    return Email(**json.loads(crypto.decrypt(envelope)))
