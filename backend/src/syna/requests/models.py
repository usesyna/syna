"""The requests of people who could not open something."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, ForeignKeyConstraint, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class ThingKind(enum.StrEnum):
    PROJECT = "project"
    PAGE = "page"
    WHITEBOARD = "whiteboard"
    MEMORY_ITEM = "memory_item"
    CONVERSATION = "conversation"


class RequestStatus(enum.StrEnum):
    OPEN = "open"
    APPROVED = "approved"
    DECLINED = "declined"
    # It ended by itself: they reach the thing already, or it is gone.
    CLOSED = "closed"


class AccessRequest(UpdatedAtMixin, Base):
    __tablename__ = "access_requests"
    __table_args__ = (
        # Whoever leaves the workspace asks for nothing any more.
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_access_requests_workspace_member",
            ondelete="CASCADE",
        ),
        Index(None, "workspace_id", "user_id"),
        Index(None, "kind", "target_id"),
        # Asking again joins the open request.
        Index(
            "uq_access_requests_open",
            "user_id",
            "kind",
            "target_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
    kind: Mapped[ThingKind] = mapped_column(string_enum(ThingKind, "kind"))
    target_id: Mapped[uuid.UUID] = mapped_column()
    # Kept only while the request is open.
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[RequestStatus] = mapped_column(
        string_enum(RequestStatus, "status"), server_default=text("'open'")
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
