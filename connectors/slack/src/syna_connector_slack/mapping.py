"""Translation of Slack messages into items.

Two kinds of items come out of a channel, so that a person who lands on one from an answer
finds a whole, readable conversation:

- a thread (the first message and all its replies) is one item;
- the top-level messages that have no replies are grouped in one item per channel per day.

The sync and the webhook both read messages from the API and build items here, so both
paths produce the same external ids and the same text.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from syna_connector_sdk import Author, Item, ItemType

from .text import to_markdown, user_ids

TITLE_LENGTH = 80
#: Kinds of messages that carry what people wrote. Joins, topic changes and the like do not.
CONTENT_SUBTYPES = {None, "bot_message", "file_share", "thread_broadcast", "me_message"}


@dataclass(frozen=True)
class Channel:
    id: str
    name: str
    private: bool
    created: datetime
    members: int = 0
    is_member: bool = True


def channel_item_id(channel_id: str) -> str:
    """Parent of every item of a channel: deleting it removes the channel's whole content."""
    return channel_id


def day_item_id(channel_id: str, day: date) -> str:
    return f"{channel_id}:day:{day.isoformat()}"


def thread_item_id(channel_id: str, thread_ts: str) -> str:
    return f"{channel_id}:thread:{thread_ts}"


def moment(ts: str | float) -> datetime:
    return datetime.fromtimestamp(float(ts), UTC)


def day_of(ts: str | float) -> date:
    return moment(ts).date()


def slack_ts(value: datetime) -> str:
    return f"{value.timestamp():.6f}"


def permalink(workspace: str, channel_id: str, ts: str, thread_ts: str | None = None) -> str:
    """The address Slack gives a message, built from its coordinates."""
    link = f"{workspace}/archives/{channel_id}/p{ts.replace('.', '')}"
    if thread_ts and thread_ts != ts:
        link += f"?thread_ts={thread_ts}&cid={channel_id}"
    return link


def is_top_level(message: Mapping[str, Any]) -> bool:
    return message.get("thread_ts") in (None, message["ts"])


def has_replies(message: Mapping[str, Any]) -> bool:
    return is_top_level(message) and bool(message.get("reply_count"))


def is_content(message: Mapping[str, Any]) -> bool:
    """Whether a message says something worth keeping."""
    if message.get("subtype") not in CONTENT_SUBTYPES:
        return False
    return bool(message.get("text") or message.get("files") or message.get("attachments"))


def thread_signature(root: Mapping[str, Any]) -> str:
    """Changes when a reply is added or removed, or the first message is edited."""
    edited = (root.get("edited") or {}).get("ts", "")
    return f"{root.get('latest_reply', '')}:{root.get('reply_count', 0)}:{edited}"


def people(messages: list[Mapping[str, Any]]) -> set[str]:
    """Identifiers of the people who wrote or are mentioned in messages."""
    found: set[str] = set()
    for message in messages:
        if message.get("user"):
            found.add(message["user"])
        found |= user_ids(message.get("text") or "")
    return found


@dataclass(frozen=True)
class Renderer:
    """Builds the items of one channel. ``users`` maps identifiers to display names."""

    workspace: str
    channel: Channel
    users: Mapping[str, str]

    @property
    def restricted(self) -> bool:
        return self.channel.private

    def day_item(self, day: date, messages: list[Mapping[str, Any]]) -> Item | None:
        """The top-level messages of one day, or None when there is nothing to show."""
        shown = [message for message in messages if is_content(message)]
        if not shown:
            return None
        channel = self.channel
        intro = f"Messages in #{channel.name} on {day.isoformat()}. Times are UTC."
        return self._item(
            external_id=day_item_id(channel.id, day),
            title=f"#{channel.name} on {day.isoformat()}",
            intro=intro,
            shown=shown,
            kind="day",
            url=self._link(shown[0]),
            author=None,
            extra={"date": day.isoformat()},
        )

    def thread_item(self, messages: list[Mapping[str, Any]]) -> Item | None:
        """A thread: the first message followed by its replies. None for a lone message."""
        root, replies = messages[0], [m for m in messages[1:] if is_content(m)]
        if not replies:
            return None
        channel = self.channel
        started = moment(root["ts"]).date().isoformat()
        intro = f"Thread in #{channel.name} started on {started}. Times are UTC."
        return self._item(
            external_id=thread_item_id(channel.id, root["ts"]),
            title=f"#{channel.name}: {self._headline(root)}",
            intro=intro,
            shown=[root, *replies],
            kind="thread",
            url=self._link(root),
            author=self._author(root),
            extra={"thread_ts": root["ts"], "replies": len(replies)},
        )

    def _item(
        self,
        *,
        external_id: str,
        title: str,
        intro: str,
        shown: list[Mapping[str, Any]],
        kind: str,
        url: str,
        author: Author | None,
        extra: dict[str, Any],
    ) -> Item:
        channel = self.channel
        blocks = [intro, *(self._message(message) for message in shown)]
        names = list(dict.fromkeys(self._name(message) for message in shown))
        edits = [float((m.get("edited") or {}).get("ts", 0)) for m in shown]
        return Item(
            external_id=external_id,
            type=ItemType.MESSAGE,
            title=title,
            body="\n\n".join(blocks),
            url=url,
            author=author,
            created_at=moment(shown[0]["ts"]),
            updated_at=moment(max([float(m["ts"]) for m in shown] + edits)),
            parent_external_id=channel_item_id(channel.id),
            parent_is_scope=True,
            labels=(channel.name,),
            restricted=self.restricted,
            metadata={
                "kind": kind,
                "channel": channel.name,
                "channel_id": channel.id,
                "private": channel.private,
                "messages": len(shown),
                "participants": names,
                **extra,
            },
        )

    def _link(self, message: Mapping[str, Any]) -> str:
        return permalink(self.workspace, self.channel.id, message["ts"], message.get("thread_ts"))

    def _name(self, message: Mapping[str, Any]) -> str:
        profile = message.get("bot_profile") or {}
        return (
            self.users.get(message.get("user", ""))
            or message.get("username")
            or profile.get("name")
            or ("A bot" if message.get("bot_id") else "Someone")
        )

    def _author(self, message: Mapping[str, Any]) -> Author:
        return Author(name=self._name(message), external_id=message.get("user"))

    def _text(self, text: str) -> str:
        return to_markdown(text, self.users, {self.channel.id: self.channel.name})

    def _headline(self, message: Mapping[str, Any]) -> str:
        text = self._text(message.get("text") or "")
        line = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if not line:
            files = message.get("files") or []
            line = files[0].get("name") or "" if files else ""
        line = line or f"started by {self._name(message)}"
        return line if len(line) <= TITLE_LENGTH else line[: TITLE_LENGTH - 1].rstrip() + "…"

    def _message(self, message: Mapping[str, Any]) -> str:
        when = moment(message["ts"]).strftime("%H:%M")
        head = f"**{self._name(message)}** · [{when}]({self._link(message)})"
        if message.get("subtype") == "tombstone":
            return f"{head}\n\n_This message was deleted._"
        parts = [head]
        text = self._text(message.get("text") or "")
        if text:
            parts.append(text)
        parts.extend(self._attachment(attachment) for attachment in message.get("attachments", []))
        files = [self._file(file) for file in message.get("files", [])]
        if files:
            parts.append("Attached: " + ", ".join(files))
        return "\n\n".join(part for part in parts if part)

    def _file(self, file: Mapping[str, Any]) -> str:
        name = file.get("name") or file.get("title") or "file"
        link = file.get("permalink")
        return f"[{name}]({link})" if link else name

    def _attachment(self, attachment: Mapping[str, Any]) -> str:
        """A link preview or the card posted by an app, shown as a quotation."""
        title = self._text(attachment.get("title") or "")
        if title and attachment.get("title_link"):
            title = f"[{title}]({attachment['title_link']})"
        text = self._text(attachment.get("text") or attachment.get("fallback") or "")
        lines = [f"**{title}**" if title else "", text]
        return "\n".join(f"> {line}" for line in "\n".join(lines).strip().splitlines())
