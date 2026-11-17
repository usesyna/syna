"""Tables of bots and integrations: bots and the conversations they are in.

Imported by ``syna.messaging.models``, so they are part of the metadata like
every other table of the domain.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum

__all__ = [
    "Bot",
    "BotCommand",
    "BotDelivery",
    "BotDeliveryStatus",
    "CommandInvocation",
    "ConversationBot",
]


class Bot(UpdatedAtMixin, Base):
    """A bot of a workspace, managed by its admins.

    It acts through an account of kind ``bot`` (``user_id``) whose tokens are
    personal access tokens; it has no workspace membership. It reads and writes
    only the conversations it was added to (:class:`ConversationBot`).
    """

    __tablename__ = "bots"
    __table_args__ = (
        # Target of the composite foreign key of conversation_bots.
        UniqueConstraint("workspace_id", "id"),
        # People tell bots apart by their name.
        UniqueConstraint("workspace_id", "name"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(500), server_default="")
    # An emoji, or the ``:name:`` of a custom one. Never a remote image.
    avatar: Mapped[str] = mapped_column(String(64), server_default="")
    installed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # A deactivated bot's account is inactive too: its tokens and streams stop at once.
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Signed outgoing events (``syna.messaging.outgoing``). The secret is encrypted.
    events_url: Mapped[str | None] = mapped_column(String(2048))
    events_secret: Mapped[str | None] = mapped_column(Text)
    events_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Why the events were paused, in plain language.
    events_pause_reason: Mapped[str | None] = mapped_column(String(300))
    # The current run of failed attempts: when it started and how long it is.
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_count: Mapped[int] = mapped_column(Integer, server_default="0")


class ConversationBot(Base):
    """A bot in a conversation. Removing it, or the bot, ends its access at once."""

    __tablename__ = "conversation_bots"
    __table_args__ = (
        UniqueConstraint("conversation_id", "bot_id"),
        ForeignKeyConstraint(
            ["workspace_id", "conversation_id"],
            ["conversations.workspace_id", "conversations.id"],
            name="fk_conversation_bots_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "bot_id"],
            ["bots.workspace_id", "bots.id"],
            name="fk_conversation_bots_bot",
            ondelete="CASCADE",
        ),
        Index(None, "bot_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    conversation_id: Mapped[uuid.UUID] = mapped_column()
    bot_id: Mapped[uuid.UUID] = mapped_column()
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class BotDeliveryStatus(enum.StrEnum):
    # Waiting for its next attempt.
    PENDING = "pending"
    DELIVERED = "delivered"
    # Every attempt failed.
    FAILED = "failed"
    # Not sent: the events were paused or turned off, or the message was deleted meanwhile.
    DROPPED = "dropped"


class BotDelivery(Base):
    """A signed request carrying one event to a bot, and how it went.

    ``payload`` is what is sent (the event as the realtime stream carries it,
    which the bot may read anyway); it is cleared once the delivery is settled.
    The log keeps the status only.
    """

    __tablename__ = "bot_deliveries"
    __table_args__ = (
        Index(None, "bot_id", "created_at"),
        Index(
            "ix_bot_deliveries_pending",
            "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(64))
    # What the payload carries the content of, as in ``realtime_events.subject``.
    subject: Mapped[str | None] = mapped_column(String(100))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[BotDeliveryStatus] = mapped_column(string_enum(BotDeliveryStatus, "status"))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The HTTP status of the last answer, when there was one.
    response_status: Mapped[int | None] = mapped_column(Integer)
    # What went wrong with the last attempt, in plain language.
    error: Mapped[str | None] = mapped_column(String(300))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BotCommand(Base):
    """A slash command a bot offers. Names are unique in the workspace."""

    __tablename__ = "bot_commands"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name"),
        ForeignKeyConstraint(
            ["workspace_id", "bot_id"],
            ["bots.workspace_id", "bots.id"],
            name="fk_bot_commands_bot",
            ondelete="CASCADE",
        ),
        Index(None, "bot_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    bot_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(200), server_default="")
    argument_hint: Mapped[str] = mapped_column(String(100), server_default="")


class CommandInvocation(Base):
    """A command a person invoked, and the handle its bot answers with (stored hashed)."""

    __tablename__ = "command_invocations"
    __table_args__ = (Index(None, "expires_at"),)

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    thread_root_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    command: Mapped[str] = mapped_column(String(32))
    handle_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
