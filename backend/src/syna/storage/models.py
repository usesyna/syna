"""Attachments: files stored in the blob store, owned by a project like any content.

An attachment without a project belongs to an object of another domain (a
message of a conversation). No query through the access scope returns it: the
owning domain authorizes every read.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, ChangeStamp, string_enum


class AttachmentPurpose(enum.StrEnum):
    """What an attachment is for, chosen by whoever stores it."""

    # The original of a file in memory (``syna.files``).
    MEMORY_FILE = "memory_file"
    # A file added to a page from the editor.
    PAGE = "page"
    # A file of an imported archive, shown in the page it was imported into.
    IMPORT_ASSET = "import_asset"
    COVER = "cover"
    WHITEBOARD = "whiteboard"
    IMPORT_ARCHIVE = "import_archive"
    # A file of an object of another domain, without a project.
    OWNED = "owned"


# The attachments the files of a project are made of: files in memory and files in pages.
LISTED_PURPOSES = (
    AttachmentPurpose.MEMORY_FILE,
    AttachmentPurpose.PAGE,
    AttachmentPurpose.IMPORT_ASSET,
)
# The ones that are not a memory item. Only a file added to a page is trashed and restored
# on its own: an imported one goes to the trash and comes back with its page.
PAGE_FILE_PURPOSES = (AttachmentPurpose.PAGE, AttachmentPurpose.IMPORT_ASSET)
_LISTED = ", ".join(f"'{purpose}'" for purpose in LISTED_PURPOSES)


class Attachment(ChangeStamp, Base):
    __tablename__ = "attachments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_attachments_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_attachments_level",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_attachments_audience",
        ),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
        CheckConstraint(
            "(project_id IS NULL) = (level_rank IS NULL)", name="project_and_level_together"
        ),
        Index(None, "project_id", "created_at"),
        Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),
        Index(None, "project_id", "purpose", "created_at"),
        # The attachments still without a purpose (see ``purpose``).
        Index(None, "id", postgresql_where=text("purpose IS NULL")),
        # Twins: the same content in the files of a project.
        Index(
            None,
            "project_id",
            "sha256",
            postgresql_where=text(f"trashed_at IS NULL AND purpose IN ({_LISTED})"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    # Both NULL for an attachment owned by another domain.
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    level_rank: Mapped[int | None] = mapped_column(Integer)
    # A file of a restricted database row: only who reads the row reads it.
    audience_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    # Sanitized name shown and offered on download; never used as a path.
    file_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    # Every write of this code names one. Empty only for an attachment stored by a writer
    # older than the column while an upgrade rolls out, until ``storage.classify_attachments``
    # gives it its own: none of the files of a project until then.
    purpose: Mapped[AttachmentPurpose] = mapped_column(
        string_enum(AttachmentPurpose, "purpose"), nullable=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The access token it was uploaded with and the agent's client, as for memory items.
    created_by_token_id: Mapped[uuid.UUID | None] = mapped_column()
    client_name: Mapped[str | None] = mapped_column(String(120))
    # The files of a project uploaded together by one uploader (``syna.files``), never shown
    # as is; ``upload_batch_chosen`` when the uploader named the batch, else it groups uploads
    # less than 90 seconds apart.
    upload_batch_id: Mapped[uuid.UUID | None] = mapped_column()
    upload_batch_chosen: Mapped[bool] = mapped_column(server_default=text("false"))
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
