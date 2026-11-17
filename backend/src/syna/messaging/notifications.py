"""Creating notifications: who is told about a new message.

What a person is notified of in a conversation follows their preference there:

* ``all``: every message (``message`` in a channel, ``direct_message`` in a
  direct or group conversation), plus what ``mentions`` gives;
* ``mentions``: messages that mention them, by name or with ``[[everyone]]``
  and ``[[here]]``, and replies in the threads they follow;
* ``nothing``, or a muted conversation: nothing.

Someone mentioned by name in a channel they can read but have not joined is
notified too. A notification is only created for a person who can read the
conversation, and it only points to its message: the list shows what the
person can still read when they open it (``syna.messaging.reads``).
"""

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.messaging.access import readers
from syna.messaging.models import (
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
    Notification,
    NotificationKind,
    NotifyLevel,
    ThreadFollower,
)
from syna.messaging.references import mentioned_users


async def _create(
    session: AsyncSession,
    conversation: Conversation,
    message: Message,
    wanted: dict[uuid.UUID, NotificationKind],
) -> list[Notification]:
    """Notify the people who can read the conversation, once per message."""
    wanted.pop(message.author_id, None)
    allowed = await readers(session, conversation, list(wanted))
    if not allowed:
        return []
    created = await session.scalars(
        insert(Notification)
        .values(
            [
                {
                    "workspace_id": conversation.workspace_id,
                    "user_id": user_id,
                    "kind": wanted[user_id],
                    "conversation_id": conversation.id,
                    "message_id": message.id,
                    "actor_id": message.author_id,
                }
                for user_id in allowed
            ]
        )
        .on_conflict_do_nothing()
        .returning(Notification)
    )
    return list(created)


def _wants(member: ConversationMember) -> bool:
    return not member.muted and member.notify is not NotifyLevel.NOTHING


async def notify_message(
    session: AsyncSession, conversation: Conversation, message: Message, root: Message | None
) -> list[Notification]:
    """Create the notifications of a new message."""
    mentioned = mentioned_users(message.mentions)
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

    # Only the memberships that can lead to a notification are loaded.
    stmt = select(ConversationMember).where(ConversationMember.conversation_id == conversation.id)
    if not (everyone or here or direct):
        concerned = ConversationMember.user_id.in_(mentioned | followers)
        if in_timeline:
            concerned |= ConversationMember.notify == NotifyLevel.ALL
        stmt = stmt.where(concerned)
    members = {member.user_id: member for member in await session.scalars(stmt)}
    present: set[uuid.UUID] = set()
    if here:
        presence = await realtime.presence_of(session, list(members))
        present = {user_id for user_id, state in presence.items() if state == "online"}

    wanted: dict[uuid.UUID, NotificationKind] = {}
    for user_id, member in members.items():
        if not _wants(member):
            continue
        if user_id in mentioned or everyone or user_id in present:
            wanted[user_id] = NotificationKind.MENTION
        elif user_id in followers:
            wanted[user_id] = NotificationKind.THREAD_REPLY
        elif member.notify is NotifyLevel.ALL and (direct or in_timeline):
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
    silenced = {member.user_id for member in members if not _wants(member)}
    wanted = dict.fromkeys(set(user_ids) - silenced, NotificationKind.MENTION)
    return await _create(session, conversation, message, wanted)


async def publish_notifications(session: AsyncSession, notifications: list[Notification]) -> None:
    """Tell the people notified, with one event per kind of notification."""
    by_kind: dict[NotificationKind, list[Notification]] = {}
    for notification in notifications:
        by_kind.setdefault(notification.kind, []).append(notification)
    for kind, group in by_kind.items():
        first = group[0]
        await realtime.publish(
            session,
            "notification.created",
            {
                "kind": kind,
                "conversation_id": first.conversation_id,
                "message_id": first.message_id,
                "actor_id": first.actor_id,
            },
            realtime.to_users(
                [notification.user_id for notification in group], workspace_id=first.workspace_id
            ),
        )
