"""What people reported."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class ReportedKind(enum.StrEnum):
    MESSAGE = "message"
    COMMENT = "comment"
    PAGE = "page"
    PERSON = "person"


class ContentReportReason(enum.StrEnum):
    SPAM = "spam"
    HARASSMENT = "harassment"
    DANGEROUS = "dangerous"
    OTHER = "other"


class ContentReport(UpdatedAtMixin, Base):
    __tablename__ = "content_reports"
    __table_args__ = (
        Index(None, "workspace_id", "created_at"),
        # Reporting again adds to the open report.
        Index(
            "uq_content_reports_open",
            "reporter_id",
            "kind",
            "target_id",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    reporter_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    kind: Mapped[ReportedKind] = mapped_column(string_enum(ReportedKind, "kind"))
    target_id: Mapped[uuid.UUID] = mapped_column()
    # Who wrote it. None for what nobody did: an answer of the assistant, an integration.
    reported_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reason: Mapped[ContentReportReason] = mapped_column(string_enum(ContentReportReason, "reason"))
    # Both kept only while the report is open.
    note: Mapped[str | None] = mapped_column(Text)
    # {"text", "written_at", "files"}: of a message of a direct or group conversation, which who
    # receives the report does not read. None once closed, or where they read it themselves.
    copy: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Whether it came with a copy, still told once the copy is gone.
    is_copied: Mapped[bool] = mapped_column(server_default=text("false"))
    closed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
