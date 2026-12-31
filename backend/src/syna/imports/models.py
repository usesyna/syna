import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum
from syna.imports.plan import ImportFormat


class ImportState(enum.StrEnum):
    # The archive is analyzed and waits for the person to confirm.
    ANALYZED = "analyzed"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    # Everything it created went to the trash.
    UNDONE = "undone"
    # Not confirmed: the archive was removed.
    CANCELLED = "cancelled"


class Import(Base):
    """One Notion or Obsidian archive imported into the pages of a project."""

    __tablename__ = "imports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_imports_project",
            ondelete="CASCADE",
        ),
        Index(None, "project_id", "created_at"),
        Index(None, "workspace_id", "sha256"),
        Index(None, "state", "state_changed_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    format: Mapped[ImportFormat] = mapped_column(string_enum(ImportFormat, "format"))
    file_name: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # Of the archive: the same export uploaded again is recognized.
    sha256: Mapped[str] = mapped_column(String(64))
    # The uploaded archive, removed once the import is done or cancelled.
    archive_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL")
    )
    # Where the pages go and at which level.
    parent_page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="SET NULL")
    )
    level_rank: Mapped[int] = mapped_column(Integer)
    state: Mapped[ImportState] = mapped_column(string_enum(ImportState, "state"))
    state_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # The dry run: counts, skipped and degraded elements.
    analysis: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # While running: {"step", "done", "total"}.
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # What was created, skipped and degraded.
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    root_page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImportAsset(Base):
    """An attachment an import stored for a page: it follows the level and trash of the page."""

    __tablename__ = "import_assets"
    __table_args__ = (
        CheckConstraint("(import_id IS NULL) <> (atlassian_import_id IS NULL)", name="one_import"),
        Index(
            None,
            "atlassian_import_id",
            postgresql_where=text("atlassian_import_id IS NOT NULL"),
        ),
    )

    # The import that stored it: of these pages, or of Confluence and Jira.
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("imports.id", ondelete="CASCADE"), index=True
    )
    atlassian_import_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("atlassian_imports.id", ondelete="CASCADE"), deferred=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # NULL once the page is purged: the attachment goes then.
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="SET NULL"), index=True
    )
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), unique=True
    )
    # The level the file has on its own, above its page's (a move carried it at it): following
    # the page, also when the page is lowered, never takes it below. NULL while it only
    # follows the page.
    level_floor: Mapped[int | None] = mapped_column(Integer)
    # As ``Page.origin``: {"author", "version"}, who added the file there and as which version.
    origin: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
