"""Creating notifications: who is told about a new message.

What a person is notified of in a conversation follows their preference there:

* ``all``: every message (``message`` in a channel, ``direct_message`` in a
  direct or group conversation), plus what ``mentions`` gives;
* ``mentions``: messages that mention them, by name or with ``[[everyone]]``
  and ``[[here]]``, replies in the threads they follow, and messages with one of the
  words they asked to be told about (``keyword``);
* ``nothing``, or a muted conversation (for ever, or until ``muted_until``):
  nothing.

Someone mentioned by name in a channel they can read but have not joined is
notified too. Being added to a channel by someone else is a notification too
(``conversation_added``, about the conversation itself).

Notifications go to the notification centre (``syna.notifications``), where
conversations are a source: a notification is only created for a person who
can read the conversation, and it only points to its message, so the list shows
what the person can still read when they open it.
"""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, Select, and_, case, delete, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, realtime, weblinks
from syna.auth.models import User
from syna.auth.principal import active_session_principals, principal_of_user
from syna.messaging.access import readable_conversations, readers
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
    Notification,
    NotificationKind,
    NotifyLevel,
    ThreadFollower,
)
from syna.messaging.references import (
    invited_names,
    mentioned_users,
    unreadable_pages,
    with_names,
    without_pages,
)
from syna.notifications import keywords, registry
from syna.notifications.models import NotificationSettings
from syna.notifications.registry import Notice, Ref, Rendered
from syna.permissions import Principal
from syna.workspaces.models import Workspace

# Characters of a message kept in the excerpt of a notification.
EXCERPT_LENGTH = 280
NOTIFY_RANK = {NotifyLevel.NOTHING: 0, NotifyLevel.MENTIONS: 1, NotifyLevel.ALL: 2}


def _muted(member: ConversationMember) -> bool:
    return member.muted or (
        member.muted_until is not None and member.muted_until > datetime.now(UTC)
    )


def _wants(member: ConversationMember) -> bool:
    return not _muted(member) and member.notify is not NotifyLevel.NOTHING


def thread_preferences(
    members: Collection[ConversationMember],
) -> tuple[ConversationMember | None, NotifyLevel | None]:
    """The quietest preference among a principal's readable sources."""
    return (
        next((member for member in members if not _wants(member)), None),
        min((member.notify for member in members), key=NOTIFY_RANK.__getitem__, default=None),
    )


def message_delivery_allowed(
    principal: Principal,
    direct_key: str | ColumnElement,
    *,
    ordinary: bool | ColumnElement[bool],
) -> ColumnElement[bool]:
    """Apply the header's quietest preference to this recipient's readable sources."""
    silenced = or_(
        ConversationMember.muted,
        ConversationMember.muted_until > func.clock_timestamp(),
        ConversationMember.notify == NotifyLevel.NOTHING,
        and_(ordinary, ConversationMember.notify == NotifyLevel.MENTIONS),
    )
    return (
        ~readable_conversations(principal)
        .with_only_columns(Conversation.id)
        .where(
            Conversation.direct_key == direct_key,
            ConversationMember.user_id == principal.user_id,
            silenced,
        )
        .exists()
    )


async def _quietest(
    session: AsyncSession, conversation: Conversation, members: Collection[ConversationMember]
) -> dict[uuid.UUID, tuple[bool, bool]]:
    """Whether notifications are silenced and whether ordinary messages notify."""
    settings = {
        member.user_id: (not _wants(member), member.notify is NotifyLevel.ALL) for member in members
    }
    if not settings or conversation.direct_key is None:
        return settings
    others = await session.scalar(
        select(Conversation.id)
        .where(
            Conversation.direct_key == conversation.direct_key,
            Conversation.id != conversation.id,
        )
        .limit(1)
    )
    if others is None:
        return settings
    for member in members:
        if settings[member.user_id][0]:
            continue
        principals = await active_session_principals(session, member.user_id)
        if not principals:
            principals = [await principal_of_user(session, member.user_id)]
        levels = []
        for principal in principals:
            readable = readable_conversations(principal).where(
                Conversation.direct_key == conversation.direct_key,
                ConversationMember.user_id == member.user_id,
            )
            rows = (await session.execute(readable)).all()
            if not any(source.id == conversation.id for source, _, _, _ in rows):
                continue
            muted, level = thread_preferences([source_member for _, source_member, _, _ in rows])
            if muted is None:
                levels.append(level)
        # There is one account notification. Create it if a context that can read
        # this message allows the delivery, without carrying preferences across contexts.
        settings[member.user_id] = not levels, NotifyLevel.ALL in levels
    return settings


async def _create(
    session: AsyncSession,
    conversation: Conversation,
    message: Message,
    wanted: dict[uuid.UUID, NotificationKind],
) -> list[Notification]:
    """Notify the people who can read the conversation, once per message."""
    by_kind: dict[NotificationKind, list[uuid.UUID]] = {}
    for user_id, kind in wanted.items():
        by_kind.setdefault(kind, []).append(user_id)
    created: list[Notification] = []
    for kind, user_ids in by_kind.items():
        created += await registry.create(
            session,
            Notice(
                kind=kind,
                workspace_id=conversation.workspace_id,
                user_ids=user_ids,
                source=Ref("conversation", conversation.id),
                target=Ref("message", message.id),
                actor_id=message.author_id,
                thread_id=message.thread_root_id,
                conversation_id=conversation.id,
                message_id=message.id,
            ),
        )
    return created


async def mentioned_people(
    session: AsyncSession, conversation: Conversation, message: Message
) -> set[uuid.UUID]:
    """Who the message mentions by name or in a group. Its author's groups leave them out."""
    from syna.messaging import groups

    named = mentioned_users(message.mentions)
    grouped = await groups.people(session, conversation.workspace_id, message.mentions)
    return named | (grouped - {message.author_id})


async def _alerted(
    session: AsyncSession, conversation: Conversation, message: Message
) -> set[uuid.UUID]:
    """The members who follow a word the message holds. Never for a message written from
    something they may not read: being told would say what is in it."""
    from syna.messaging.messages import withheld

    rows = await session.execute(
        select(NotificationSettings.user_id, NotificationSettings.keywords)
        .join(ConversationMember, ConversationMember.user_id == NotificationSettings.user_id)
        .where(
            ConversationMember.conversation_id == conversation.id,
            NotificationSettings.user_id.is_distinct_from(message.author_id),
            func.cardinality(NotificationSettings.keywords) > 0,
        )
    )
    # The words of a link to a page are often its title, which a member may not read.
    text = keywords.prepared(without_pages(message.body))
    found = {user_id for user_id, words in rows if keywords.holds(text, words)}
    if message.author_kind is AuthorKind.ASSISTANT or "input_ids" in (message.integration or {}):
        for user_id in list(found):
            reader = await principal_of_user(session, user_id)
            if message.id in await withheld(session, [message], reader):
                found.discard(user_id)
    return found


async def notify_message(
    session: AsyncSession, conversation: Conversation, message: Message, root: Message | None
) -> list[Notification]:
    """Create the notifications of a new message."""
    mentioned = await mentioned_people(session, conversation, message)
    kinds = {mention["type"] for mention in message.mentions}
    everyone, here = "everyone" in kinds, "here" in kinds
    direct = conversation.kind is not ConversationKind.CHANNEL
    in_timeline = root is None or message.broadcast
    followers: set[uuid.UUID] = set()
    if root is not None:
        followers = set(
            await session.scalars(
                select(ThreadFollower.user_id).where(
                    ThreadFollower.root_id == root.id, ThreadFollower.following
                )
            )
        )

    alerted = await _alerted(session, conversation, message)

    # Only the memberships that can lead to a notification are loaded.
    stmt = select(ConversationMember).where(ConversationMember.conversation_id == conversation.id)
    if not (everyone or here or direct):
        concerned = ConversationMember.user_id.in_(mentioned | followers | alerted)
        if in_timeline:
            concerned |= ConversationMember.notify == NotifyLevel.ALL
        stmt = stmt.where(concerned)
    members = {member.user_id: member for member in await session.scalars(stmt)}
    present: set[uuid.UUID] = set()
    if here:
        presence = await realtime.presence_of(session, list(members))
        present = {user_id for user_id, state in presence.items() if state == "online"}

    settings = await _quietest(session, conversation, members.values())
    wanted: dict[uuid.UUID, NotificationKind] = {}
    for user_id, (silenced, all_messages) in settings.items():
        if silenced:
            continue
        if user_id in mentioned or everyone or user_id in present:
            wanted[user_id] = NotificationKind.MENTION
        elif user_id in followers:
            wanted[user_id] = NotificationKind.THREAD_REPLY
        elif user_id in alerted:
            wanted[user_id] = NotificationKind.KEYWORD
        elif all_messages and (direct or in_timeline):
            wanted[user_id] = (
                NotificationKind.DIRECT_MESSAGE if direct else NotificationKind.MESSAGE
            )
    for user_id in mentioned - members.keys():
        wanted[user_id] = NotificationKind.MENTION
    return await _create(session, conversation, message, wanted)


async def notify_mentions(
    session: AsyncSession,
    conversation: Conversation,
    message: Message,
    user_ids: Collection[uuid.UUID],
) -> list[Notification]:
    """Notify people an edit of the message started mentioning by name."""
    if not user_ids:
        return []
    members = await session.scalars(
        select(ConversationMember).where(
            ConversationMember.conversation_id == conversation.id,
            ConversationMember.user_id.in_(user_ids),
        )
    )
    settings = await _quietest(session, conversation, members.all())
    silenced = {user_id for user_id, (muted, _) in settings.items() if muted}
    wanted = dict.fromkeys(set(user_ids) - silenced, NotificationKind.MENTION)
    return await _create(session, conversation, message, wanted)


async def publish_notifications(session: AsyncSession, notifications: list[Notification]) -> None:
    """Tell the people notified (``notification.created``)."""
    await registry.publish(session, notifications)


async def forget_reminder(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
) -> None:
    stmt = delete(Notification).where(
        Notification.source_id == conversation_id,
        Notification.kind == NotificationKind.MESSAGE_REMINDER,
        Notification.target_type == "message",
        Notification.target_id == message_id,
    )
    if user_id is not None:
        stmt = stmt.where(Notification.user_id == user_id)
    await session.execute(stmt)


# --- Conversations as a source of the notification centre -------------------


class ConversationSource:
    name = "conversation"

    def tenancy(self) -> Select:
        return select(Conversation.id, Conversation.workspace_id, Conversation.project_id)

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        """A token without the conversations option sees no conversation notification at
        all; one limited to projects or a level, none of a direct conversation: the
        conversations it reads."""
        return readable_conversations(principal, workspace_id=workspace_id).with_only_columns(
            Conversation.id
        )

    def target_visible(self, principal: Principal):
        from syna.messaging.messages import content_visible

        return or_(
            Notification.target_type != "message",
            select(1)
            .where(
                Message.id == Notification.target_id,
                Message.deleted_at.is_(None),
                Message.conversation_id == Notification.source_id,
                content_visible(principal),
            )
            .correlate(Notification)
            .exists(),
        )

    def delivery_visible(self, principal: Principal) -> ColumnElement[bool]:
        from syna.messaging.messages import reminder_visible

        key = (
            select(Conversation.direct_key)
            .where(Conversation.id == Notification.source_id)
            .correlate(Notification)
            .scalar_subquery()
        )
        reminder = (
            select(1)
            .where(
                Message.id == Notification.target_id,
                Message.conversation_id == Notification.source_id,
                reminder_visible(principal),
            )
            .correlate(Notification)
            .exists()
            if principal.token_id is None and not principal.is_bot
            else false()
        )
        return case(
            (Notification.kind == NotificationKind.MESSAGE_REMINDER, reminder),
            else_=or_(
                Notification.target_type != "message",
                message_delivery_allowed(
                    principal, key, ordinary=Notification.kind == NotificationKind.DIRECT_MESSAGE
                ),
            ),
        )

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        conversation = await session.get(Conversation, source_id)
        if conversation is None or conversation.workspace_id != workspace_id:
            return set()
        return await readers(session, conversation, user_ids)

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        rows = await session.scalars(
            select(ConversationMember.user_id).where(
                ConversationMember.conversation_id == source_id,
                ConversationMember.user_id.in_(user_ids),
                or_(
                    ConversationMember.muted,
                    ConversationMember.muted_until > func.now(),
                    ConversationMember.notify == NotifyLevel.NOTHING,
                ),
            )
        )
        return set(rows)

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, Rendered]:
        eligible = set(
            await session.scalars(
                select(Notification.id).where(
                    Notification.id.in_([notification.id for notification in notifications]),
                    Notification.user_id == principal.user_id,
                    self.delivery_visible(principal),
                )
            )
        )
        notifications = [
            notification for notification in notifications if notification.id in eligible
        ]
        ids = {notification.source_id for notification in notifications}
        readable = self.readable(principal, None).where(Conversation.id.in_(ids))
        conversations = {
            row.id: row
            for row in await session.scalars(
                select(Conversation).where(Conversation.id.in_(readable.scalar_subquery()))
            )
        }
        slugs = dict(
            (
                await session.execute(
                    select(Workspace.id, Workspace.slug).where(
                        Workspace.id.in_({c.workspace_id for c in conversations.values()})
                    )
                )
            ).all()
        )
        message_ids = {n.target_id for n in notifications if n.target_type == "message"}
        messages = {
            message.id: message
            for message in await session.scalars(
                select(Message).where(Message.id.in_(message_ids), Message.deleted_at.is_(None))
            )
        }
        people = {
            uuid.UUID(mention["id"])
            for message in messages.values()
            for mention in message.mentions
            if mention["type"] == "user"
        }
        names = dict(
            (await session.execute(select(User.id, User.name).where(User.id.in_(people)))).all()
        )
        from syna.messaging import groups
        from syna.messaging.messages import withheld

        hidden = await withheld(session, list(messages.values()), principal)
        hidden_pages = await unreadable_pages(
            session, principal, (message.body for message in messages.values())
        )
        derived = await _derived_levels(session, list(messages.values()))
        rendered: dict[uuid.UUID, Rendered] = {}
        for notification in notifications:
            conversation = conversations.get(notification.source_id)
            if conversation is None:
                continue
            slug = slugs[conversation.workspace_id]
            path = weblinks.conversation(slug, conversation.id)
            excerpt = None
            level_rank = conversation.level_rank
            if notification.target_type == "message":
                message = messages.get(notification.target_id)
                if message is None or message.id in hidden:
                    continue
                path = weblinks.message(slug, conversation.id, message.id, message.thread_root_id)
                excerpt = with_names(
                    without_pages(message.body, hidden_pages),
                    names
                    | invited_names(message.mentions)
                    | await groups.names(session, conversation.workspace_id, message.mentions),
                )
                excerpt = excerpt[:EXCERPT_LENGTH] or None
                if message.id in derived:
                    level_rank = max(level_rank or 0, derived[message.id])
            name = f"#{conversation.name}" if conversation.name is not None else None
            rendered[notification.id] = Rendered(
                place=name,
                excerpt=excerpt,
                path=path,
                withheld=notification.target_id in hidden,
                level_rank=level_rank,
            )
        return rendered


async def _derived_levels(session: AsyncSession, messages: list[Message]) -> dict[uuid.UUID, int]:
    """The current input levels of derived posts, with each answer's stored level as a floor."""
    from syna.memory.models import MemoryItem

    derived: dict[uuid.UUID, int] = {}
    inputs: dict[uuid.UUID, set[uuid.UUID]] = {}
    for message in messages:
        ids = (message.integration or {}).get("input_ids")
        if ids:
            inputs[message.id] = {uuid.UUID(item_id) for item_id in ids}
    answers = [m.id for m in messages if m.author_kind is AuthorKind.ASSISTANT]
    if answers:
        for reply_id, item_ids, rank in await session.execute(
            select(
                AssistantRequest.reply_id, AssistantRequest.item_ids, AssistantRequest.level_rank
            ).where(AssistantRequest.reply_id.in_(answers))
        ):
            if rank is not None:
                derived[reply_id] = rank
            if item_ids:
                inputs.setdefault(reply_id, set()).update(item_ids)
    if not inputs:
        return derived
    levels = dict(
        (
            await session.execute(
                select(MemoryItem.id, MemoryItem.level_rank).where(
                    MemoryItem.id.in_(set().union(*inputs.values()))
                )
            )
        ).all()
    )
    for message_id, ids in inputs.items():
        input_rank = max(levels.get(item_id, 0) for item_id in ids)
        derived[message_id] = max(derived.get(message_id, 0), input_rank)
    return derived


registry.register_source(ConversationSource())


@registry.on("conversation_member.add")
async def _added(session: AsyncSession, event: events.Event) -> list[Notice]:
    """Someone added the person to a channel (joining by oneself notifies nobody)."""
    if event.metadata.get("via") != "add" or event.target_id is None:
        return []
    conversation_id = uuid.UUID(event.target_id)
    return [
        Notice(
            kind=NotificationKind.CONVERSATION_ADDED,
            workspace_id=event.workspace_id,
            user_ids=[uuid.UUID(str(event.metadata["user_id"]))],
            source=Ref("conversation", conversation_id),
            target=Ref("conversation", conversation_id),
            actor_id=event.actor_user_id,
            conversation_id=conversation_id,
        )
    ]
