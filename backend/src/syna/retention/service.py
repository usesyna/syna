"""The rules on how long messages are kept, what they would delete, and who changes them."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions, realtime
from syna.auth.principal import Principal
from syna.errors import ApiError
from syna.memory.models import MemoryItem
from syna.messaging.access import ConversationAccess, readable_conversations
from syna.messaging.conversations import publish_system, recipients, record_system
from syna.messaging.models import (
    Conversation,
    ConversationKind,
    Message,
    MessageAttachment,
    MessageRow,
    SavedMessage,
)
from syna.pages.models import ContentDependency, Page
from syna.permissions import Role
from syna.retention.models import MessageRetention
from syna.slack_import.models import SlackImport, SlackImportState
from syna.workspaces.models import Workspace

# Between turning a rule on, or making it delete more, and the first messages that go.
WAIT = timedelta(hours=24)
MIN_DAYS = 30
MAX_DAYS = 3650


@dataclass(frozen=True, slots=True)
class Rule:
    """How long messages are kept; ``days`` is None for forever."""

    days: int | None = None
    keep_pinned: bool = True
    keep_saved: bool = True
    keep_used: bool = True
    starts_at: datetime | None = None

    @classmethod
    def of(cls, row: MessageRetention) -> "Rule":
        return cls(row.days, row.keep_pinned, row.keep_saved, row.keep_used, row.starts_at)

    def deletes_more_than(self, other: "Rule") -> bool:
        if self.days is None:
            return False
        if other.days is None or self.days < other.days:
            return True
        return any(
            getattr(other, kept) and not getattr(self, kept)
            for kept in ("keep_pinned", "keep_saved", "keep_used")
        )

    def cutoff(self, now: datetime) -> datetime:
        return now - timedelta(days=self.days)


FOREVER = Rule()


def _rules() -> Select[tuple[uuid.UUID, MessageRetention | None, MessageRetention | None]]:
    """Every conversation with its own row and the one of its workspace."""
    own, general = aliased(MessageRetention), aliased(MessageRetention)
    return (
        select(Conversation.id, own, general)
        .outerjoin(own, own.conversation_id == Conversation.id)
        .outerjoin(
            general,
            and_(
                general.workspace_id == Conversation.workspace_id,
                general.conversation_id.is_(None),
            ),
        )
    )


def _decide(own: MessageRetention | None, general: MessageRetention | None) -> Rule:
    if own is not None and not own.follows_workspace:
        return Rule.of(own)
    if general is None or general.days is None:
        return FOREVER
    rule = Rule.of(general)
    return rule if own is None else replace(rule, starts_at=max(own.starts_at, rule.starts_at))


async def rule_of(session: AsyncSession, conversation_id: uuid.UUID) -> Rule:
    """The rule a conversation is under now."""
    row = (await session.execute(_rules().where(Conversation.id == conversation_id))).one_or_none()
    return FOREVER if row is None else _decide(row[1], row[2])


async def expiring(session: AsyncSession, workspace_id: uuid.UUID, now: datetime) -> list:
    """The ids of the conversations of a workspace whose rule deletes something by now."""
    rows = await session.execute(
        _rules().where(Conversation.workspace_id == workspace_id).order_by(Conversation.id)
    )
    return [
        conversation_id
        for conversation_id, own, general in rows
        if (rule := _decide(own, general)).days is not None and rule.starts_at <= now
    ]


def _written_from(source_id):
    """Whether a page says it was written from this source. Without the source it closes."""
    sources = array([source_id])
    return or_(
        exists().where(Page.source_ids.contains(sources)),
        exists().where(
            ContentDependency.source_ids.contains(sources),
            ContentDependency.target_kind.in_(("page", "page_blocks")),
        ),
    )


def expired(rule: Rule, now: datetime):
    """The condition of the messages a rule deletes, wherever they are."""
    kept = []
    if rule.keep_pinned:
        kept.append(Message.pinned_at.is_not(None))
    if rule.keep_saved:
        kept.append(exists().where(SavedMessage.message_id == Message.id))
    if rule.keep_used:
        kept.append(exists().where(MessageRow.message_id == Message.id))
        kept.append(_written_from(Message.id))
        # An answer kept as a page quotes the thread, or the day, the message is in.
        day = func.to_char(func.timezone("UTC", Message.created_at), "YYYY-MM-DD")
        kept.append(
            exists().where(
                MemoryItem.connection_id == Message.conversation_id,
                MemoryItem.external_id.in_(
                    [
                        func.concat("thread:", func.coalesce(Message.thread_root_id, Message.id)),
                        func.concat("day:", day),
                    ]
                ),
                _written_from(MemoryItem.id),
            )
        )
    old = Message.created_at < rule.cutoff(now)
    return and_(old, _whole(), *([~or_(*kept)] if kept else []))


def _whole():
    """Not of an import that is still at work, or can go on: its pins and replies, that keep a
    message, come last."""
    unfinished = select(SlackImport.id).where(
        or_(
            SlackImport.state.in_((SlackImportState.RUNNING, SlackImportState.REMOVING)),
            and_(SlackImport.state == SlackImportState.FAILED, SlackImport.archive_id.is_not(None)),
        )
    )
    return or_(Message.import_id.is_(None), Message.import_id.not_in(unfinished))


# --- What an admin sees and changes -----------------------------------------


@dataclass(frozen=True, slots=True)
class Affected:
    conversation_id: uuid.UUID
    name: str | None
    is_private: bool
    messages: int
    files: int


async def _affected(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, rule: Rule, *where
) -> list[Affected]:
    """The most a rule would delete today, in the conversations the caller reads. What others
    saved, or used in places the caller may not read, counts as if it went: a lower number
    would tell the caller that they did."""
    if rule.days is None:
        return []
    rule = replace(rule, keep_saved=False, keep_used=False)
    readable = readable_conversations(principal, workspace_id=workspace_id).subquery()
    # A message has few files: counted apart, so that they do not multiply it.
    files = (
        select(func.count())
        .where(MessageAttachment.message_id == Message.id)
        .correlate(Message)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(
            Conversation.id,
            Conversation.name,
            Conversation.is_private,
            func.count(),
            func.coalesce(func.sum(files), 0),
        )
        .join(Message, Message.conversation_id == Conversation.id)
        .where(
            Conversation.id.in_(select(readable.c.id)),
            Message.deleted_at.is_(None),
            expired(rule, datetime.now(UTC)),
            *where,
        )
        .group_by(Conversation.id)
        .order_by(func.count().desc(), Conversation.id)
    )
    return [Affected(*row) for row in rows]


def _follows_workspace():
    """The conversations without a rule of their own."""
    own = aliased(MessageRetention)
    return ~exists().where(own.conversation_id == Conversation.id, ~own.follows_workspace)


async def preview_workspace(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, rule: Rule
) -> list[Affected]:
    return await _affected(session, principal, workspace_id, rule, _follows_workspace())


async def preview_conversation(
    session: AsyncSession, principal: Principal, conversation: Conversation, rule: Rule
) -> list[Affected]:
    return await _affected(
        session, principal, conversation.workspace_id, rule, Conversation.id == conversation.id
    )


async def workspace_row(
    session: AsyncSession, workspace_id: uuid.UUID, *, lock: bool = False
) -> MessageRetention | None:
    stmt = select(MessageRetention).where(
        MessageRetention.workspace_id == workspace_id, MessageRetention.conversation_id.is_(None)
    )
    return await session.scalar(stmt.with_for_update() if lock else stmt)


async def workspace_rule(session: AsyncSession, workspace_id: uuid.UUID) -> Rule:
    row = await workspace_row(session, workspace_id)
    return FOREVER if row is None else Rule.of(row)


async def own_row(session: AsyncSession, conversation_id: uuid.UUID) -> MessageRetention | None:
    return await session.scalar(
        select(MessageRetention).where(MessageRetention.conversation_id == conversation_id)
    )


async def exceptions(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> Sequence[tuple[Conversation | None, Rule]]:
    """The conversations with a rule of their own. None in place of one the caller does not
    read: no admin takes messages out of the rule of the workspace unseen by the others."""
    readable = readable_conversations(principal, workspace_id=workspace_id).subquery()
    rows = await session.execute(
        select(Conversation, MessageRetention)
        .select_from(MessageRetention)
        .outerjoin(
            Conversation,
            and_(
                Conversation.id == MessageRetention.conversation_id,
                Conversation.id.in_(select(readable.c.id)),
            ),
        )
        .where(
            MessageRetention.workspace_id == workspace_id,
            MessageRetention.conversation_id.is_not(None),
            ~MessageRetention.follows_workspace,
        )
        .order_by(Conversation.name.nulls_last(), MessageRetention.days, Conversation.id)
    )
    return [(conversation, Rule.of(row)) for conversation, row in rows]


def ensure_own_rule(conversation: Conversation) -> None:
    """A direct or group conversation is as much of the others as of the admin in it."""
    if conversation.kind is not ConversationKind.CHANNEL:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "retention.as_workspace",
            "Direct and group conversations follow the rule of the workspace",
        )


async def confirmation(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    """What an admin types before messages start to go: the name of the workspace."""
    return await session.scalar(select(Workspace.name).where(Workspace.id == workspace_id))


async def _start(
    session: AsyncSession, workspace_id: uuid.UUID, before: Rule, after: Rule, confirm: str | None
) -> datetime:
    """From when ``after`` deletes. Deleting more than before is confirmed by typing, and
    waits a day."""
    if not after.deletes_more_than(before):
        return before.starts_at or datetime.now(UTC)
    if (confirm or "").strip() != (await confirmation(session, workspace_id)).strip():
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "retention.confirm",
            "Type the name of the workspace to confirm that messages will be deleted",
        )
    return datetime.now(UTC) + WAIT


async def _lock(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """One change of the rules of a workspace at a time, and none during a batch of a run."""
    await session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(key_share=True)
    )


def _write(row: MessageRetention, rule: Rule, starts_at: datetime) -> None:
    row.days = rule.days
    row.keep_pinned = rule.keep_pinned
    row.keep_saved = rule.keep_saved
    row.keep_used = rule.keep_used
    row.starts_at = starts_at


async def set_workspace(
    session: AsyncSession, workspace_id: uuid.UUID, rule: Rule, *, confirm: str | None
) -> None:
    await _lock(session, workspace_id)
    row = await workspace_row(session, workspace_id, lock=True)
    before = FOREVER if row is None else Rule.of(row)
    starts_at = await _start(session, workspace_id, before, rule, confirm)
    if row is None:
        row = MessageRetention(workspace_id=workspace_id)
        session.add(row)
    _write(row, rule, starts_at)
    await session.flush()
    await _emit(session, workspace_id, "workspace", workspace_id, before, rule)
    await realtime.publish(session, "retention.updated", {}, realtime.to_workspace(workspace_id))


async def set_conversation(
    session: AsyncSession,
    access: ConversationAccess,
    rule: Rule | None,
    *,
    confirm: str | None,
) -> None:
    """Give a conversation a rule of its own, or None to follow the workspace again."""
    conversation = access.conversation
    ensure_own_rule(conversation)
    workspace_id = conversation.workspace_id
    await _lock(session, workspace_id)
    before = await rule_of(session, conversation.id)
    after = rule or await workspace_rule(session, workspace_id)
    starts_at = await _start(session, workspace_id, before, after, confirm)
    row = await own_row(session, conversation.id)
    followed = row is None or row.follows_workspace
    if row is None:
        row = MessageRetention(workspace_id=workspace_id, conversation_id=conversation.id)
        session.add(row)
    row.follows_workspace = rule is None
    _write(row, rule or FOREVER, starts_at)
    await session.flush()
    await _emit(session, workspace_id, "conversation", conversation.id, before, after)
    if conversation.is_private:
        # The one above is only for who is in it: every admin sees that a rule changed.
        await _emit(
            session, workspace_id, "workspace", workspace_id, before, after, private_channel=True
        )
    if followed != (rule is None) or before != replace(after, starts_at=before.starts_at):
        await record_system(
            session,
            conversation,
            "conversation.retention_changed",
            actor_id=access.user_id,
            before=before.days,
            after=after.days,
        )
        await publish_system(session, conversation)
    await realtime.publish(
        session,
        "retention.updated",
        {"conversation_id": conversation.id},
        recipients(conversation),
    )


async def _emit(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    target_type: str,
    target_id: uuid.UUID,
    before: Rule,
    after: Rule,
    **more: bool,
) -> None:
    await events.emit(
        session,
        "retention.change",
        workspace_id=workspace_id,
        target_type=target_type,
        target_id=target_id,
        metadata={
            "from_days": before.days,
            "to_days": after.days,
            "keep_pinned": after.keep_pinned,
            "keep_saved": after.keep_saved,
            "keep_used": after.keep_used,
            **more,
        },
    )


async def is_admin(session: AsyncSession, principal: Principal, workspace_id: uuid.UUID) -> bool:
    access = await permissions.get_workspace_access(session, principal, workspace_id)
    return access is not None and access.role.at_least(Role.ADMIN)


async def require_admin(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> None:
    if not await is_admin(session, principal, workspace_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "retention.admins_only",
            "Only the admins of the workspace choose how long messages are kept",
        )
