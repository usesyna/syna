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
* :func:`compose`: an :class:`Email` from the one template (the sheet of the app on its
  canvas: a heading, a list of items and a button, then a footer), as plain text and as HTML
  for light and dark mode. It takes the colours and the typefaces of the instance when it is
  sent. No tracking: the only remote content is the logo of the web app and the web fonts.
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
    "typeset",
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

_SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
_DISPLAY = f"'Bricolage Grotesque',{_SANS}"
_BODY = f"Figtree,{_SANS}"
_FONTS = "https://fonts.googleapis.com/css2?{families}&amp;display=swap"
_FONT_LINK = '<link href="{}" rel="stylesheet">'
_FIGTREE = "family=Figtree:wght@400;500;600;700"
_WEB_FONTS = _FONT_LINK.format(
    _FONTS.format(families=f"family=Bricolage+Grotesque:opsz,wght@12..96,600..700&amp;{_FIGTREE}")
)

# The light colors are inline; these classes override them in dark mode.
_STYLE = """
@media (prefers-color-scheme: dark) {
.em-bg { background-color: #0B110F !important; background-image:
  linear-gradient(165deg,#14342B 0%,#0B110F 45%,#0E1E19 100%) !important; }
.em-card { background: #151D1A !important; border-color: #26322D !important;
  box-shadow: none !important; }
.em-head { background-color: #151D1A !important; background-image:
  linear-gradient(180deg,#17392F 0%,#151D1A 100%) !important; }
.em-fg { color: #E7EEE9 !important; }
.em-muted { color: #B5C2BB !important; }
.em-subtle { color: #8E9C95 !important; }
.em-foot, .em-foot a { color: #A3B1AA !important; }
.em-rule { border-color: #26322D !important; }
.em-soft { background: #1A2320 !important; border-color: #26322D !important; }
.em-btn { background: #1B7F65 !important; }
.em-mark { background: #13322A !important; color: #74D1B5 !important; }
.em-link { color: #74D1B5 !important; }
}
@media (max-width: 480px) {
.em-out { padding: 24px 12px 32px !important; }
.em-pad { padding-left: 22px !important; padding-right: 22px !important; }
.em-title { font-size: 26px !important; }
}
"""

# The colours of initials, as in the app (``--identity-*``): the same in every palette.
_IDENTITIES = ("#24735E", "#B8456F", "#8F6410", "#4F5BBF", "#A9502F", "#4E6272")

_STRONG = '<b class="em-fg" style="font-weight:600;color:#17221E;">'
_TABLE = 'role="presentation" cellpadding="0" cellspacing="0" border="0"'


@dataclass(frozen=True, slots=True)
class Person:
    """Someone shown with their initials, or a thing (a task, a page) shown with a ``mark``."""

    name: str
    mark: str = ""


@dataclass(frozen=True, slots=True)
class Place:
    """The workspace an e-mail is about, with its emoji when it has one."""

    name: str
    icon: str | None = None

    def __str__(self) -> str:
        return f"{self.icon} {self.name}" if self.icon else self.name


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


def _identity(name: str) -> str:
    """The colour of a name, picked as the app does (``identityFor`` in Avatar.tsx)."""
    value = 0
    for char in name:
        value = (value * 31 + ord(char)) & 0xFFFFFFFF
    return _IDENTITIES[value % len(_IDENTITIES)]


def _box(cls: str, size: int, radius: int, font: float, style: str, content: str) -> str:
    return (
        f'<div class="{cls}" style="width:{size}px;height:{size}px;border-radius:{radius}px;'
        f"text-align:center;line-height:{size}px;font-size:{round(size * font)}px;"
        f'font-weight:700;{style}">{_e(content)}</div>'
    )


def _avatar(person: Person, size: int) -> str:
    if person.mark:
        style = "background:#D9EAE2;color:#0D5C4B;"
        return _box("em-mark", size, size // 4, 0.46, style, person.mark)
    style = f"background:{_identity(person.name)};color:#FFFFFF;"
    return _box("em-av", size, size, 0.4, style, initials(person.name))


def _tile(place: Place, size: int) -> str:
    # An icon is an emoji, but the API takes any short text.
    if place.icon and not re.search(r"\w\w", place.icon):
        style = "background:#FFFFFF;box-shadow:0 0 0 1px rgba(16,38,30,.09);"
        return _box("em-soft", size, size // 4, 0.56, style, place.icon)
    style = f"background:{_identity(place.name)};color:#FFFFFF;"
    return _box("em-tile", size, size // 4, 0.42, style, initials(place.name)[:1])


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


def _button(label: str, link: str, *, wide: bool) -> str:
    return (
        f"<table {_TABLE}{' width="100%"' if wide else ''}><tr>"
        '<td class="em-btn" align="center" style="background:#0D5C4B;border-radius:6px;'
        'box-shadow:0 1px 2px rgba(16,38,30,.22);">'
        f'<a href="{_e(link)}" style="display:block;padding:11px 18px;font-size:15px;'
        f'line-height:18px;font-weight:600;text-decoration:none;color:#F3FAF7;">{_e(label)}</a>'
        "</td></tr></table>"
    )


def _item_html(item: Item, *, first: bool, alone: bool, opened: str | None) -> str:
    """One row, like a message in the app. Alone, the title already says what happened and the
    button may open the same place (``opened``)."""
    phrase = (
        ""
        if alone
        else f' <span class="em-muted" style="font-weight:400;color:#44524C;">'
        f"{_e(item.phrase)}</span>"
    )
    time = (
        '<span class="em-subtle" style="font-size:12.5px;font-weight:400;color:#5C6A63;'
        f'white-space:nowrap;">&nbsp; {_e(item.time)}</span>'
        if item.time
        else ""
    )
    quote = (
        '<div class="em-quote em-fg" style="margin-top:3px;font-size:15.5px;line-height:1.5;'
        f'color:#17221E;white-space:pre-wrap;">{_e(item.quote)}</div>'
        if item.quote
        else ""
    )
    link = (
        f'<div style="margin-top:7px;"><a href="{_e(item.link[1])}" class="em-link" '
        'style="font-size:13.5px;font-weight:600;text-decoration:none;color:#0D5C4B;">'
        f"{_e(item.link[0])}</a></div>"
        if item.link and not (alone and item.link[1] == opened)
        else ""
    )
    align = "top" if quote or link else "middle"
    rule = "" if first else "border-top:1px solid #DDE5DF;"
    return (
        f'<table {_TABLE} width="100%"><tr>'
        f'<td class="em-rule" width="36" style="{rule}padding:18px 0;vertical-align:{align};">'
        f"{_avatar(item.person, 36)}</td>"
        f'<td class="em-rule" style="{rule}padding:18px 0 18px 12px;vertical-align:{align};">'
        '<div class="em-fg" style="font-size:15px;line-height:1.35;font-weight:600;'
        f'color:#17221E;">{_e(item.person.name)}{phrase}{time}</div>{quote}{link}</td>'
        "</tr></table>"
    )


def _head_html(
    title: str,
    workspace: Place | None,
    sender: tuple[Person, str] | None,
    subtitle_strong: str,
    count: int,
) -> str:
    """The top of the sheet: where it happened (a list) or who and which workspace, the title."""
    parts = []
    if workspace is not None and count:
        where = (
            ' &nbsp;/&nbsp; <b class="em-fg" style="font-weight:600;color:#17221E;">'
            f"{_e(subtitle_strong)}</b>"
            if subtitle_strong
            else ""
        )
        badge = (
            '<td align="right" style="vertical-align:middle;"><span style="display:inline-block;'
            "min-width:22px;border-radius:22px;background:#F0593A;color:#2A0D05;"
            f'text-align:center;font-size:12.5px;line-height:22px;font-weight:700;">{count}</span>'
            "</td>"
            if count > 1
            else ""
        )
        parts.append(
            f'<table {_TABLE} width="100%" style="margin:0 0 20px;"><tr>'
            f'<td width="26" style="vertical-align:middle;">{_tile(workspace, 26)}</td>'
            '<td class="em-muted" style="padding-left:10px;vertical-align:middle;font-size:14px;'
            f'line-height:20px;color:#44524C;">{_e(workspace.name)}{where}</td>{badge}'
            "</tr></table>"
        )
    else:
        faces = [_avatar(sender[0], 52)] if sender is not None else []
        if workspace is not None:
            faces.append(_tile(workspace, 52))
        if faces:
            cells = "".join(f'<td style="padding-right:8px;">{face}</td>' for face in faces)
            parts.append(f'<table {_TABLE} style="margin:0 0 20px;"><tr>{cells}</tr></table>')
    parts.append(
        f'<h1 class="em-fg em-title" style="margin:0;font-family:{_DISPLAY};font-size:30px;'
        f'line-height:1.15;font-weight:700;letter-spacing:-0.025em;color:#17221E;">{_e(title)}</h1>'
    )
    if sender is not None:
        parts.append(
            '<p class="em-muted" style="margin:8px 0 0;font-size:16px;line-height:1.45;'
            f'color:#44524C;">{_STRONG}{_e(sender[0].name)}</b> {_e(sender[1])}</p>'
        )
    return "".join(parts)


def _html(
    *,
    language: str,
    title: str,
    preheader: str,
    workspace: Place | None,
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
    brand = (
        f'<table {_TABLE}><tr><td style="vertical-align:middle;">'
        f'<img src="{_e(base)}/email-logo.png" width="28" height="28" alt="" '
        'style="display:block;border:0;border-radius:7px;"></td>'
        f'<td class="em-fg" style="vertical-align:middle;padding-left:9px;font-family:{_DISPLAY};'
        'font-size:18px;font-weight:600;letter-spacing:-0.01em;color:#17221E;">Syna</td>'
        "</tr></table>"
    )
    parts = []
    # The line above the title already names the place.
    if subtitle and not (workspace is not None and items and subtitle_strong):
        parts.append(
            '<p class="em-subtle" style="margin:0 0 20px;font-size:14px;line-height:1.5;'
            f'color:#5C6A63;">{_rich(subtitle, subtitle_strong, _STRONG)}</p>'
        )
    for paragraph in paragraphs:
        parts.append(
            '<p class="em-muted" style="margin:0 0 20px;font-size:15.5px;line-height:1.55;'
            f'color:#44524C;white-space:pre-wrap;">{_e(paragraph)}</p>'
        )
    if info is not None:
        parts.append(
            f'<table {_TABLE} width="100%" style="margin:0 0 22px;"><tr><td class="em-soft" '
            'style="background:#F2F6F2;border:1px solid #DDE5DF;border-radius:8px;'
            'padding:13px 16px;font-size:14px;line-height:1.5;">'
            f'<span class="em-fg" style="font-weight:600;color:#17221E;">{_e(info[0])}</span><br>'
            f'<span class="em-muted" style="color:#44524C;">{_e(info[1])}</span></td></tr></table>'
        )
    alone = len(items) == 1
    opened = action[1] if action is not None else None
    parts.extend(
        _item_html(item, first=index == 0, alone=alone, opened=opened)
        for index, item in enumerate(items)
    )
    if action is not None:
        # The link of the only item opens the same place, and says better what one does there.
        only = items[0].link if alone else None
        label = only[0] if only and only[1] == action[1] else action[0]
        parts.append(
            f'<div style="margin:{8 if items else 0}px 0 0;">'
            f"{_button(label, action[1], wide=sender is not None)}</div>"
        )
    if note or note_link:
        fallback = (
            f'<br><a href="{_e(note_link)}" class="em-link" style="color:#0D5C4B;'
            f'text-decoration:none;word-break:break-all;">{_e(_short(note_link))}</a>'
            if note_link
            else ""
        )
        parts.append(
            '<p class="em-subtle" style="margin:16px 0 0;font-size:13px;line-height:1.55;'
            f'color:#5C6A63;">{_rich(note, note_strong, "<b>")}{fallback}</p>'
        )
    links = " &nbsp;&nbsp; ".join(
        f'<a href="{_e(url)}" style="font-weight:500;text-decoration:underline;color:#44524C;">'
        f"{_e(label)}</a>"
        for label, url in footer_links
    )
    small = "<br>".join(
        part for part in (_e(footer).replace("\n", "<br>"), links, _e(_host())) if part
    )
    head = _head_html(title, workspace, sender, subtitle_strong, len(items))
    body = (
        f'<tr><td class="em-pad" style="padding:6px 32px 32px;">{"".join(parts)}</td></tr>'
        if parts
        else ""
    )
    return (
        f'<!doctype html>\n<html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="supported-color-schemes" content="light dark">'
        f"<title>{_e(title)}</title>{_WEB_FONTS}<style>{_STYLE}</style></head>\n"
        f'<body class="em-bg" style="margin:0;padding:0;background-color:#D9E5DD;'
        f'font-family:{_BODY};">{hidden}'
        f'<table {_TABLE} width="100%" class="em-bg" style="background-color:#D9E5DD;'
        'background-image:linear-gradient(165deg,#F1F5F2 0%,#D9E5DD 42%,#B9D0C4 100%);"><tr>'
        '<td align="center" class="em-out" style="padding:36px 20px 44px;">'
        f'<table {_TABLE} width="100%" style="max-width:560px;">'
        f'<tr><td align="left" style="padding:0 4px 18px;font-family:{_BODY};">{brand}</td></tr>'
        '<tr><td class="em-card" align="left" style="background:#FCFDFB;border:1px solid #CBD7CE;'
        "border-radius:16px;box-shadow:0 1px 2px rgba(16,38,30,.06),"
        f'0 14px 32px -18px rgba(16,38,30,.3);font-family:{_BODY};">'
        f'<table {_TABLE} width="100%"><tr><td class="em-pad em-head" style="padding:30px 32px '
        "14px;border-radius:15px 15px 0 0;background-color:#FCFDFB;"
        f'background-image:linear-gradient(180deg,#D9EAE2 0%,#FCFDFB 100%);">{head}</td></tr>'
        f"{body}</table></td></tr>"
        f'<tr><td class="em-foot" align="left" style="padding:18px 6px 0;font-family:{_BODY};'
        f'font-size:12.5px;line-height:1.7;color:#44524C;">{small}</td></tr>'
        "</table></td></tr></table></body></html>\n"
    )


def compose(
    to: str,
    subject: str,
    *,
    title: str,
    language: str = DEFAULT_LANGUAGE,
    preheader: str = "",
    workspace: Place | None = None,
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

    A sheet with an optional ``sender`` with a line, the ``title``, ``paragraphs``, an ``info``
    box of heading and text, a list of ``items``, the ``action`` button and a small ``note`` with
    an optional fallback link; below it a ``footer`` with links and the host. ``workspace`` is
    where it happened: above a list with ``subtitle_strong`` (the channel, the page), whose
    ``subtitle`` is then only in the plain text; otherwise next to the sender. ``from_name`` is the
    person on behalf of whom it is sent (shown as "<name> via Syna"). ``subtitle_strong`` and
    ``note_strong`` are parts of those texts shown in bold. Every value is text: it is
    escaped in the HTML. The only remote content is the logo, served by the web app, and the
    web fonts.
    """
    place = str(workspace) if workspace is not None and items else None
    text = [place, place and "", title, subtitle, ""]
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
            workspace=workspace,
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
    name = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029<>\"\\@,;:]+", " ", on_behalf_of)
    name = re.sub(r"\s+", " ", name).strip()[:60].strip()
    if not name:
        return sender()
    return formataddr((f"{name} via Syna", parseaddr(sender())[1]))


def _message(email: Email) -> EmailMessage:
    message = EmailMessage()
    message["From"] = _from(email.from_name)
    message["To"] = email.to
    # A subject is one line.
    message["Subject"] = " ".join(email.subject.split())[:200]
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


# The typefaces of the pairs an instance chooses (frontend/src/styles/fonts.css), for titles and
# for text, with what the web fonts are asked for. Syna's pair is the template as it is.
_PAIRS = {
    "inter": ("Inter,", "Inter,", "family=Inter:wght@400;500;600;700"),
    "editorial": (
        "Fraunces,Georgia,serif,",
        "Figtree,",
        f"family=Fraunces:opsz,wght@9..144,600..700&amp;{_FIGTREE}",
    ),
    "system": ("", "", ""),
}

_LINKED_FONTS = re.compile(r'<link href="https://fonts\.googleapis\.com/[^"]*" rel="stylesheet">')


def typeset(html_text: str, pair: str) -> str:
    """The HTML of an e-mail in the typefaces of ``pair``."""
    chosen = _PAIRS.get(pair)
    if chosen is None:
        return html_text
    display, text, families = chosen

    def reset(styled: re.Match[str]) -> str:
        return (
            styled.group(0)
            .replace("font-family:'Bricolage Grotesque',", f"font-family:{display}")
            .replace("font-family:Figtree,", f"font-family:{text}")
        )

    link = _FONT_LINK.format(_FONTS.format(families=families)) if families else ""
    return _LINKED_FONTS.sub(link, _STYLED.sub(reset, html_text), count=1)


async def _look() -> tuple[str, str]:
    async with SessionLocal() as session:
        settings = await instance_settings.get_settings(session)
        return settings.palette, settings.font_pair


async def send(email: Email) -> bool:
    """Send now. False when e-mail is off or the address never receives e-mail."""
    if not configured() or not deliverable(email.to):
        return False
    palette, pair = await _look()
    email = replace(email, html=typeset(paint(email.html, palette), pair))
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
