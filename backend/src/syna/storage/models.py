"""Attachments: files stored in the blob store, owned by a project like any content.

An attachment without a project belongs to an object of another domain (a
message of a conversation). No query through the access scope returns it: the
owning domain authorizes every read.
"""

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

from syna.db import Base, ChangeStamp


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
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
        CheckConstraint(
            "(project_id IS NULL) = (level_rank IS NULL)", name="project_and_level_together"
        ),
        Index(None, "project_id", "created_at"),
        Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    # Both NULL for an attachment owned by another domain.
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    level_rank: Mapped[int | None] = mapped_column(Integer)
    # Sanitized name shown and offered on download; never used as a path.
    file_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
