"""Workspace exports: one row per request, the zip itself lives in the blob store."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class ExportStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"
    # Ready once, then removed when its time was over.
    EXPIRED = "expired"


class Export(UpdatedAtMixin, Base):
    __tablename__ = "exports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_exports_project",
            ondelete="CASCADE",
        ),
        Index(None, "workspace_id", "requested_by_id", "created_at"),
        Index(
            "ix_exports_ready_expires_at", "expires_at", postgresql_where=text("status = 'ready'")
        ),
        Index(
            "ix_exports_unfinished",
            "updated_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # Set for the export of one project.
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    # Only this person may download it.
    requested_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The request came with a credential that satisfied the workspace's two-step requirement
    # (a session opened through single sign-on, for one): its build may count on it.
    two_step_verified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[ExportStatus] = mapped_column(
        string_enum(ExportStatus, "status"), server_default=ExportStatus.QUEUED.value
    )
    # pages, memory, attachments, packing.
    stage: Mapped[str | None] = mapped_column(String(32))
    progress: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    storage_key: Mapped[str | None] = mapped_column(String(255))
    error_code: Mapped[str | None] = mapped_column(String(32))
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Recorded when the file is built: the highest level in it (``level_rank``), the
    # projects it lists (``project_ids``) and the private audiences whose content it holds
    # (``audience_ids``). The requester must still reach all of it to see or download it.
    contents: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
