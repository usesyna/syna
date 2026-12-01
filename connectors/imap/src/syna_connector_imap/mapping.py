"""Map a connected set of messages to a conversation and its routing fields."""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

from syna_connector_sdk import Author, Item, ItemType

from .config import ImapConfig

MAX_CHARS = 200_000
_ID = re.compile(r"<[!-;=?-~]+>")  # Visible ASCII other than angle brackets.


@dataclass
class Mail:
    headers: EmailMessage
    folder: str
    text: str
    attachments: list[str]
    received: datetime | None
    truncated: bool = False

    @property
    def date(self) -> datetime | None:
        try:
            date = parsedate_to_datetime(str(self.headers.get("Date", "")))
            return date.astimezone(UTC) if date.tzinfo else date.replace(tzinfo=UTC)
        except (ValueError, TypeError, OverflowError):
            return self.received


def identifiers(headers: EmailMessage) -> tuple[str, tuple[str, ...]]:
    """Return the message's own ID and its ordered ancestry (including an absent parent)."""
    own = _ID.search(str(headers.get("Message-ID", "")))
    parents = dict.fromkeys(
        token
        for field in ("References", "In-Reply-To")
        for value in headers.get_all(field, [])
        for token in _ID.findall(str(value))
    )
    if own:
        parents.pop(own[0], None)
    return own[0] if own else "", tuple(parents)


def thread_item(messages: list[Mail], config: ImapConfig, partial: bool = False) -> Item:
    candidates: set[str] = set()
    children: set[str] = set()
    unique: dict[str, Mail] = {}
    first_seen: dict[str, datetime] = {}
    folders = sorted({m.folder for m in messages})
    for message in sorted(messages, key=lambda m: m.folder):
        own, parents = identifiers(message.headers)
        if not own:
            # Some devices omit Message-ID. Independent mail with the same subject must stay apart.
            digest = hashlib.sha256(
                message.headers.as_bytes() + b"\0" + message.text.encode()
            ).hexdigest()
            own = "imap:" + digest
        chain = (*parents, own)
        candidates.update(chain)
        when = message.date or datetime.max.replace(tzinfo=UTC)
        for identifier in chain:
            first_seen[identifier] = min(first_seen.get(identifier, when), when)
        children.update(chain[1:])
        unique.setdefault(own, message)
    # Of several roots, the one seen earliest wins, so a later message cannot change the identity.
    root = min(candidates - children or candidates, key=lambda i: (first_seen[i], i))
    ordered = sorted(
        unique.items(),
        key=lambda pair: (
            pair[0] != root,
            pair[1].date or datetime.max.replace(tzinfo=UTC),
            pair[0],
        ),
    )
    first = ordered[0][1]
    name, sender = parseaddr(str(first.headers.get("From", "")))
    participants = {}
    attachments = []
    blocks = []
    dates = []
    for _, message in ordered:
        head = message.headers
        lines = [f"From: {head.get('From', '')}"]
        lines.extend(f"{field}: {head[field]}" for field in ("To", "Cc") if head.get(field))
        if date := message.date:
            dates.append(date)
            lines.append(f"Date: {date:%Y-%m-%d %H:%M UTC}")
        if message.attachments:
            lines.append("Attachments: " + ", ".join(message.attachments))
            attachments.extend(message.attachments)
        blocks.append("\n".join(lines) + "\n\n" + (message.text or "(no text)"))
        for person, address in getaddresses([str(head.get(f, "")) for f in ("From", "To", "Cc")]):
            if address:
                participants.setdefault(address, f"{person} <{address}>" if person else address)
    body = "\n\n-----\n\n".join(blocks)
    content = "full"
    note = "\n\n[Truncated. Open the conversation in your mailbox to read the rest.]"
    if len(body) > MAX_CHARS:
        content = "truncated"
        body = body[: MAX_CHARS - len(note)].rstrip() + note
    elif partial or any(m.truncated for m in unique.values()):
        content = "truncated"
        body += note
    return Item(
        external_id=root
        if len(root) <= 255
        else "imap:" + hashlib.sha256(root.encode()).hexdigest(),
        type=ItemType.EMAIL,
        title=next(
            (str(m.headers["Subject"]).strip() for _, m in ordered if m.headers.get("Subject")), ""
        )
        or "(no subject)",
        body=body,
        body_format="text",
        author=Author(name=name or sender, external_id=sender or None) if name or sender else None,
        created_at=min(dates, default=None),
        updated_at=max(dates, default=None),
        labels=tuple(folders),
        metadata={
            "mailbox": config.mailbox,
            "folder": first.folder,
            "sender": sender,
            "participants": list(participants.values()),
            "messages": len(unique),
            "attachments": attachments,
            "content": content,
        },
    )
