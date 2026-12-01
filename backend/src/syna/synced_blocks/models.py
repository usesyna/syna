import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base

# The longest title and line, and the most lines, of a synced block.
MAX_TITLE = 200
MAX_LINE = 1000
MAX_LINES = 100


class SyncedBlock(Base):
    """A block shown on several pages; who reads it is decided by its original page."""

    __tablename__ = "synced_blocks"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    # The page it was made on: its readers read it, its editors edit it. Deleting the
    # page for good deletes the synced block; every page showing it then shows a placeholder.
    source_page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(MAX_TITLE), server_default="")
    lines: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'"))
    # Incremented by every change; a change names the version it was made from.
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=101
    )


class SyncedBlockRevision(Base):
    """The content a synced block had after one change. ``created_at`` is when it changed."""

    __tablename__ = "synced_block_revisions"
    __table_args__ = (Index(None, "block_id", "version", unique=True),)

    block_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("synced_blocks.id", ondelete="CASCADE"))
    # The version of the block this content is; version 1 is the block as it was made.
    version: Mapped[int] = mapped_column(Integer)
    # The level of the original page when the content was written: it is read at this
    # level, and written back only to an original at least as confidential.
    level_rank: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(MAX_TITLE))
    lines: Mapped[list[str]] = mapped_column(JSONB)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
