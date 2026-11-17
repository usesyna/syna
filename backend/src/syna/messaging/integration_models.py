"""Tables of bots and integrations: bots and the conversations they are in.

Imported by ``syna.messaging.models``, so they are part of the metadata like
every other table of the domain.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin

__all__ = ["Bot", "ConversationBot"]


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
