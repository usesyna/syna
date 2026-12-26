import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    and_,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum


class SlackImportState(enum.StrEnum):
    # A job reads the archive.
    ANALYZING = "analyzing"
    # Read: it waits for the admin to choose and confirm.
    ANALYZED = "analyzed"
    # Confirmed: a job writes the messages, or is about to.
    RUNNING = "running"
    DONE = "done"
    # Stopped by an error: confirming again resumes it.
    FAILED = "failed"
    # A job takes out everything it brought in.
    REMOVING = "removing"
    REMOVED = "removed"
    # The removal stopped by an error: only removing again goes on.
    REMOVE_FAILED = "remove_failed"
    # Dropped before it wrote anything, with its archive.
    CANCELLED = "cancelled"


class SlackImport(Base):
    """One export of Slack brought into a workspace."""

    __tablename__ = "slack_imports"
    __table_args__ = (
        Index(None, "workspace_id", "created_at"),
        Index(None, "state", "state_changed_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    file_name: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # The uploaded archive, removed once the import is done or cancelled.
    archive_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL")
    )
    state: Mapped[SlackImportState] = mapped_column(string_enum(SlackImportState, "state"))
    state_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # What the archive holds: {"people": [...], "channels": [...], "left_out": {...}}. Names
    # of private channels are in it, so only who uploaded the archive reads it.
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # {"people": {slack id: user id}, "channels": {slack id: {"project_id", "level_rank"}}}.
    choices: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Where each chosen channel goes, fixed when the import is confirmed:
    # {slack id: {"conversation_id", "created", "done"}}.
    targets: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # While it works: {"done", "total"} messages.
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # What it brought in: {"messages", "files", "files_missing"}.
    report: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # How many times a job started and brought nothing forward: one that keeps dying is given up.
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Why it failed, as a code the client translates.
    error: Mapped[str | None] = mapped_column(String(64))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def whole(import_id):
    """The condition of what is not of an import still at work, or that can go on, by its
    column of the import: what comes last, pins and replies, may need it."""
    unfinished = select(SlackImport.id).where(
        or_(
            SlackImport.state.in_((SlackImportState.RUNNING, SlackImportState.REMOVING)),
            and_(SlackImport.state == SlackImportState.FAILED, SlackImport.archive_id.is_not(None)),
        )
    )
    return or_(import_id.is_(None), import_id.not_in(unfinished))
