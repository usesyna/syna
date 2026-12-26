"""Conversations in the memory: what is written in them is found by search and answers.

Messages are mirrored as source items of ``syna.memory`` (source type
``messaging``, the conversation as their connection), grouped for retrieval:

* a thread (its first message and the replies) is one item, ``thread:<root id>``;
* the messages of a day (UTC) that nobody replied to are one item per
  conversation, ``day:<date>``.

A first reply moves a message from its day to its thread. A day left without
messages that way keeps its item, empty and found nowhere
(``memory.access.emptied``): what was written from it stays, and still goes with
the item when one of its messages is edited or deleted, or fewer people read
the conversation.

The metadata of an item links back: ``conversation_id`` and ``message_id`` (the
first message of the thread or of the day).

Who reads an item is who reads the conversation:

* a public channel: its project at its level;
* a private channel: the same, restricted to the audience of the conversation
  (``syna.audiences``), which ``syna.messaging.conversations`` keeps equal to
  its members in the transaction of every membership change;
* a direct or group conversation: the default project of the workspace at the
  default level of that project (the level new content gets there, so the
  external processing ceiling of the workspace treats it like any other
  internal content), restricted to the audience. Like everything in the
  memory it is found only by participants cleared for that level. The
  workspace setting ``index_direct_messages`` switches these off.

Nothing of a conversation with ``exclude_from_memory`` is in the memory.

Text written by bots and integrations is untrusted input, like everything a
connection imports: its lines name the author with ``(bot)`` or
``(integration)``, or with ``(from Slack)`` for what a history brought in, also
when its author is a member. The item carries the label ``integration`` and
the metadata ``untrusted_authors: true``.

What automation rules post (``syna.messaging.models.RULE_SOURCE_PREFIX``) is left
out: it comes from the memory already, and so it never triggers a rule.

Answers of the assistant are left out too: they come from the memory already,
and their text belongs where its sources are, which the conversation is not.
The question a person asked stays, as their message. A write that only
answers caused (a question that got its first reply), or messages of an agent, says
so (:func:`writing_no_news`): it is not news for automation rules. Nor is the
history brought in from Slack (``Message.import_id``), which is written apart
from what people write meanwhile, and after it.

The mirror follows the conversation in two ways:

* What narrows who reads is applied **in the transaction of the change**:
  raising the level and making a channel private change the items at once, as
  leaving a private conversation leaves its audience. Text that is edited or
  deleted, a conversation excluded from the memory and direct conversations
  switched off leave it at once too: their items are purged with the facts
  derived from them, and the job writes again what remains.
* The text arrives through a job. A message that is posted, edited or deleted
  is marked (``memory_sync_requested_at``) in its transaction, and a job per
  conversation, a few seconds later for new messages and at once for edits and
  deletions, mirrors the threads and days of the marked messages from what the
  database holds then. What needs every item written again (lowering the level,
  ``exclude_from_memory``, the workspace setting) marks the conversation
  (``memory_rebuild_requested_at``): the job removes its items and marks its
  messages. The marks are the source of truth: a sweeper enqueues the
  conversations that stayed marked, so a lost job loses nothing.
"""

import contextlib
import uuid
from collections.abc import Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, jobs, permissions
from syna.auth.models import User
from syna.memory import service as memory
from syna.memory.content import HELD_MESSAGES, Author, Provenance, SourceItem
from syna.memory.errors import RuleViolation
from syna.memory.models import MemoryItem
from syna.messaging import groups
from syna.messaging.models import (
    RULE_SOURCE_PREFIX,
    AuthorKind,
    Conversation,
    ConversationKind,
    Message,
    from_slack,
)
from syna.messaging.references import invited_names, mentioned_users, with_names, without_pages
from syna.workspaces.models import Project, Workspace, WorkspaceMember
from syna.workspaces.settings import get_settings

__all__ = ["MIRROR_DELAY", "SOURCE_TYPE", "SYNC_TASK", "enqueue", "sync_step"]

SOURCE_TYPE = "messaging"
SYNC_TASK = "messaging.sync_memory"
# How long after a new message the job runs: the messages that arrive meanwhile share it.
MIRROR_DELAY = timedelta(seconds=5)
# Marked messages mirrored per transaction.
BATCH = 200
# How long an item remembers a message that went to the item of its thread: longer than a run
# of an agent, which may have read it before (``syna.agents.said``).
LEFT_KEPT = timedelta(hours=1)


# --- Marking ----------------------------------------------------------------


async def enqueue(session: AsyncSession, conversation_id: uuid.UUID, *, prompt: bool) -> None:
    """One waiting job per conversation and urgency: a burst of messages shares it."""
    await jobs.enqueue(
        session,
        SYNC_TASK,
        idempotency_key=f"messaging-memory{'-now' if prompt else ''}:{conversation_id}",
        delay=None if prompt else MIRROR_DELAY,
        conversation_id=conversation_id,
    )


async def request_rebuild(session: AsyncSession, conversation_ids: list[uuid.UUID]) -> None:
    """Have every item of these conversations removed and written again."""
    if not conversation_ids:
        return
    await session.execute(
        update(Conversation)
        .where(Conversation.id.in_(conversation_ids))
        .values(memory_rebuild_requested_at=func.now())
        .execution_options(synchronize_session=False)
    )
    for conversation_id in conversation_ids:
        await enqueue(session, conversation_id, prompt=True)


async def _on_message(session: AsyncSession, event: events.Event) -> None:
    await session.execute(
        update(Message)
        .where(Message.id == uuid.UUID(str(event.target_id)))
        .values(memory_sync_requested_at=func.now())
        .execution_options(synchronize_session=False)
    )
    if event.action != "message.create":
        await _forget_items_of(
            session,
            uuid.UUID(event.metadata["conversation_id"]),
            uuid.UUID(str(event.target_id)),
            withdrawn=event.action == "message.delete",
            writer=Provenance(event.actor_user_id, event.actor_token_id),
        )
    # Text that was changed or deleted must not stay findable: no waiting for more.
    await enqueue(
        session,
        uuid.UUID(event.metadata["conversation_id"]),
        prompt=event.action != "message.create",
    )


async def _forget_items_of(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    withdrawn: bool,
    writer: Provenance,
) -> None:
    """Take the items that may hold the text of a message out of the memory at once,
    with the facts derived from them: the job writes again what remains."""
    message = (
        await session.execute(
            select(Message.thread_root_id, Message.created_at).where(Message.id == message_id)
        )
    ).one()
    root_id = message.thread_root_id or message_id
    started = message.created_at
    if message.thread_root_id is not None:
        started = await session.scalar(select(Message.created_at).where(Message.id == root_id))
    # The thread of its first message, or the day of that message before it had replies.
    for external_id in (f"thread:{root_id}", f"day:{started.astimezone(UTC).date()}"):
        await memory.delete_source_item(
            session,
            connection_id=conversation_id,
            external_id=external_id,
            purge=True,
            reason="source_withdrawn" if withdrawn else "source_deleted",
            writer=writer,
        )


async def _forget_conversations(
    session: AsyncSession, conversation_ids: list[uuid.UUID], writer: Provenance
) -> None:
    """Take everything these conversations have in the memory out of it at once."""
    for conversation_id in conversation_ids:
        await memory.purge_connection_items(session, conversation_id, writer=writer)


# --- Changes of who reads ---------------------------------------------------


async def _item_ids(session: AsyncSession, conversation_id: uuid.UUID) -> list[uuid.UUID]:
    items = await session.scalars(
        select(MemoryItem.id).where(MemoryItem.connection_id == conversation_id)
    )
    return list(items)


async def _on_placement_change(session: AsyncSession, event: events.Event) -> None:
    """The conversation is locked by the change (``conversations.update``), so the job
    writes no item with the previous level or audience meanwhile."""
    conversation = await session.get_one(Conversation, uuid.UUID(str(event.target_id)))
    writer = Provenance(event.actor_user_id, event.actor_token_id)
    if event.action == "conversation.change_level" and not event.metadata["widening"]:
        for item_id in await _item_ids(session, conversation.id):
            await memory.restrict_source_item(
                session, item_id, conversation.level_rank, writer=writer
            )
    elif event.action == "conversation.change_visibility":
        audience_id = conversation.audience_id if conversation.is_private else None
        try:
            async with session.begin_nested():
                await memory.set_audience(
                    session, await _item_ids(session, conversation.id), audience_id, writer=writer
                )
        except RuleViolation:
            # A fact rests on these items and on those of another private audience.
            await memory.purge_connection_items(session, conversation.id, writer=writer)
            await request_rebuild(session, [conversation.id])
    else:
        # A lower level or a change of ``exclude_from_memory``: what is excluded goes at once.
        if event.action == "conversation.change_memory" and conversation.exclude_from_memory:
            await _forget_conversations(session, [conversation.id], writer)
        await request_rebuild(session, [conversation.id])


async def _on_settings_change(session: AsyncSession, event: events.Event) -> None:
    if "index_direct_messages" not in event.metadata.get("changes", {}):
        return
    direct = list(
        await session.scalars(
            select(Conversation.id).where(
                Conversation.workspace_id == event.workspace_id,
                Conversation.kind != ConversationKind.CHANNEL,
                Conversation.last_seq > 0,
            )
        )
    )
    if not event.metadata["changes"]["index_direct_messages"]["to"]:
        await _forget_conversations(
            session, direct, Provenance(event.actor_user_id, event.actor_token_id)
        )
    await request_rebuild(session, direct)


events.subscribe(_on_message, actions=("message.create", "message.update", "message.delete"))
events.subscribe(
    _on_placement_change,
    actions=(
        "conversation.change_level",
        "conversation.change_visibility",
        "conversation.change_memory",
    ),
)
events.subscribe(_on_settings_change, actions=("workspace.change_settings",))


# --- Where the content of a conversation lives ------------------------------


@dataclass(frozen=True, slots=True)
class _Placement:
    project_id: uuid.UUID
    level_rank: int
    audience_id: uuid.UUID | None
    label: str


async def _placement(session: AsyncSession, conversation: Conversation) -> _Placement | None:
    """Project, level and audience of the items of a conversation; None when it is not
    mirrored."""
    if conversation.exclude_from_memory:
        return None
    if conversation.is_private and conversation.audience_id is None:
        # Never without its audience: the item would be read by the whole project.
        return None
    audience_id = conversation.audience_id if conversation.is_private else None
    if conversation.kind is ConversationKind.CHANNEL:
        return _Placement(
            conversation.project_id, conversation.level_rank, audience_id, f"#{conversation.name}"
        )
    workspace = await session.get_one(Workspace, conversation.workspace_id)
    if not get_settings(workspace).index_direct_messages:
        return None
    project = await session.scalar(
        select(Project).where(Project.workspace_id == workspace.id, Project.is_default)
    )
    if project is None:
        return None
    return _Placement(project.id, project.default_level_rank, audience_id, "Direct conversation")


# --- Writing the items ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Line:
    id: uuid.UUID
    author_id: uuid.UUID | None
    body: str
    created_at: datetime
    # The references the message kept when it was written (``Message.mentions``).
    mentions: list[dict]
    author_kind: AuthorKind = AuthorKind.PERSON
    integration: dict | None = None

    @property
    def untrusted(self) -> bool:
        return self.author_kind in (AuthorKind.BOT, AuthorKind.INTEGRATION) or from_slack(
            self.integration
        )


def _author(line: _Line, names: dict[uuid.UUID, str]) -> str:
    """Who wrote a line, with what they are when it is not a person."""
    name = names.get(line.author_id, "Someone") if line.author_id else "Someone"
    if line.author_kind is AuthorKind.BOT:
        return f"{name} (bot)"
    if line.author_kind is AuthorKind.INTEGRATION:
        name = (line.integration or {}).get("name") or "Integration"
    if from_slack(line.integration):
        return f"{name} (from Slack)"
    return f"{name} (integration)" if line.author_kind is AuthorKind.INTEGRATION else name


async def _transcript(session: AsyncSession, conversation: Conversation, lines: list[_Line]) -> str:
    """The messages as Markdown, with the names of their authors and of the people
    mentioned. Page links and mentions are omitted from the shared text."""
    authors = {line.author_id for line in lines if line.author_id is not None}
    names = dict(
        (await session.execute(select(User.id, User.name).where(User.id.in_(authors)))).all()
    )
    mentioned = await _mentioned_names(
        session, conversation, set().union(*(mentioned_users(line.mentions) for line in lines))
    )

    grouped = await groups.names(
        session,
        conversation.workspace_id,
        [mention for line in lines for mention in line.mentions],
    )

    def text(line: _Line) -> str:
        # Only the people the message mentioned in its workspace are named: any other
        # reference to a person reads the same, whether that person exists or not.
        kept = mentioned_users(line.mentions)
        return with_names(
            without_pages(line.body),
            {k: v for k, v in mentioned.items() if k in kept}
            | invited_names(line.mentions)
            | grouped,
        )

    return "\n\n".join(
        f"**{_author(line, names)}** "
        f"({line.created_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC):\n{text(line)}"
        for line in lines
    )


async def _mentioned_names(
    session: AsyncSession, conversation: Conversation, user_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The names of these people, among the members of the workspace of the conversation."""
    if not user_ids:
        return {}
    rows = await session.execute(
        select(User.id, User.name)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            WorkspaceMember.workspace_id == conversation.workspace_id,
            User.id.in_(user_ids),
        )
    )
    return dict(rows.all())


def _live(conversation_id: uuid.UUID):
    """The messages of a conversation that have text to mirror."""
    return (
        select(
            Message.id,
            Message.author_id,
            Message.body,
            Message.created_at,
            Message.mentions,
            Message.author_kind,
            Message.integration,
        )
        .where(
            Message.conversation_id == conversation_id,
            mirrored(),
        )
        .order_by(Message.seq)
    )


_reply = aliased(Message)
_HAS_REPLIES = (
    exists()
    .where(_reply.thread_root_id == Message.id, _reply.deleted_at.is_(None))
    .correlate(Message)
)


def _held(before: dict | None, lines: list[_Line]) -> dict[str, Any]:
    """The messages a transcript is made from, and those that left it lately, with when."""
    now = datetime.now(UTC)
    ids = [str(line.id) for line in lines]
    earlier = (before or {}).get(HELD_MESSAGES) or {"ids": [], "left": {}}
    left = {
        message_id: at
        for message_id, at in earlier["left"].items()
        if datetime.fromisoformat(at) > now - LEFT_KEPT
    }
    left |= dict.fromkeys(earlier["ids"], now.isoformat())
    return {"ids": ids, "left": {key: at for key, at in left.items() if key not in ids}}


def mirrored():
    """Whether a message is one a transcript may hold."""
    return and_(
        Message.deleted_at.is_(None),
        Message.body != "",
        # What automation rules post and what the assistant answers come from the memory: they
        # are not mirrored back.
        func.coalesce(Message.integration["source"].astext, "").not_like(f"{RULE_SOURCE_PREFIX}%"),
        Message.author_kind != AuthorKind.ASSISTANT,
    )


async def _write(
    session: AsyncSession,
    conversation: Conversation,
    placement: _Placement,
    external_id: str,
    title: str,
    lines: list[_Line],
    *,
    author: bool = False,
    moved: Sequence[_Line] = (),
) -> None:
    """``moved``: the messages that left the item for that of their thread. An item they leave
    empty stays, for what was written from it."""
    body = await _transcript(session, conversation, lines)
    before = await session.scalar(
        select(MemoryItem.meta).where(
            MemoryItem.connection_id == conversation.id, MemoryItem.external_id == external_id
        )
    )
    held = _held(before, lines)
    if not lines and before is not None:
        lines = list(moved)
    if not lines:
        await memory.delete_source_item(
            session, connection_id=conversation.id, external_id=external_id, purge=True
        )
        return
    first = lines[0]
    name = None
    if (
        author
        and first.author_id
        and first.author_kind is AuthorKind.PERSON
        and not first.untrusted
    ):
        name = await session.scalar(select(User.name).where(User.id == first.author_id))
    untrusted = any(line.untrusted for line in lines)
    await _upsert(
        session,
        conversation,
        placement,
        SourceItem(
            external_id=external_id,
            type="thread" if author else "messages",
            title=title,
            body=body,
            author=Author(name=name, external_id=str(first.author_id)) if name else None,
            created_at=first.created_at,
            labels=("integration",) if untrusted else (),
            metadata={
                "conversation_id": str(conversation.id),
                "message_id": str(first.id),
                HELD_MESSAGES: held,
                **({"untrusted_authors": True} if untrusted else {}),
            },
        ),
    )


async def _upsert(
    session: AsyncSession, conversation: Conversation, placement: _Placement, item: SourceItem
) -> None:
    """Write an item where the conversation puts it now, whatever happened to it before.

    ``memory.upsert_source_item`` keeps the placement of an existing item: one
    that drifted from the conversation is raised to its level, or written again
    when its project or audience differ or its level is higher.
    """

    if conversation.kind is not ConversationKind.CHANNEL:
        original = (
            await session.execute(
                select(Project.id, Project.default_level_rank)
                .join(MemoryItem, MemoryItem.project_id == Project.id)
                .where(
                    MemoryItem.connection_id == conversation.id,
                    MemoryItem.external_id == item.external_id,
                )
            )
        ).one_or_none()
        if original is not None:
            placement = replace(
                placement, project_id=original.id, level_rank=original.default_level_rank
            )

    async def upsert() -> MemoryItem:
        result = await memory.upsert_source_item(
            session,
            connection_id=conversation.id,
            project_id=placement.project_id,
            level_rank=placement.level_rank,
            audience_id=placement.audience_id,
            source_type=SOURCE_TYPE,
            item=item,
        )
        return result.item

    stored = await upsert()
    if (stored.project_id, stored.audience_id) != (placement.project_id, placement.audience_id) or (
        stored.level_rank > placement.level_rank
    ):
        # Written again where fewer may read it: not a content change only.
        await memory.delete_source_item(
            session,
            connection_id=conversation.id,
            external_id=item.external_id,
            purge=True,
            reason="placement_changed",
        )
        await upsert()
    elif stored.level_rank < placement.level_rank:
        await memory.restrict_source_item(session, stored.id, placement.level_rank)


async def _mirror_thread(
    session: AsyncSession, conversation: Conversation, placement: _Placement, root_id: uuid.UUID
) -> None:
    """The item of a thread: there is one while the thread has replies."""
    # Without replies the first message is in the item of its day instead.
    rows = await session.execute(
        _live(conversation.id).where(
            or_(
                Message.thread_root_id == root_id,
                (Message.id == root_id) & _HAS_REPLIES,
            )
        )
    )
    lines = [_Line(*row) for row in rows.all()]
    day = lines[0].created_at.astimezone(UTC).date() if lines else None
    await _write(
        session,
        conversation,
        placement,
        f"thread:{root_id}",
        f"{placement.label}: thread of {day}",
        lines,
        author=True,
    )


async def _mirror_day(
    session: AsyncSession, conversation: Conversation, placement: _Placement, day: date
) -> None:
    """The item of a day: the messages nobody replied to."""
    start = datetime.combine(day, time(), UTC)
    of_the_day = _live(conversation.id).where(
        Message.thread_root_id.is_(None),
        Message.created_at >= start,
        Message.created_at < start + timedelta(days=1),
    )
    lines = [_Line(*row) for row in await session.execute(of_the_day.where(~_HAS_REPLIES))]
    moved = (
        []
        if lines
        else [_Line(*row) for row in await session.execute(of_the_day.where(_HAS_REPLIES))]
    )
    # Left empty, it is not news for automation rules.
    with _without_news(writing_no_news() or not lines):
        await _write(
            session,
            conversation,
            placement,
            f"day:{day}",
            f"{placement.label}: {day}",
            lines,
            moved=moved,
        )


# --- The job ----------------------------------------------------------------


_MARKED = Message.memory_sync_requested_at.is_not(None)


async def _rebuild(session: AsyncSession, conversation_id: uuid.UUID) -> None:
    """Mark the transcript for a full rewrite, retaining the homes of direct mirrors."""
    conversation = await session.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if conversation is None or conversation.memory_rebuild_requested_at is None:
        return
    mirrored = await _placement(session, conversation) is not None
    keep_placement = mirrored and conversation.kind is not ConversationKind.CHANNEL
    if not keep_placement:
        await memory.purge_connection_items(session, conversation.id)
    marked = update(Message).where(
        Message.conversation_id == conversation.id, Message.author_kind != AuthorKind.SYSTEM
    )
    if not keep_placement:
        marked = marked.where(Message.deleted_at.is_(None) if mirrored else _MARKED)
    await session.execute(
        marked.values(memory_sync_requested_at=func.now() if mirrored else None).execution_options(
            synchronize_session=False
        )
    )
    conversation.memory_rebuild_requested_at = None
    await session.flush()


_no_news: ContextVar[bool] = ContextVar("syna_mirror_no_news", default=False)


@contextlib.contextmanager
def _without_news(quiet: bool) -> Iterator[None]:
    token = _no_news.set(quiet)
    try:
        yield
    finally:
        _no_news.reset(token)


async def _nobody_wrote(session: AsyncSession, marked: Sequence[Any]) -> bool:
    """Whether the messages are all of the assistant or of agents of the workspace."""
    from syna.messaging.integration_models import Bot

    authors = {row.author_id for row in marked if row.author_kind is AuthorKind.BOT}
    agents = (
        set(
            await session.scalars(
                select(Bot.user_id).where(Bot.user_id.in_(authors), Bot.is_agent | Bot.was_agent)
            )
        )
        if authors
        else set()
    )
    return all(
        row.author_kind is AuthorKind.ASSISTANT
        or (row.author_kind is AuthorKind.BOT and row.author_id in agents)
        for row in marked
    )


def writing_no_news() -> bool:
    """Whether the mirror is writing what only answers of the assistant or of agents changed,
    or the history an import brought in.

    For the subscribers of the memory's events: nothing a person wrote is new in
    the items written meanwhile.
    """
    return _no_news.get()


async def sync_step(session: AsyncSession, conversation_id: uuid.UUID) -> bool:
    """Mirror a batch of the marked messages of a conversation; the caller commits.

    Returns whether more is left. Safe to run twice and by two workers: the
    messages of a batch are locked, so an edit stored meanwhile waits and marks
    its message again. The workspace is locked before the conversation, in both
    branches, as it is for trash and restore.
    """
    place = (
        await session.execute(
            select(Conversation.workspace_id, Conversation.project_id).where(
                Conversation.id == conversation_id
            )
        )
    ).one_or_none()
    if place is None or not await permissions.lock_active_tenancy(session, *place):
        return False
    if place.project_id is None and await session.scalar(
        select(
            exists().where(
                MemoryItem.connection_id == conversation_id,
                ~permissions.active_project(MemoryItem.project_id),
            )
        )
    ):
        return False
    rebuild = await session.scalar(
        select(Conversation.memory_rebuild_requested_at).where(Conversation.id == conversation_id)
    )
    if rebuild is not None:
        await _rebuild(session, conversation_id)
        return True
    # Shared with posting; a change of level, visibility or exclusion waits for the
    # batch and the batch for it, so items are never written for who read before.
    conversation = await session.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .with_for_update(read=True, key_share=True)
        .execution_options(populate_existing=True)
    )
    if conversation is None:
        return False
    if conversation.memory_rebuild_requested_at is not None:
        return True
    imported = False
    for imported in (False, True):
        marked = (
            await session.execute(
                select(Message.id, Message.thread_root_id, Message.author_kind, Message.author_id)
                .where(
                    Message.conversation_id == conversation_id,
                    _MARKED,
                    Message.import_id.is_not(None) if imported else Message.import_id.is_(None),
                )
                .order_by(Message.seq)
                .limit(BATCH)
                # A message someone is changing now is left to the job that change enqueues.
                .with_for_update(key_share=True, skip_locked=True)
            )
        ).all()
        if marked:
            break
    if not marked:
        return False
    # Rebuilding an item can withdraw a reply and mark it again in this transaction.
    # Clear the original marks first so that the next batch also sees those withdrawals.
    await session.execute(
        update(Message)
        .where(Message.id.in_([row.id for row in marked]))
        .values(memory_sync_requested_at=None)
        .execution_options(synchronize_session=False)
    )
    placement = await _placement(session, conversation)
    if placement is not None:
        roots = {row.thread_root_id or row.id for row in marked}
        started = await session.scalars(select(Message.created_at).where(Message.id.in_(roots)))
        with _without_news(imported or await _nobody_wrote(session, marked)):
            for root_id in sorted(roots):
                await _mirror_thread(session, conversation, placement, root_id)
            # A message leaves the item of its day when it gets its first reply, and comes
            # back when the last one is deleted.
            for day in sorted({at.astimezone(UTC).date() for at in started}):
                await _mirror_day(session, conversation, placement, day)
    more = await session.scalar(
        select(exists().where(Message.conversation_id == conversation_id, _MARKED))
    )
    return bool(more)


async def _resume_mirrors(session: AsyncSession, event: events.Event) -> None:
    pending = select(Conversation.id).where(
        Conversation.workspace_id == event.workspace_id,
        permissions.active_tenancy(Conversation.workspace_id, Conversation.project_id),
        or_(
            Conversation.memory_rebuild_requested_at.is_not(None),
            exists().where(Message.conversation_id == Conversation.id, _MARKED),
        ),
    )
    if event.action == "project.restore":
        pending = pending.where(
            or_(
                Conversation.project_id == event.target_id,
                exists().where(
                    MemoryItem.connection_id == Conversation.id,
                    MemoryItem.project_id == event.target_id,
                ),
            )
        )
    for conversation_id in await session.scalars(pending):
        await enqueue(session, conversation_id, prompt=True)


events.subscribe(_resume_mirrors, actions=("workspace.restore", "project.restore"))
