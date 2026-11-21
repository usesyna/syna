"""Claude Code install grants and the destinations of its hooks."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class ClaudeCodeInstall(Base):
    __tablename__ = "claude_code_installs"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    grant_hash: Mapped[str] = mapped_column(String(64), unique=True)
    terminal_challenge: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    downloads: Mapped[list[str]] = mapped_column(ARRAY(String(32)), server_default=text("'{}'"))
    scope: Mapped[str] = mapped_column(String(12))
    level_rank: Mapped[int] = mapped_column(Integer)
    hooks: Mapped[list[str]] = mapped_column(ARRAY(String(12)))
    channel_id: Mapped[uuid.UUID | None] = mapped_column()


class ClaudeCodeBinding(Base):
    __tablename__ = "claude_code_bindings"

    token_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personal_access_tokens.id", ondelete="CASCADE"), unique=True
    )
    # An unconfirmed credential has no installation identity and cannot authenticate.
    installation_id: Mapped[uuid.UUID | None] = mapped_column()
    scope: Mapped[str] = mapped_column(String(12))
    hooks: Mapped[list[str]] = mapped_column(ARRAY(String(12)))
    channel_id: Mapped[uuid.UUID | None] = mapped_column()


class ClaudeCodeDatabase(Base):
    __tablename__ = "claude_code_databases"
    __table_args__ = (UniqueConstraint("project_id", "level_rank", "kind"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    level_rank: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(12))
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    properties: Mapped[dict[str, str]] = mapped_column(JSONB)


class ClaudeCodeReceipt(Base):
    __tablename__ = "claude_code_receipts"
    __table_args__ = (UniqueConstraint("project_id", "user_id", "level_rank", "key"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    level_rank: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(64))
    page_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pages.id", ondelete="SET NULL"))


class ClaudeCodeTaskReport(Base):
    """The tracker and exact batch of rows referred to by a task alert."""

    __tablename__ = "claude_code_task_reports"

    tracker_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("databases.id", ondelete="CASCADE"), index=True
    )
    row_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()))
