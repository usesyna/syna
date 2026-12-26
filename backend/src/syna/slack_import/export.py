"""Reading an export of Slack: a ZIP with ``users.json``, ``channels.json`` (public channels)
and, when the export has them, ``groups.json`` (private channels), ``mpims.json`` and
``dms.json`` (direct conversations), and for each of them a folder with a file for each day.

Nothing in it is trusted. The archive goes through ``syna.imports.archive`` (paths, number of
files, sizes, compression ratio); a JSON file that is too large, broken or of another shape is
left out and named; every value is read by type, and text is made storable. Everything here
is blocking: call it in a thread.
"""

import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import IO, Any, Literal

from syna.imports.archive import Archive, ArchiveRejected, Entry, Issue, Limits, read_archive

# The largest JSON file read: one is held in memory as a whole.
MAX_JSON_BYTES = 16 * 2**20
# How many messages of one channel may wait for the older ones of another file.
MAX_HELD = 100_000
MAX_PEOPLE = 50_000
MAX_CHANNELS = 20_000
# Slack lets people pin 100 messages of a channel.
MAX_PINS = 1000
# Files left out, named to the admin; the others are only counted.
MAX_ISSUES = 100
MAX_TEXT = 40_000

ChannelKind = Literal["public", "private", "group", "direct"]
_LISTS: tuple[tuple[str, ChannelKind], ...] = (
    ("channels.json", "public"),
    ("groups.json", "private"),
    ("mpims.json", "group"),
    ("dms.json", "direct"),
)
_ID = re.compile(r"[A-Z0-9]{2,32}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}\.json")
_TS = re.compile(r"(\d{9,10})(?:\.(\d{1,6}))?")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# What people wrote. Any other subtype says what happened (a join, a new topic, a reminder).
_WRITTEN = {None, "me_message", "thread_broadcast", "file_share", "bot_message", "file_comment"}


def text_of(value: object, limit: int = MAX_TEXT) -> str:
    """A string the database can store, or an empty one."""
    if not isinstance(value, str):
        return ""
    return _CONTROL.sub("", value[:limit]).encode("utf-8", "replace").decode("utf-8")


def _items(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _id(value: object) -> str | None:
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def micros(ts: object) -> int | None:
    """The time of a message as Slack writes it, in microseconds: its id in its channel."""
    match = _TS.fullmatch(ts) if isinstance(ts, str) else None
    if match is None:
        return None
    return int(match[1]) * 1_000_000 + int((match[2] or "").ljust(6, "0"))


def moment(at: int) -> datetime:
    return datetime.fromtimestamp(at // 1_000_000, UTC).replace(microsecond=at % 1_000_000)


@dataclass(frozen=True, slots=True)
class Person:
    id: str
    name: str
    email: str | None
    is_bot: bool


@dataclass(frozen=True, slots=True)
class SlackFile:
    name: str
    url: str | None


@dataclass(frozen=True, slots=True)
class SlackMessage:
    at: int
    user: str | None
    # The name it carries itself: of an app, or of a person who is not in ``users.json``.
    name: str
    text: str
    # The first message of its thread, when it is a reply.
    thread: int | None = None
    broadcast: bool = False
    edited: int | None = None
    # A deleted message a thread hangs from.
    deleted: bool = False
    reactions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    files: tuple[SlackFile, ...] = ()


@dataclass(slots=True)
class Channel:
    id: str
    kind: ChannelKind
    name: str
    members: tuple[str, ...]
    creator: str | None
    topic: str
    purpose: str
    archived: bool
    # When each pinned message was pinned, by the time of the message.
    pins: dict[int, int]
    days: list[Entry] = field(default_factory=list)
    # The time of the oldest message of each file, once they are read.
    starts: list[int] | None = None


@dataclass
class Export:
    people: dict[str, Person]
    channels: list[Channel]
    skipped: list[Issue]
    # The folders of what is not public carry its name: the id to show in place of each.
    private_folders: dict[str, str] = field(default_factory=dict)
    # Files that are not the history of a listed channel.
    unknown_files: int = 0

    def skip(self, path: str, reason: str) -> None:
        self.skipped.append(Issue(path[:300], reason))

    def messages(self, channel: Channel, left_out: Counter[str]) -> Iterator[SlackMessage]:
        """What people wrote in a channel, oldest first, each once. ``left_out`` counts the
        rest by reason. Raises ``ArchiveRejected`` when its files overlap too much."""
        if channel.starts is None:
            channel.starts = [self._start(entry) for entry in channel.days]
        # Files may overlap: what is read waits here until no file left can hold anything older.
        # One that goes on too soon would lose the older ones: rather, the export is refused.
        held: dict[int, SlackMessage] = {}
        last = 0
        files = sorted(zip(channel.starts, range(len(channel.days)), strict=True))
        for start, place in files:
            for at in sorted(at for at in held if at < start):
                last = at
                yield held.pop(at)
            if len(held) > MAX_HELD:
                raise ArchiveRejected(
                    "slack_import.files_overlap", "The files of a channel overlap too much"
                )
            for raw in _items(self._json(channel.days[place])):
                message = _message(raw, left_out)
                if message is None:
                    continue
                if message.at <= last or message.at in held:
                    left_out["repeated"] += 1
                else:
                    held[message.at] = message
        for at in sorted(held):
            yield held[at]

    def _start(self, entry: Entry) -> int:
        """The time of the oldest message of a file."""
        read = (_message(raw, Counter()) for raw in _items(read_json(entry, lambda *_: None)))
        return min((message.at for message in read if message is not None), default=0)

    def _json(self, entry: Entry) -> object:
        return read_json(entry, self.skip)


def read_json(entry: Entry, skip) -> object:
    if entry.size > MAX_JSON_BYTES:
        skip(entry.path, "too_large")
        return None
    try:
        return json.loads(entry.read())
    except (ValueError, RecursionError, OSError, EOFError, NotImplementedError):
        skip(entry.path, "unreadable")
        return None
    except Exception as exc:  # zlib.error and zipfile.BadZipFile: a damaged entry
        if type(exc).__module__ not in ("zlib", "zipfile"):
            raise
        skip(entry.path, "unreadable")
        return None


def _profile_name(raw: dict[str, Any]) -> str:
    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else {}
    for value in (
        profile.get("display_name"),
        profile.get("real_name"),
        raw.get("real_name"),
        raw.get("name"),
    ):
        if name := " ".join(text_of(value, 80).split()):
            return name
    return ""


def _people(raw: object) -> dict[str, Person]:
    people: dict[str, Person] = {}
    for item in _items(raw)[:MAX_PEOPLE]:
        person_id = _id(item.get("id"))
        if person_id is None:
            continue
        profile = item.get("profile") if isinstance(item.get("profile"), dict) else {}
        email = text_of(profile.get("email"), 320).strip().lower()
        people[person_id] = Person(
            id=person_id,
            name=_profile_name(item) or person_id,
            email=email or None,
            is_bot=item.get("is_bot") is True or person_id == "USLACKBOT",
        )
    return people


def _channel(raw: dict[str, Any], kind: ChannelKind) -> Channel | None:
    channel_id = _id(raw.get("id"))
    if channel_id is None:
        return None
    members = raw.get("members") if isinstance(raw.get("members"), list) else []
    pins = {}
    for pin in _items(raw.get("pins"))[:MAX_PINS]:
        at, created = micros(pin.get("id")), pin.get("created")
        if at is not None:
            valid = isinstance(created, int) and 10**9 <= created < 10**10
            pins[at] = created * 1_000_000 if valid else at

    def value(name: str) -> str:
        holder = raw.get(name)
        return text_of(holder.get("value"), 4000).strip() if isinstance(holder, dict) else ""

    return Channel(
        id=channel_id,
        kind=kind,
        name=" ".join(text_of(raw.get("name"), 80).split()) or channel_id,
        members=tuple(dict.fromkeys(m for m in members[:MAX_PEOPLE] if _id(m))),
        creator=_id(raw.get("creator")),
        topic=value("topic"),
        purpose=value("purpose"),
        archived=raw.get("is_archived") is True,
        pins=pins,
    )


def open_export(source: IO[bytes], limits: Limits) -> Export:
    """The people and channels of an export, with the files of each channel in order.

    ``source`` stays open while messages are read. Raises ``ArchiveRejected`` when it is not
    an export of Slack or is not safe to open."""
    archive: Archive = read_archive(source, limits)
    # An export zipped again by hand sits in a folder.
    root = min(
        (
            path.removesuffix("users.json")
            for path in archive.entries
            if path == "users.json" or path.endswith("/users.json")
        ),
        key=len,
        default=None,
    )
    if root is None or not any(root + name in archive.entries for name, _ in _LISTS):
        raise ArchiveRejected("slack_import.not_an_export", "This archive is not a Slack export")
    skipped = [Issue(issue.path[:300], "unsafe") for issue in archive.skipped]
    export = Export(people={}, channels=[], skipped=skipped)
    export.people = _people(read_json(archive.entries[root + "users.json"], export.skip))
    folders: dict[str, Channel] = {}
    seen: set[str] = set()
    for name, kind in _LISTS:
        entry = archive.entries.get(root + name)
        for raw in _items(read_json(entry, export.skip)) if entry else ():
            channel = _channel(raw, kind)
            if channel is None or channel.id in seen or len(seen) >= MAX_CHANNELS:
                continue
            # Direct conversations are filed under their id, the others under their name.
            folder = channel.id if kind == "direct" else str(raw.get("name") or channel.id)
            if kind != "public":
                export.private_folders[folder] = channel.id
            if folder in folders:
                export.skip(folder, "same_folder")
                continue
            seen.add(channel.id)
            folders[folder] = channel
            export.channels.append(channel)
    for path, entry in archive.entries.items():
        folder, _, day = path.removeprefix(root).rpartition("/")
        channel = folders.get(folder)
        if channel is not None and _DAY.fullmatch(day):
            channel.days.append(entry)
        elif folder:
            export.unknown_files += 1
    for channel in export.channels:
        channel.days.sort(key=lambda entry: entry.path)
    return export


def _written_text(raw: dict[str, Any]) -> str:
    """The text of a message, or what its attachments say when it has none (apps do so)."""
    text = text_of(raw.get("text"))
    if text.strip():
        return text
    parts = []
    for attachment in _items(raw.get("attachments"))[:20]:
        title, body = text_of(attachment.get("title")), text_of(attachment.get("text"))
        said = "\n".join(part for part in (title, body) if part.strip())
        parts.append(said or text_of(attachment.get("fallback")))
    return "\n\n".join(part for part in parts if part.strip())[:MAX_TEXT]


def _files(raw: dict[str, Any]) -> tuple[SlackFile, ...]:
    listed = _items(raw.get("files")) or (
        [raw["file"]] if isinstance(raw.get("file"), dict) else []
    )
    files = []
    for item in listed[:20]:
        name = " ".join(text_of(item.get("name") or item.get("title"), 200).split())
        url = item.get("url_private_download") or item.get("url_private")
        # "tombstone" and "hidden_by_limit": Slack no longer has it.
        gone = item.get("mode") in ("tombstone", "hidden_by_limit")
        if name or not gone:
            files.append(
                SlackFile(name or "file", None if gone or not isinstance(url, str) else url[:2000])
            )
    return tuple(files)


def _message(raw: dict[str, Any], left_out: Counter[str]) -> SlackMessage | None:
    at = micros(raw.get("ts"))
    if at is None or raw.get("type", "message") != "message":
        left_out["unreadable"] += 1
        return None
    subtype = raw.get("subtype")
    deleted = subtype == "tombstone"
    if (not deleted and subtype is not None and subtype not in _WRITTEN) or raw.get("hidden"):
        left_out["service"] += 1
        return None
    thread = micros(raw.get("thread_ts"))
    if deleted and not raw.get("reply_count"):
        left_out["deleted"] += 1
        return None
    files = () if deleted else _files(raw)
    text = "" if deleted else _written_text(raw)
    if not deleted and not text.strip() and not files:
        left_out["empty"] += 1
        return None
    if subtype == "me_message":
        text = f"_{text.strip()}_"
    profile = raw.get("user_profile") if isinstance(raw.get("user_profile"), dict) else {}
    bot = raw.get("bot_profile") if isinstance(raw.get("bot_profile"), dict) else {}
    own_name = raw.get("username") or bot.get("name") or profile.get("real_name")
    edited = raw.get("edited") if isinstance(raw.get("edited"), dict) else {}
    reactions = []
    for reaction in _items(raw.get("reactions"))[:50]:
        name, users = text_of(reaction.get("name"), 80), reaction.get("users")
        who = tuple(dict.fromkeys(u for u in users if _id(u))) if isinstance(users, list) else ()
        if name and who:
            reactions.append((name, who[:1000]))
    return SlackMessage(
        at=at,
        # An app is known by its name; its user, when it has one, is the app itself.
        user=None if subtype == "bot_message" else _id(raw.get("user")),
        name=" ".join(text_of(own_name, 80).split()),
        text=text,
        thread=thread if thread is not None and thread != at else None,
        broadcast=subtype == "thread_broadcast",
        edited=micros(edited.get("ts")),
        deleted=deleted,
        reactions=tuple(reactions),
        files=files,
    )
