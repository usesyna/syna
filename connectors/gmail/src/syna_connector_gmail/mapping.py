"""Translation of Gmail threads into items: one conversation, one item."""

import base64
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import getaddresses, parseaddr
from typing import Any
from urllib.parse import quote

from syna_connector_sdk import Author, Item, ItemType

from .text import html_to_text, trim_reply

#: Messages never imported: unsent drafts, spam and trash.
HIDDEN_LABELS = frozenset({"DRAFT", "SPAM", "TRASH"})
#: Longest body kept, in characters; the rest is cut with a note.
MAX_CHARS = 200_000
SEPARATOR = "\n\n-----\n\n"

_CHARSET = re.compile(r"charset\s*=\s*\"?([^\";\s]+)", re.I)


@dataclass
class Message:
    """One message of a conversation, reduced to what a reader needs."""

    sender: str
    to: str
    cc: str
    subject: str
    date: datetime | None
    text: str
    attachments: list[str] = field(default_factory=list)


def visible_messages(thread: dict[str, Any]) -> list[dict[str, Any]]:
    """The messages of a thread that are imported: no draft, spam or trash."""
    return [
        message
        for message in thread.get("messages") or []
        if not HIDDEN_LABELS & set(message.get("labelIds") or [])
    ]


def headers(part: dict[str, Any]) -> dict[str, str]:
    """Headers of a message part by lowercase name (Gmail has already decoded them)."""
    return {h["name"].lower(): h.get("value") or "" for h in part.get("headers") or []}


def parts(part: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """A MIME part and every part nested in it, depth first."""
    yield part
    for child in part.get("parts") or []:
        yield from parts(child)


def is_body(part: dict[str, Any]) -> bool:
    """A text part that is the body, not an attached file."""
    return part.get("mimeType") in ("text/plain", "text/html") and not part.get("filename")


def decode_body(part: dict[str, Any]) -> str:
    data = (part.get("body") or {}).get("data") or ""
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    found = _CHARSET.search(headers(part).get("content-type", ""))
    try:
        return raw.decode(found.group(1) if found else "utf-8", "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def parse_message(message: dict[str, Any]) -> Message:
    payload = message.get("payload") or {}
    top = headers(payload)
    plain: list[str] = []
    html: list[str] = []
    attachments: list[str] = []
    for part in parts(payload):
        if part.get("filename"):
            attachments.append(part["filename"])
        elif part.get("mimeType") == "text/plain":
            plain.append(decode_body(part))
        elif part.get("mimeType") == "text/html":
            html.append(decode_body(part))
    if plain:
        text = trim_reply("\n\n".join(plain))
    else:
        text = "\n\n".join(html_to_text(body) for body in html)
    date = None
    if message.get("internalDate"):
        date = datetime.fromtimestamp(int(message["internalDate"]) / 1000, tz=UTC)
    return Message(
        sender=top.get("from", ""),
        to=top.get("to", ""),
        cc=top.get("cc", ""),
        subject=top.get("subject", "").strip(),
        date=date,
        text=text.strip(),
        attachments=attachments,
    )


def thread_url(mailbox: str, thread_id: str) -> str:
    """The conversation in Gmail, opened in the account of the mailbox."""
    return f"https://mail.google.com/mail/?authuser={quote(mailbox)}#all/{thread_id}"


def thread_item(thread: dict[str, Any], mailbox: str, label_names: dict[str, str]) -> Item | None:
    """The item of a conversation, or None when nothing in it is imported."""
    messages = [parse_message(message) for message in visible_messages(thread)]
    if not messages:
        return None
    first, last = messages[0], messages[-1]
    sections = []
    participants: list[str] = []
    attachments: list[str] = []
    for message in messages:
        lines = [f"From: {message.sender}"]
        if message.to:
            lines.append(f"To: {message.to}")
        if message.cc:
            lines.append(f"Cc: {message.cc}")
        if message.date:
            lines.append(f"Date: {message.date.strftime('%Y-%m-%d %H:%M UTC')}")
        if message.attachments:
            lines.append(f"Attachments: {', '.join(message.attachments)}")
        sections.append("\n".join(lines) + "\n\n" + (message.text or "(no text)"))
        for name, address in getaddresses([message.sender, message.to, message.cc]):
            shown = f"{name} <{address}>" if name else address
            if address and shown not in participants:
                participants.append(shown)
        attachments.extend(message.attachments)
    body = SEPARATOR.join(sections)
    content = "full"
    if len(body) > MAX_CHARS:
        content = "truncated"
        body = (
            f"{body[:MAX_CHARS].rstrip()}\n\n[Truncated: this conversation is longer than "
            f"{MAX_CHARS:,} characters. Open it in Gmail to read the rest.]"
        )
    labels = sorted(
        {
            label_names[label]
            for message in visible_messages(thread)
            for label in message.get("labelIds") or []
            if label in label_names
        }
    )
    name, address = parseaddr(first.sender)
    return Item(
        external_id=thread["id"],
        type=ItemType.EMAIL,
        title=next((m.subject for m in messages if m.subject), "") or "(no subject)",
        body=body,
        body_format="text",
        url=thread_url(mailbox, thread["id"]),
        author=Author(name=name or address, external_id=address or None)
        if name or address
        else None,
        created_at=first.date,
        updated_at=last.date,
        labels=tuple(labels),
        metadata={
            "mailbox": mailbox,
            "participants": participants,
            "messages": len(messages),
            "attachments": attachments,
            "content": content,
        },
    )
