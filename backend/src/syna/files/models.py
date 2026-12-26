import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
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
from syna.files.extract import ExtractionState


class MemoryFile(Base):
    """The file behind a memory item and the state of its text extraction."""

    __tablename__ = "memory_files"
    __table_args__ = (
        Index(
            "ix_memory_files_queued",
            "extraction_requested_at",
            postgresql_where=text("extraction_state IN ('queued', 'scanning')"),
        ),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), unique=True
    )
    # Cleared when the attachment is purged on its own; the item then has no file.
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL"), index=True
    )
    # Recognized from the content: see syna.files.extract.FileType.
    file_type: Mapped[str] = mapped_column(String(16))
    extraction_state: Mapped[ExtractionState] = mapped_column(
        string_enum(ExtractionState, "extraction_state")
    )
    # Why there is no text, in plain language.
    extraction_detail: Mapped[str | None] = mapped_column(Text)
    extraction_requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    page_count: Mapped[int | None] = mapped_column(Integer)
    # Pages whose text was read from a scan or a photo; None: scans were not looked for yet.
    scanned_pages: Mapped[int | None] = mapped_column(Integer)
    # While some scanned pages are missing: the text of the others, by page from 0, so that
    # another try only adds to it. Never shown by itself.
    scan_texts: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    # The nights a file stored before scans were read could not be looked at.
    scan_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # When its scans were last taken to be read: workspaces and people take turns.
    scan_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The text was cut at the character limit.
    truncated: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
