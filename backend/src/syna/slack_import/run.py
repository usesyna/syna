"""The work of a Slack import, in jobs that can stop at any point and go on later.

Each step is one short transaction: it locks the import, checks that it is still wanted,
writes, and records how far it got. A message whose id is already there is left as it is, so
a run that starts again walks the same messages and writes only what is missing.

A conversation is archived until its last message is in: nobody writes between two batches.
Its members join it then, with everything read, and nobody is told anything.
"""

import asyncio
import functools
import itertools
import logging
import mimetypes
import re
import tempfile
import traceback
import uuid
from array import array
from bisect import bisect_left
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import IO, Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import and_, exists, func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions, weblinks
from syna.auth.principal import principal_of_user
from syna.db import SessionLocal
from syna.imports.archive import ArchiveRejected
from syna.messaging import conversations, mirror
from syna.messaging.expunge import (
    Expunged,
    announce,
    count_replies,
    delete_conversation,
    expunge,
    removable,
    unsent,
)
from syna.messaging.messages import MAX_PINS
from syna.messaging.models import (
    SLACK_SOURCE,
    AuthorKind,
    Conversation,
    ConversationKind,
    Message,
    MessageAttachment,
    MessageReaction,
    ScheduledMessage,
)
from syna.messaging.previews import internal_references
from syna.messaging.references import parse_mentions
from syna.net import Allowlist, BlockedDestination, address_hidden, guarded_client
from syna.permissions import Role
from syna.slack_import import service
from syna.slack_import.convert import Context, emoji_of, literal, to_markdown
from syna.slack_import.export import (
    MAX_ISSUES,
    Channel,
    Export,
    SlackFile,
    SlackMessage,
    moment,
    open_export,
)
from syna.slack_import.models import SlackImport, whole
from syna.slack_import.service import State, advance, message_id
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment
from syna.workspaces import hold
from syna.workspaces.models import Workspace

log = logging.getLogger(__name__)

BATCH = 500
# A batch ends sooner when it has this many files to fetch.
FILES_AT_ONCE = 8
# A batch of an import that is removed.
REMOVE_BATCH = 500
FILE_TIMEOUT_SECONDS = 120
# After this many links in a row that do not answer, the others are not tried.
DEAD_LINKS = 20
# How many times in a row the work may start and bring nothing forward.
MAX_ATTEMPTS = 3
# Where Slack keeps the files of an export; no other address in an archive is ever asked.
_FILE_HOSTS = re.compile(r"(?:[a-z0-9-]+\.)*(?:slack\.com|slack-files\.com)", re.IGNORECASE)


class _Failed(Exception):
    """Stops the work with a reason, a code the client translates."""


class _Stopped(Exception):
    """The import is not wanted any more, or its workspace is in the trash."""


@asynccontextmanager
async def _archive(session: AsyncSession, row: SlackImport) -> AsyncIterator[IO[bytes]]:
    attachment = await session.get(Attachment, row.archive_id) if row.archive_id else None
    if attachment is None:
        raise _Failed("archive_gone")
    with tempfile.TemporaryFile() as handle:
        try:
            async for chunk in await get_storage().open(attachment.storage_key):
                await asyncio.to_thread(handle.write, chunk)
        except BlobNotFound:
            raise _Failed("archive_gone") from None
        await asyncio.to_thread(handle.seek, 0)
        yield handle


async def _open(handle: IO[bytes]) -> Export:
    try:
        return await asyncio.to_thread(open_export, handle, service.limits())
    except ArchiveRejected as exc:
        raise _Failed(_reason(exc)) from exc


def _reason(rejected: ArchiveRejected) -> str:
    return rejected.code.rpartition(".")[2]


async def _fail(import_id: uuid.UUID, state: State, reason: str) -> None:
    async with SessionLocal() as session:
        row = await session.get(SlackImport, import_id, with_for_update=True)
        if row is None or row.state is not state:
            return
        # A removal that stopped may only be a removal again: what is gone does not come back.
        failed = State.REMOVE_FAILED if state is State.REMOVING else State.FAILED
        service.set_state(row, failed)
        row.error = reason
        await session.flush()
        await service.log_step(session, row, "fail", reason=reason)
        await session.commit()


async def _start(import_id: uuid.UUID, state: State) -> None:
    """Count this start of the work, until it brings something forward: an archive that
    kills the worker each time would otherwise be tried for ever."""
    async with SessionLocal() as session:
        row = await session.get(SlackImport, import_id, with_for_update=True)
        if row is None or row.state is not state:
            raise _Stopped
        if row.attempts >= MAX_ATTEMPTS:
            raise _Failed("gave_up")
        row.attempts += 1
        row.state_changed_at = datetime.now(UTC)
        await session.commit()


async def _start_afresh(import_id: uuid.UUID) -> None:
    """The work stopped by itself, as when the workspace goes to the trash: not an attempt."""
    async with SessionLocal() as session:
        await session.execute(
            update(SlackImport).where(SlackImport.id == import_id).values(attempts=0)
        )
        await session.commit()


type _Work = Callable[[uuid.UUID], Awaitable[None]]


def _work(state: State) -> Callable[[_Work], _Work]:
    """A job on an import in this state. Why it stopped, when not by itself, is recorded on
    the import."""

    def wrap(work: _Work) -> _Work:
        @functools.wraps(work)
        async def job(import_id: uuid.UUID) -> None:
            try:
                await _start(import_id, state)
                await work(import_id)
            except _Stopped:
                await _start_afresh(import_id)
            except _Failed as exc:
                await _fail(import_id, state, str(exc))
            except ArchiveRejected as exc:
                await _fail(import_id, state, _reason(exc))
            except Exception as exc:
                # Where and what kind, not its words: the database quotes the row it refuses.
                kind = type(getattr(exc, "orig", None) or exc).__name__
                where = "".join(traceback.format_tb(exc.__traceback__))
                log.error("Slack import %s failed while %s: %s\n%s", import_id, state, kind, where)
                await _fail(import_id, state, "unexpected")

        return job

    return wrap


# --- Reading: nothing is written --------------------------------------------


def _survey(export: Export) -> dict[str, Any]:
    """What is in the archive, for the admin to choose from."""
    left_out: Counter[str] = Counter()
    written: Counter[str] = Counter()
    channels = []
    for channel in export.channels:
        messages = replies = files = 0
        first = last = None
        for message in export.messages(channel, left_out):
            messages += 1
            replies += message.thread is not None
            files += len(message.files)
            first = message.at if first is None else first
            last = message.at
            if message.user is not None:
                written[message.user] += 1
        channels.append(
            {
                "id": channel.id,
                "kind": channel.kind,
                "name": _title(channel, export),
                "archived": channel.archived,
                "members": [m for m in channel.members if m in export.people],
                "messages": messages,
                "replies": replies,
                "files": files,
                "first_at": moment(first).isoformat() if first is not None else None,
                "last_at": moment(last).isoformat() if last is not None else None,
            }
        )
    listed = {member for channel in channels for member in channel["members"]} | written.keys()
    people = [
        {"id": p.id, "name": p.name, "email": p.email, "messages": written[p.id]}
        for p in export.people.values()
        if not p.is_bot and p.id in listed
    ]
    people.sort(key=lambda person: (-person["messages"], person["name"].casefold()))
    return {
        "people": people,
        "channels": channels,
        "left_out": dict(left_out),
        "skipped": [
            issue.as_dict() | {"path": _public_path(issue.path, export)}
            for issue in export.skipped[:MAX_ISSUES]
        ],
        "skipped_count": len(export.skipped),
        "unknown_files": export.unknown_files,
    }


def _public_path(path: str, export: Export) -> str:
    """A path of the archive without the names of private channels."""
    names = export.private_folders
    return names.get(path) or "/".join(names.get(part, part) for part in path.split("/"))


def _title(channel: Channel, export: Export) -> str:
    """The name of a channel; of a direct conversation, the people in it."""
    if channel.kind not in ("direct", "group"):
        return channel.name
    names = [export.people[m].name for m in channel.members if m in export.people]
    return ", ".join(names)[:80] or channel.name


@_work(State.ANALYZING)
async def analyze(import_id: uuid.UUID) -> None:
    async with SessionLocal() as session:
        row = await session.get(SlackImport, import_id)
        if row is None or row.state is not State.ANALYZING:
            return
        async with _archive(session, row) as handle:
            # Nothing is held open in the database while the archive is read.
            await session.commit()
            analysis = await asyncio.to_thread(_survey, await _open(handle))
        await service.lock(session, row)
        if row.state is not State.ANALYZING:
            return
        row.analysis = analysis
        row.choices = await service.propose(session, row)
        service.set_state(row, State.ANALYZED)
        await session.commit()


# --- Writing ----------------------------------------------------------------


@dataclass(slots=True)
class _Index:
    """The messages of a channel by time: which are there, and in which thread."""

    times: array
    threads: array

    def thread_of(self, at: int) -> int | None:
        """0 for a message of the timeline, the time of the first one for a reply; None when
        there is no such message."""
        place = bisect_left(self.times, at)
        found = place < len(self.times) and self.times[place] == at
        return self.threads[place] if found else None

    def root_of(self, message: SlackMessage) -> int | None:
        if message.thread is None or message.thread >= message.at:
            return None
        return message.thread if self.thread_of(message.thread) == 0 else None


@dataclass(slots=True)
class _Fetched:
    name: str
    content: IO[bytes]

    async def read(self, size: int = -1) -> bytes:
        return await asyncio.to_thread(self.content.read, size)


def _index(export: Export, channel: Channel) -> _Index:
    index = _Index(array("q"), array("q"))
    for message in export.messages(channel, Counter()):
        index.times.append(message.at)
        index.threads.append(message.thread or 0)
    return index


class _Run:
    def __init__(self, row: SlackImport, workspace: Workspace, export: Export) -> None:
        self.import_id = row.id
        self.workspace_id = row.workspace_id
        self.slug = workspace.slug
        self.export = export
        self.people: dict[str, str] = row.choices["people"]
        self.targets: dict[str, dict[str, Any]] = {
            key: target for key, target in row.targets.items() if not target.get("skipped")
        }
        self.channels = [c for c in export.channels if c.id in self.targets]
        self.indexes: dict[str, _Index] = {}
        self.done = 0
        self.total = 0
        self.dead_links = 0
        self.context = Context(
            people={
                person.id: f"[[user:{self.people[person.id]}]]"
                if person.id in self.people
                else literal(f"@{person.name}")
                for person in export.people.values()
            },
            channels={
                channel.id: f"[[channel:{self.targets[channel.id]['conversation_id']}]]"
                if channel.id in self.targets
                else literal(f"#{channel.name}")
                for channel in export.channels
                if channel.id in self.targets or channel.kind == "public"
            },
            link=self._link,
        )

    def conversation_id(self, channel: Channel) -> uuid.UUID:
        return uuid.UUID(self.targets[channel.id]["conversation_id"])

    def _link(self, channel_id: str, at: int | None) -> str | None:
        target = self.targets.get(channel_id)
        if target is None:
            return None
        conversation_id = uuid.UUID(target["conversation_id"])
        if at is None:
            return weblinks.absolute(weblinks.conversation(self.slug, conversation_id))
        thread = self.indexes[channel_id].thread_of(at)
        if thread is None:
            return None
        root = message_id(conversation_id, thread) if thread else None
        return weblinks.absolute(
            weblinks.message(self.slug, conversation_id, message_id(conversation_id, at), root)
        )

    @asynccontextmanager
    async def step(self, channel: Channel, **values: Any) -> AsyncIterator[AsyncSession]:
        """A transaction of the run. In the order of trash and restore: workspace, project,
        then the import, which one run at a time goes on with."""
        project_id = uuid.UUID(self.targets[channel.id]["project_id"])
        async with SessionLocal() as session:
            if not await permissions.lock_active_tenancy(session, self.workspace_id, project_id):
                raise _Stopped
            progress = {"done": self.done, "total": self.total}
            if not await advance(
                session, self.import_id, State.RUNNING, progress=progress, **values
            ):
                raise _Stopped
            yield session
            await session.commit()

    async def lock_conversation(self, session: AsyncSession, channel: Channel) -> Conversation:
        conversation = await session.scalar(
            select(Conversation)
            .where(Conversation.id == self.conversation_id(channel))
            .with_for_update()
        )
        if conversation is None or conversation.workspace_id != self.workspace_id:
            raise _Failed("conversation_gone")
        target = self.targets[channel.id]
        if (str(conversation.project_id), conversation.level_rank) != (
            target["project_id"],
            target["level_rank"],
        ):
            # Who reads it is not who was shown before the import started.
            raise _Failed("conversation_moved")
        return conversation

    # --- One channel ---

    async def import_channel(self, channel: Channel) -> None:
        target = self.targets[channel.id]
        if target["created"]:
            async with self.step(channel) as session:
                if not await self._create(session, channel, target):
                    return
        messages = self.export.messages(channel, Counter())
        while batch := await asyncio.to_thread(_batch, messages):
            await self._write(channel, batch)
        async with self.step(channel) as session:
            await self._finish(session, channel, target)

    async def _create(
        self, session: AsyncSession, channel: Channel, target: dict[str, Any]
    ) -> bool:
        """False when who could enter a private one is gone since the choice: it is left out."""
        public = channel.kind == "public"
        there = await session.get(Conversation, self.conversation_id(channel)) is not None
        if not (public or there or await self._entering(session, channel, target)):
            row = await session.get_one(SlackImport, self.import_id, populate_existing=True)
            row.targets = {**row.targets, channel.id: {**target, "skipped": "nobody"}}
            return False
        times = self.indexes[channel.id].times
        await session.execute(
            upsert(Conversation)
            .values(
                id=self.conversation_id(channel),
                workspace_id=self.workspace_id,
                kind=ConversationKind.CHANNEL,
                is_private=not public,
                project_id=uuid.UUID(target["project_id"]),
                level_rank=target["level_rank"],
                name=_title(channel, self.export),
                topic=" ".join(channel.topic.split())[:250],
                description=channel.purpose,
                archived_at=func.now(),
                # The channel says when it started: with its first message.
                created_at=moment(times[0]) if times else func.now(),
            )
            .on_conflict_do_nothing()
        )
        return True

    async def _write(self, channel: Channel, batch: list[SlackMessage]) -> None:
        conversation_id = self.conversation_id(channel)
        ids = {message.at: message_id(conversation_id, message.at) for message in batch}
        files: dict[int, list[tuple[SlackFile, _Fetched | None]]] = {}
        self.done += len(batch)
        written = False
        try:
            while not written:
                async with SessionLocal() as session:
                    there = await _there(session, ids)
                for message in batch:
                    if ids[message.at] not in there and message.at not in files:
                        files[message.at] = [
                            (file, await self._fetch(file)) for file in message.files
                        ]
                async with self.step(channel) as session:
                    written = await self._insert(session, channel, batch, ids, files)
        finally:
            for _, fetched in itertools.chain.from_iterable(files.values()):
                if fetched is not None:
                    fetched.content.close()

    async def _insert(
        self,
        session: AsyncSession,
        channel: Channel,
        batch: list[SlackMessage],
        ids: dict[int, uuid.UUID],
        files: dict[int, list[tuple[SlackFile, _Fetched | None]]],
    ) -> bool:
        """Write what of the batch is not there. False when the files of a message are still
        to be fetched: it was there, and another import that is removed took it away."""
        conversation = await self.lock_conversation(session, channel)
        # Looked for again: another import may have written or removed some meanwhile.
        there = await _there(session, ids)
        missing = [message for message in batch if ids[message.at] not in there]
        if any(message.at not in files for message in missing):
            return False
        if not missing:
            return True
        index = self.indexes[channel.id]
        roots = await self._roots(session, conversation, index, missing)
        rows, reactions = [], []
        for message in missing:
            conversation.last_seq += 1
            rows.append(self._row(conversation, roots, message, ids[message.at], files[message.at]))
            reactions += self._reactions(message, ids[message.at])
        await session.execute(insert(Message), rows)
        if reactions:
            await session.execute(upsert(MessageReaction).on_conflict_do_nothing(), reactions)
        stored = await self._attach(session, conversation, missing, ids, files)
        timeline = [row["created_at"] for row in rows if not row["thread_root_id"]]
        conversation.last_message_at = max(
            [at for at in (conversation.last_message_at, *timeline) if at is not None],
            default=None,
        )
        await self._report(
            session,
            messages=len(rows),
            files=stored,
            files_missing=sum(len(message.files) for message in missing) - stored,
        )
        return True

    async def _roots(
        self,
        session: AsyncSession,
        conversation: Conversation,
        index: _Index,
        messages: list[SlackMessage],
    ) -> dict[int, uuid.UUID]:
        """The first message of the thread of each reply: in this archive, or brought in by
        an earlier import. Without it a reply stands by itself."""
        roots, earlier = {}, {}
        for message in messages:
            if (root := index.root_of(message)) is not None:
                roots[message.at] = message_id(conversation.id, root)
            elif message.thread is not None and message.thread < message.at:
                earlier[message.at] = message_id(conversation.id, message.thread)
        if earlier:
            found = set(
                await session.scalars(
                    select(Message.id).where(
                        Message.id.in_(set(earlier.values())),
                        Message.conversation_id == conversation.id,
                        Message.thread_root_id.is_(None),
                    )
                )
            )
            roots |= {at: root for at, root in earlier.items() if root in found}
        return roots

    async def _report(self, session: AsyncSession, **counts: int) -> None:
        row = await session.get_one(SlackImport, self.import_id, populate_existing=True)
        row.attempts = 0
        row.report = {
            **row.report,
            **{key: row.report.get(key, 0) + count for key, count in counts.items()},
        }

    def _row(
        self,
        conversation: Conversation,
        roots: dict[int, uuid.UUID],
        message: SlackMessage,
        id: uuid.UUID,
        files: list[tuple[SlackFile, _Fetched | None]],
    ) -> dict[str, Any]:
        author_id = self.people.get(message.user) if message.user else None
        integration: dict[str, Any] = {"source": SLACK_SOURCE}
        if author_id is None:
            person = self.export.people.get(message.user) if message.user else None
            integration |= {"name": person.name if person else message.name or "Slack", "icon": ""}
        if others := self._reactions_of_others(message):
            integration["reactions"] = others
        body = to_markdown(message.text, self.context)
        # The name of a file that could not be brought in stays in the text.
        lost = [f"📎 {literal(file.name)}" for file, fetched in files if fetched is None]
        body = "\n\n".join(part for part in (body, "\n".join(lost)) if part)
        root = roots.get(message.at)
        return {
            "id": id,
            "conversation_id": conversation.id,
            "seq": conversation.last_seq,
            "import_id": self.import_id,
            "author_id": uuid.UUID(author_id) if author_id else None,
            "author_kind": AuthorKind.PERSON if author_id else AuthorKind.INTEGRATION,
            "integration": None if message.deleted else integration,
            "body": body,
            "mentions": [
                *parse_mentions(body),
                *(ref for ref in internal_references(body) if ref not in parse_mentions(body)),
            ],
            "thread_root_id": root,
            "broadcast": message.broadcast and root is not None,
            "edited_at": moment(message.edited) if message.edited is not None else None,
            "deleted_at": moment(message.at) if message.deleted else None,
            "created_at": moment(message.at),
        }

    def _reactions(self, message: SlackMessage, id: uuid.UUID) -> list[dict[str, Any]]:
        """Of the people who are members; the others are names on the message."""
        return [
            {
                "message_id": id,
                "user_id": uuid.UUID(self.people[user]),
                "emoji": emoji_of(name),
                "created_at": moment(message.at + place),
            }
            for place, (name, users) in enumerate(message.reactions)
            for user in users
            if user in self.people
        ]

    def _reactions_of_others(self, message: SlackMessage) -> dict[str, list[str]]:
        others: dict[str, list[str]] = {}
        for name, users in message.reactions:
            names = [
                self.export.people[user].name if user in self.export.people else "Slack"
                for user in users
                if user not in self.people
            ]
            if names:
                others.setdefault(emoji_of(name), []).extend(names)
        return others

    async def _attach(
        self,
        session: AsyncSession,
        conversation: Conversation,
        messages: list[SlackMessage],
        ids: dict[int, uuid.UUID],
        files: dict[int, list[tuple[SlackFile, _Fetched | None]]],
    ) -> int:
        stored = 0
        for message in messages:
            for position, (_, fetched) in enumerate(files[message.at]):
                if fetched is None:
                    continue
                attachment = await storage.create_owned_attachment(
                    session,
                    fetched,
                    workspace_id=conversation.workspace_id,
                    user_id=self.uploader_id,
                    file_name=fetched.name,
                    content_type=mimetypes.guess_type(fetched.name)[0],
                )
                session.add(
                    MessageAttachment(
                        conversation_id=conversation.id,
                        message_id=ids[message.at],
                        attachment_id=attachment.id,
                        position=position,
                    )
                )
                stored += 1
        await session.flush()
        return stored

    uploader_id: uuid.UUID

    async def _fetch(self, file: SlackFile) -> _Fetched | None:
        """The content of a file whose link still answers, within the upload limit."""
        if file.url is None or self.dead_links >= DEAD_LINKS:
            return None
        parts = urlsplit(file.url) if file.url.startswith("https://") else None
        if parts is None or not _FILE_HOSTS.fullmatch(parts.hostname or ""):
            return None
        content = tempfile.SpooledTemporaryFile(max_size=2**20)  # noqa: SIM115
        try:
            # The link of a file carries a token.
            with address_hidden():
                async with asyncio.timeout(FILE_TIMEOUT_SECONDS), file_client() as client:
                    complete = await _download(client, file, content)
        except (httpx.HTTPError, httpx.InvalidURL, BlockedDestination, TimeoutError, OSError):
            complete = False
        if not complete:
            content.close()
            self.dead_links += 1
            return None
        self.dead_links = 0
        content.seek(0)
        return _Fetched(file.name, content)

    # --- The end of a channel ---

    async def _finish(self, session: AsyncSession, channel: Channel, target: dict) -> None:
        conversation = await self.lock_conversation(session, channel)
        mine = and_(Message.conversation_id == conversation.id, Message.import_id == self.import_id)
        reply = aliased(Message)
        await count_replies(
            session,
            Message.conversation_id == conversation.id,
            exists().where(reply.thread_root_id == Message.id, reply.import_id == self.import_id),
        )
        await _in_order_of_time(session, conversation, self.import_id)
        await self._pin(session, channel, conversation)
        await self._remember(session, conversation, mine)
        if target["created"] and not target["done"]:
            await self._open_to_members(session, channel, conversation, target)
        else:
            await conversations.publish_updated(session, conversation)
        row = await session.get_one(SlackImport, self.import_id, populate_existing=True)
        row.targets = {**row.targets, channel.id: {**row.targets[channel.id], "done": True}}

    async def _pin(
        self, session: AsyncSession, channel: Channel, conversation: Conversation
    ) -> None:
        pinned = await session.scalar(
            select(func.count()).where(
                Message.conversation_id == conversation.id, Message.pinned_at.is_not(None)
            )
        )
        pins = {message_id(conversation.id, at): when for at, when in channel.pins.items()}
        free = set(
            await session.scalars(
                select(Message.id).where(
                    Message.id.in_(pins),
                    # Not one that an earlier import pinned and somebody took down since.
                    Message.import_id == self.import_id,
                    Message.pinned_at.is_(None),
                    Message.deleted_at.is_(None),
                )
            )
        )
        latest = sorted(free, key=lambda id: pins[id], reverse=True)
        for id in latest[: max(MAX_PINS - pinned, 0)]:
            await session.execute(
                update(Message)
                .where(Message.id == id)
                .values(pinned_at=moment(pins[id]))
                .execution_options(synchronize_session=False)
            )

    async def _remember(self, session: AsyncSession, conversation: Conversation, mine) -> None:
        """Have the memory follow: one mark for each thread and one for each day is enough
        for its items to be written whole (``syna.messaging.mirror``)."""
        day = func.date(func.timezone("UTC", Message.created_at))
        reply = aliased(Message)
        days = (
            select(Message.id)
            .ext(distinct_on(day))
            .where(mine, Message.thread_root_id.is_(None), Message.reply_count == 0)
            .where(Message.deleted_at.is_(None), Message.body != "")
            .order_by(day, Message.seq)
        )
        threads = select(reply.thread_root_id).where(
            reply.conversation_id == conversation.id,
            reply.import_id == self.import_id,
            reply.thread_root_id.is_not(None),
        )
        await session.execute(
            update(Message)
            .where(or_(Message.id.in_(days), Message.id.in_(threads)))
            .values(memory_sync_requested_at=func.now())
            .execution_options(synchronize_session=False)
        )
        await mirror.enqueue(session, conversation.id, prompt=False)

    async def _open_to_members(
        self,
        session: AsyncSession,
        channel: Channel,
        conversation: Conversation,
        target: dict[str, Any],
    ) -> None:
        """The conversation is whole: who was in it, by the address of their account, joins."""
        accounts = await self._accounts(session)
        members = await self._entering(session, channel, target)
        manager = accounts.get(channel.creator or "")
        if channel.kind == "private" and manager not in members:
            # Nobody outside can step in: somebody of it manages it.
            manager = min(members, default=None, key=str)
        conversation.archived_at = func.now() if channel.archived else None
        for user_id in sorted(members, key=str):
            await conversations.add_imported_member(
                session, conversation, user_id, manager=user_id == manager
            )
        await session.flush()
        await session.refresh(conversation)
        await conversations.announce_created(session, conversation)

    async def _accounts(self, session: AsyncSession) -> dict[str, uuid.UUID]:
        emails = {p.id: p.email for p in self.export.people.values() if not p.is_bot}
        return await service.accounts_of(session, self.workspace_id, emails)

    async def _entering(
        self, session: AsyncSession, channel: Channel, target: dict[str, Any]
    ) -> set[uuid.UUID]:
        """Who was in it, by the address of their account, and reads what is at its level."""
        return await permissions.readers_of(
            session,
            self.workspace_id,
            uuid.UUID(target["project_id"]),
            target["level_rank"],
            service.insiders(channel.members, await self._accounts(session)),
        )

    async def everything(self) -> None:
        for channel in self.channels:
            self.indexes[channel.id] = await asyncio.to_thread(_index, self.export, channel)
            self.total += len(self.indexes[channel.id].times)
        for channel in self.channels:
            if self.targets[channel.id]["done"]:
                self.done += len(self.indexes[channel.id].times)
                continue
            await self.import_channel(channel)


async def _there(session: AsyncSession, ids: dict[int, uuid.UUID]) -> set[uuid.UUID]:
    return set(await session.scalars(select(Message.id).where(Message.id.in_(ids.values()))))


def file_client() -> httpx.AsyncClient:
    return guarded_client(Allowlist(), timeout=httpx.Timeout(20))


async def _download(client: httpx.AsyncClient, file: SlackFile, content: IO[bytes]) -> bool:
    limit = storage.upload_limit_bytes()
    async with client.stream("GET", file.url) as response:
        kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        # An expired link answers with the page to sign in.
        if response.status_code != 200 or (
            kind == "text/html" and not file.name.lower().endswith((".html", ".htm"))
        ):
            return False
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > limit:
                return False
            await asyncio.to_thread(content.write, chunk)
    return True


def _batch(messages: Iterator[SlackMessage]) -> list[SlackMessage]:
    batch: list[SlackMessage] = []
    files = 0
    for message in messages:
        batch.append(message)
        files += sum(file.url is not None for file in message.files)
        if len(batch) >= BATCH or files >= FILES_AT_ONCE:
            break
    return batch


async def _in_order_of_time(
    session: AsyncSession, conversation: Conversation, import_id: uuid.UUID
) -> None:
    """Put what was brought in now among what the conversation had already, by time.

    ``seq`` orders a conversation and is what each person has read up to: both move together,
    and what somebody had read stays read."""
    params = {"conversation": conversation.id, "import": import_id}
    await session.flush()
    first = await session.scalar(
        select(func.min(Message.created_at)).where(
            Message.conversation_id == conversation.id, Message.import_id == import_id
        )
    )
    misplaced = first is not None and await session.scalar(
        select(
            exists().where(
                Message.conversation_id == conversation.id,
                Message.import_id.is_distinct_from(import_id),
                Message.created_at > first,
            )
        )
    )
    if not misplaced:
        return
    # What is older than all of it stays where it is. The others share out the places they
    # have between them. ``read_to``: the place of the last one somebody had read, when they
    # had read as far as this one.
    await session.execute(
        text(
            "CREATE TEMP TABLE slack_import_order ON COMMIT DROP AS WITH moving AS ("
            "SELECT id, seq, import_id IS NOT DISTINCT FROM CAST(:import AS uuid) AS brought, "
            "row_number() OVER (ORDER BY created_at, seq) AS place, "
            "row_number() OVER (ORDER BY seq) AS slot "
            "FROM messages WHERE conversation_id = :conversation AND created_at >= :first) "
            "SELECT m.id, m.seq AS before, s.seq AS after, "
            "max(s.seq) FILTER (WHERE NOT m.brought) OVER (ORDER BY m.seq) AS read_to "
            "FROM moving m JOIN moving s ON s.slot = m.place"
        ),
        params | {"first": first},
    )
    await session.execute(text("CREATE INDEX ON slack_import_order (before)"))
    await session.execute(text("ANALYZE slack_import_order"))
    await session.execute(
        text(
            "UPDATE conversation_members c SET last_read_seq = o.read_to "
            "FROM conversation_members r CROSS JOIN LATERAL (SELECT read_to "
            "FROM slack_import_order WHERE before <= r.last_read_seq "
            "ORDER BY before DESC LIMIT 1) o "
            "WHERE c.id = r.id AND r.conversation_id = :conversation "
            "AND o.read_to IS NOT NULL AND o.read_to <> c.last_read_seq"
        ),
        {"conversation": conversation.id},
    )
    # Through negative numbers, so that no two messages ever share one.
    for change in ("SET seq = -o.after", "SET seq = o.after"):
        await session.execute(
            text(
                f"UPDATE messages m {change} FROM slack_import_order o "
                "WHERE o.id = m.id AND o.after <> o.before"
            )
        )


@_work(State.RUNNING)
async def run(import_id: uuid.UUID) -> None:
    async with SessionLocal() as session:
        row = await session.get(SlackImport, import_id)
        if row is None or row.state is not State.RUNNING:
            return
        await _require_admin(session, row)
        workspace = await session.get_one(Workspace, row.workspace_id)
        async with _archive(session, row) as handle:
            work = _Run(row, workspace, await _open(handle))
            work.uploader_id = row.created_by_id
            await _keep_members(session, work)
            await session.commit()
            await work.everything()
        await service.lock(session, row)
        if row.state is not State.RUNNING:
            return
        service.set_state(row, State.DONE)
        # Who is who, and their addresses, served to choose: only what came in is kept.
        row.analysis = {
            **row.analysis,
            "people": [],
            "channels": [{**channel, "members": []} for channel in row.analysis["channels"]],
        }
        row.choices = {**row.choices, "people": {}}
        row.progress = None
        row.finished_at = datetime.now(UTC)
        await service.drop_archive(session, row)
        await session.flush()
        await service.log_step(session, row, "complete", **row.report)
        await session.commit()


async def _require_admin(session: AsyncSession, row: SlackImport) -> None:
    """Whoever confirmed it may still do what they asked for."""
    if row.created_by_id is None:
        raise _Failed("not_allowed")
    principal = await principal_of_user(session, row.created_by_id)
    access = await permissions.get_workspace_access(session, principal, row.workspace_id)
    if access is None or not access.role.at_least(Role.ADMIN):
        raise _Failed("not_allowed")
    for target in row.targets.values():
        project = await permissions.get_project_access(
            session, principal, uuid.UUID(target["project_id"])
        )
        if (
            project is None
            or not project.role.at_least(Role.EDITOR)
            or project.clearance_rank < target["level_rank"]
        ):
            raise _Failed("not_allowed")


async def _keep_members(session: AsyncSession, work: _Run) -> None:
    """Who left the workspace since the choice is a name like the others."""
    chosen = {uuid.UUID(user_id) for user_id in work.people.values()}
    present = await permissions.members_with_access(session, work.workspace_id, chosen)
    for person, user_id in list(work.people.items()):
        if uuid.UUID(user_id) not in present:
            work.people = {k: v for k, v in work.people.items() if k != person}
            name = work.export.people[person].name if person in work.export.people else person
            work.context.people[person] = literal(f"@{name}")


# --- Removing ---------------------------------------------------------------


@_work(State.REMOVING)
async def remove(import_id: uuid.UUID) -> None:
    """Take out what the import brought in, a batch at a time. A conversation it created goes
    too, unless somebody wrote in it since: then what they wrote stays."""
    async with SessionLocal() as session:
        row = await session.get(SlackImport, import_id)
        if row is None or row.state is not State.REMOVING:
            return
        targets = [t for t in row.targets.values() if not t.get("skipped")]
        await session.commit()
        removed = Expunged()
        for target in targets:
            removed += await _remove_from(row, target)
        await service.lock(session, row)
        if row.state is not State.REMOVING:
            return
        await service.drop_archive(session, row)
        row.analysis = None
        row.choices = {"people": {}, "channels": {}}
        service.set_state(row, State.REMOVED)
        await session.flush()
        await service.log_step(
            session, row, "removed", messages=removed.messages, files=removed.files
        )
        await session.commit()


async def _remove_from(row: SlackImport, target: dict[str, Any]) -> Expunged:
    import_id = row.id
    conversation_id = uuid.UUID(target["conversation_id"])
    removed = Expunged()
    while True:
        async with SessionLocal() as session:
            await hold.wait_for_changes(session, [row.workspace_id])
            if not await advance(session, import_id, State.REMOVING):
                raise _Stopped
            conversation = await session.scalar(
                select(Conversation).where(Conversation.id == conversation_id).with_for_update()
            )
            if conversation is None or conversation.workspace_id != row.workspace_id:
                # Deleted, or moved with its project: another workspace answers for it now.
                return removed
            if await hold.is_held(session, conversation.workspace_id):
                raise _Stopped
            ids = list(
                await session.scalars(
                    select(Message.id)
                    .where(
                        Message.conversation_id == conversation_id,
                        Message.import_id == import_id,
                        # A placeholder the replies of others hang from is left.
                        removable(),
                    )
                    .order_by(Message.seq.desc())
                    .limit(REMOVE_BATCH)
                )
            )
            if ids:
                removed += await expunge(
                    session,
                    conversation,
                    ids,
                    droppable=or_(Message.import_id == import_id, whole(Message.import_id)),
                )
                await advance(session, import_id, State.REMOVING, attempts=0)
                await announce(session, conversation)
            else:
                await _close(session, conversation)
            await session.commit()
            if not ids:
                return removed


async def _close(session: AsyncSession, conversation: Conversation) -> None:
    written = await session.scalar(
        select(
            or_(
                exists().where(
                    Message.conversation_id == conversation.id,
                    or_(Message.author_kind != AuthorKind.SYSTEM, Message.import_id.is_not(None)),
                ),
                exists().where(ScheduledMessage.conversation_id == conversation.id, unsent()),
            )
        )
    )
    if written:
        await conversations.publish_updated(session, conversation)
    else:
        await delete_conversation(session, conversation)
