"""Conversations, their members and messages, and what each person keeps about them."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class ConversationKind(enum.StrEnum):
    CHANNEL = "channel"
    # Between two people (or one person and themselves).
    DIRECT = "direct"
    # Between three or more people.
    GROUP = "group"


class NotifyLevel(enum.StrEnum):
    ALL = "all"
    MENTIONS = "mentions"
    NOTHING = "nothing"


class NotificationKind(enum.StrEnum):
    MENTION = "mention"
    DIRECT_MESSAGE = "direct_message"
    THREAD_REPLY = "thread_reply"
    # A message with a word the person asked to be told about.
    KEYWORD = "keyword"
    # A message of a channel the person asked to be notified of entirely.
    MESSAGE = "message"
    # Someone added the person to a channel.
    CONVERSATION_ADDED = "conversation_added"
    MESSAGE_REMINDER = "message_reminder"


# The ``source`` of what automation rules post as integrations: ``automation:<rule id>``.
RULE_SOURCE_PREFIX = "automation:"
# What agents post (``syna.agents``) follows what rules post: ``automation:agent:<agent id>``.
AGENT_SOURCE_PREFIX = f"{RULE_SOURCE_PREFIX}agent:"
# The ``source`` of what was brought in from Slack.
SLACK_SOURCE = "slack"


def from_slack(integration: dict[str, Any] | None) -> bool:
    """Whether a message (by its ``integration``) came with a history of Slack. Its author, a
    member too, is who the archive says: its text is untrusted, never the member's own words."""
    return (integration or {}).get("source") == SLACK_SOURCE


class AuthorKind(enum.StrEnum):
    """Who wrote a message. Text of bots and integrations is untrusted input."""

    PERSON = "person"
    # A bot account of the workspace (``author_id`` is its account).
    BOT = "bot"
    # An incoming webhook or another domain posting as a named integration (no author).
    INTEGRATION = "integration"
    # The built-in assistant (no author).
    ASSISTANT = "assistant"
    # What happened to the conversation itself (``Message.system_event``): no author, no text.
    SYSTEM = "system"


class TranscriptState(enum.StrEnum):
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class Conversation(UpdatedAtMixin, Base):
    """A channel of a project, or a direct conversation of a workspace.

    A channel is content of its project at ``level_rank``; when ``is_private``
    it is also restricted to its members. A direct or group conversation has no
    project and no level: it is between ``participant_ids``, a set that identifies it
    (``direct_key``) and that only a group conversation changes.
    """

    __tablename__ = "conversations"
    __table_args__ = (
        # Target of the composite foreign key of conversation_members.
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_conversations_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_conversations_level",
        ),
        # No ON DELETE action, like the content an audience restricts.
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_conversations_audience",
        ),
        CheckConstraint(
            "kind <> 'channel' OR (project_id IS NOT NULL AND level_rank IS NOT NULL "
            "AND name IS NOT NULL AND direct_key IS NULL AND participant_ids IS NULL)",
            name="channel_shape",
        ),
        CheckConstraint(
            "kind = 'channel' OR (project_id IS NULL AND level_rank IS NULL AND name IS NULL "
            "AND is_private AND direct_key IS NOT NULL AND participant_ids IS NOT NULL)",
            name="direct_shape",
        ),
        CheckConstraint(
            "page_id IS NULL OR (kind = 'channel' AND NOT is_private AND exclude_from_memory)",
            name="row_shape",
        ),
        # One direct conversation per set of people in a workspace.
        Index(
            "uq_conversations_workspace_id_direct_key",
            "workspace_id",
            "direct_key",
            unique=True,
            postgresql_where=text("direct_key IS NOT NULL"),
        ),
        Index(None, "project_id"),
        Index(
            "ix_conversations_direct_key",
            "direct_key",
            postgresql_where=text("direct_key IS NOT NULL"),
        ),
        Index(
            "ix_conversations_memory_rebuild",
            "memory_rebuild_requested_at",
            postgresql_where=text("memory_rebuild_requested_at IS NOT NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    kind: Mapped[ConversationKind] = mapped_column(string_enum(ConversationKind, "kind"))
    is_private: Mapped[bool] = mapped_column(Boolean)
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    level_rank: Mapped[int | None] = mapped_column(Integer)
    # Names are not unique in the database: a clash with a private channel the
    # creator cannot see must not reveal that the channel exists.
    name: Mapped[str | None] = mapped_column(String(80))
    topic: Mapped[str] = mapped_column(String(250), server_default="")
    description: Mapped[str] = mapped_column(Text, server_default="")
    # Messages of an excluded conversation are not mirrored into memory.
    exclude_from_memory: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # A channel its members also find in the list of every other workspace they open.
    # Direct and group conversations always are; who reads it does not change.
    show_in_all_workspaces: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # An announcement channel: only its managers start messages, everyone replies in threads.
    managers_post: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Shown once to each person who joins the channel from then on; empty for none.
    welcome: Mapped[str] = mapped_column(Text, server_default="")
    # The people who read what the conversation has in the memory (syna.audiences):
    # exactly its members. Given when it becomes private and kept from then on.
    audience_id: Mapped[uuid.UUID | None] = mapped_column()
    # The conversation of a restricted row has the audience of the row instead.
    # Set when every memory item of the conversation has to be written again.
    memory_rebuild_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The row this channel is the conversation of. Only who can open the row reads it, and it
    # stays out of the memory (``access.row_open``, ``row_conversations``).
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), unique=True
    )
    direct_key: Mapped[str | None] = mapped_column(String(64))
    participant_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Sequence of the newest message. Posting locks this row, so sequences follow
    # the commit order inside a conversation.
    last_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def limited_to(self) -> uuid.UUID | None:
        """The audience that restricts it now: of its members while it is private, or of its
        row. A channel made public again keeps an audience that no longer restricts it."""
        return self.audience_id if self.is_private or self.page_id is not None else None


class ConversationMember(Base):
    """A person in a conversation, with their read position and preferences.

    The membership ends with the workspace membership (composite foreign key),
    so someone who comes back to a workspace does not silently regain their
    private channels.
    """

    __tablename__ = "conversation_members"
    __table_args__ = (
        UniqueConstraint("conversation_id", "user_id"),
        ForeignKeyConstraint(
            ["workspace_id", "conversation_id"],
            ["conversations.workspace_id", "conversations.id"],
            name="fk_conversation_members_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_conversation_members_workspace_member",
            ondelete="CASCADE",
        ),
        Index(None, "user_id", "workspace_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    conversation_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
    is_manager: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Sequence of the last message the person has read.
    last_read_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    notify: Mapped[NotifyLevel] = mapped_column(string_enum(NotifyLevel, "notify"))
    # For ever; ``muted_until`` mutes until a time.
    muted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    muted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Joined a channel with a welcome and has not closed it yet.
    welcome_pending: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The primary draft identity and any previous identities for this group reader.
    draft_identities: Mapped[list[str] | None] = mapped_column(ARRAY(String(70)))


class Message(Base):
    """A message. ``seq`` orders the messages of a conversation and is the cursor of
    history pagination and of read positions."""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "seq"),
        Index("ix_messages_conversation_time", "conversation_id", "created_at", "id"),
        # The main timeline of a conversation: everything but replies kept in their thread.
        Index(
            "ix_messages_timeline",
            "conversation_id",
            "seq",
            postgresql_where=text("thread_root_id IS NULL OR broadcast"),
        ),
        Index(
            None,
            "thread_root_id",
            "seq",
            postgresql_where=text("thread_root_id IS NOT NULL"),
        ),
        Index(
            "ix_messages_pinned",
            "conversation_id",
            "pinned_at",
            postgresql_where=text("pinned_at IS NOT NULL"),
        ),
        # A message sent again, because its answer was lost, is there once.
        Index(
            "uq_messages_author_attempt",
            "author_id",
            "attempt_id",
            unique=True,
            postgresql_where=text("attempt_id IS NOT NULL"),
        ),
        Index("ix_messages_search", "search", postgresql_using="gin"),
        # Those that mention people who have not joined yet (``syna.workspaces.invited_mentions``).
        Index(
            "ix_messages_invited",
            "conversation_id",
            postgresql_where=text("""mentions @> '[{"type": "invited"}]'"""),
        ),
        Index(None, "import_id", postgresql_where=text("import_id IS NOT NULL")),
        Index(
            "ix_messages_memory_sync",
            "conversation_id",
            "memory_sync_requested_at",
            postgresql_where=text("memory_sync_requested_at IS NOT NULL"),
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(BigInteger)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    author_kind: Mapped[AuthorKind] = mapped_column(
        string_enum(AuthorKind, "author_kind"), server_default=AuthorKind.PERSON.value
    )
    # Chosen by the client that sent it (``messages.earlier_attempt``).
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # Of what was sent with it, and where: the message itself may be edited since.
    attempt_digest: Mapped[str | None] = mapped_column(String(64))
    # Integrations: {"name", "icon", "source"} shown as the author (``syna.messaging.hooks``).
    integration: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # System messages: {"event", "actor_id", "user_id", "from", "to"} (``syna.messaging.system``).
    system_event: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Previews of the external links (``syna.messaging.previews``): [{"url", "title",
    # "description", "site_name"}], or {"url", "removed": true} once the author removed one.
    link_previews: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    # Markdown. Emptied when the message is deleted: the row stays as a tombstone.
    body: Mapped[str] = mapped_column(Text)
    # What the body refers to, as data: [{"type": "user", "id": "..."}, {"type": "everyone"}].
    # Never a name or a title: whoever renders a reference resolves it with its own access.
    mentions: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    # Set on a reply: the first message of its thread.
    thread_root_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE")
    )
    # A reply also sent to the main timeline of the conversation.
    broadcast: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Kept on the first message of a thread.
    reply_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    reply_user_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    last_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when the message was posted, edited or deleted and the memory has not
    # followed yet (syna.messaging.mirror).
    memory_sync_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pinned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pinned_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # A forwarded message: the original it quotes, and the quote as it was then, {"author_id",
    # "author_name", "body", "created_at", "files"}. The text goes when the original is deleted.
    forwarded_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
    forwarded: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Brought in from Slack (``syna.slack_import``): it never counts as unread. Its
    # ``integration`` is {"source": "slack"}, with the "name" of an author who is not a member
    # and the "reactions" of such people, {emoji: [name]}.
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("slack_imports.id", ondelete="SET NULL")
    )
    # A poll: the body is its question, {"options": [text], "multiple", "closed_at"}. An
    # option is known by its position (``MessageVote``).
    poll: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Buttons a bot put under its message (``syna.messaging.buttons``): {"items": [{"id",
    # "label", "style"}], "chosen": {"id", "user_id", "at"} or null}.
    buttons: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # No stemming: conversations mix languages.
    search: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', body)", persisted=True)
    )


class MessageRevision(Base):
    """A previous text of an edited message. ``created_at`` is when it was replaced."""

    __tablename__ = "message_revisions"

    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    body: Mapped[str] = mapped_column(Text)
    written_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MessageReaction(Base):
    __tablename__ = "message_reactions"
    __table_args__ = (UniqueConstraint("message_id", "user_id", "emoji"),)

    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # A Unicode emoji, or the ``:name:`` of a custom one.
    emoji: Mapped[str] = mapped_column(String(64))
    # The custom emoji ``emoji`` names; NULL once it is removed (the name stays, as text).
    custom_emoji_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("custom_emoji.id", ondelete="SET NULL")
    )


class MessageVote(Base):
    """An option of a poll somebody chose."""

    __tablename__ = "message_votes"
    __table_args__ = (UniqueConstraint("message_id", "user_id", "option"),)

    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    option: Mapped[int] = mapped_column(Integer)


class MessageAttachment(Base):
    """A file uploaded to a conversation, attached to a message once it is posted.

    The file is an attachment of ``syna.storage`` without a project: it is read
    only through the conversation, by whoever can read the conversation.
    """

    __tablename__ = "message_attachments"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    # NULL until the uploader posts the message.
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), unique=True
    )
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # What is said in a recording (``voice``): None while nothing writes it out.
    transcript: Mapped[str | None] = mapped_column(Text)
    transcript_state: Mapped[TranscriptState | None] = mapped_column(
        string_enum(TranscriptState, "transcript_state")
    )


class MessageRow(Base):
    """A row of a database made from a message, shown live under it."""

    __tablename__ = "message_rows"
    __table_args__ = (UniqueConstraint("message_id", "row_id"),)

    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    row_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class SavedMessage(Base):
    """A message a person saved for later. Private to that person."""

    __tablename__ = "saved_messages"
    __table_args__ = (
        UniqueConstraint("user_id", "message_id"),
        Index(None, "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )


class MessageDraft(Base):
    """A message a person started and did not send. Private to that person; ``content`` is null
    once it was sent or emptied (see :mod:`syna.messaging.drafts`)."""

    __tablename__ = "message_drafts"
    __table_args__ = (UniqueConstraint("user_id", "key"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(220))
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ThreadFollower(Base):
    """Who is notified of the replies of a thread. ``following`` false records an
    explicit choice to stop, which replying or being mentioned later does not undo.
    ``explicit`` marks a person who chose to follow it, not one made a follower by writing in
    it or being mentioned in a reply."""

    __tablename__ = "thread_followers"
    __table_args__ = (UniqueConstraint("root_id", "user_id"),)

    root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    following: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    explicit: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class CustomEmoji(Base):
    """An emoji of a workspace (``syna.messaging.emoji``): ``:name:`` and a small image."""

    __tablename__ = "custom_emoji"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(48))
    # A file of the workspace that no project owns (syna.storage).
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), unique=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class WorkspaceGif(Base):
    """A GIF of the library of a workspace (``syna.messaging.gifs``)."""

    __tablename__ = "workspace_gifs"
    __table_args__ = (Index(None, "workspace_id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    # A file of the workspace that no project owns (syna.storage).
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), unique=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class ScheduledState(enum.StrEnum):
    PENDING = "pending"
    SENT = "sent"
    # Not sent at its time: ``failure`` says why. Scheduling it again makes it pending.
    FAILED = "failed"


class MessageReminder(Base):
    """A person's pending reminder for a message. It stores no message content."""

    __tablename__ = "message_reminders"
    __table_args__ = (UniqueConstraint("user_id", "message_id"), Index(None, "due_at"))

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ScheduledMessage(UpdatedAtMixin, Base):
    """A message its author wants posted later (``syna.messaging.scheduled``).

    Visible to its author only, and not a message until it is sent: nothing is
    mirrored, searched or notified before.
    """

    __tablename__ = "scheduled_messages"
    __table_args__ = (
        Index(None, "author_id", "send_at"),
        Index(
            "ix_scheduled_messages_pending",
            "send_at",
            postgresql_where=text("state = 'pending'"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The access token that scheduled it, None from a browser session. Not a foreign key: a
    # revoked token leaves its id here, and the message is then not sent.
    token_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    thread_root_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE")
    )
    body: Mapped[str] = mapped_column(Text)
    broadcast: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Files the author uploaded to the conversation for it (``MessageAttachment``).
    attachment_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    send_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[ScheduledState] = mapped_column(string_enum(ScheduledState, "state"))
    failure: Mapped[str | None] = mapped_column(String(64))
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserStatus(UpdatedAtMixin, Base):
    """The custom status a person shows next to their name."""

    __tablename__ = "user_statuses"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    text: Mapped[str] = mapped_column(String(100), server_default="")
    emoji: Mapped[str] = mapped_column(String(64), server_default="")
    # NULL: until the person clears it.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# The tables of bots and integrations live in their own module; the notifications of
# messages live in the notification centre of each person.
from syna.messaging.integration_models import *  # noqa: E402, F403
from syna.notifications.models import Notification  # noqa: E402, F401
