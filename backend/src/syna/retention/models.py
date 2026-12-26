import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class HeldCopy(Base):
    """A row as it was before what it was written from took it away, while its workspace is on
    legal hold. Nothing reads it; it goes in the first night after the hold."""

    __tablename__ = "held_copies"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    table_name: Mapped[str] = mapped_column(String(63))
    row_id: Mapped[uuid.UUID] = mapped_column()
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)


class MessageRetention(UpdatedAtMixin, Base):
    """How long the messages of a workspace, or of one of its conversations, are kept.

    Without a row they are kept forever. The row of a conversation takes the place of the
    one of its workspace, unless it ``follows_workspace``: such a row only says from when.
    """

    __tablename__ = "message_retention"
    __table_args__ = (
        Index(
            "uq_message_retention_workspace",
            "workspace_id",
            unique=True,
            postgresql_where=text("conversation_id IS NULL"),
        ),
        CheckConstraint("days IS NULL OR days >= 30", name="days"),
        CheckConstraint(
            "NOT follows_workspace OR (conversation_id IS NOT NULL AND days IS NULL)",
            name="follows",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), unique=True
    )
    follows_workspace: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # NULL: forever.
    days: Mapped[int | None] = mapped_column(Integer)
    keep_pinned: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    keep_saved: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    keep_used: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Nothing goes before: a day after a rule starts to delete, or to delete more.
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
