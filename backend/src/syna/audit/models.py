"""The audit log table."""

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class AuditEvent(Base):
    """One recorded event. ``created_at`` is when it happened.

    Rows are immutable history: the table has no foreign keys, so an event
    outlives the user, token or workspace it refers to, and triggers reject
    updates, deletes and truncation.
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("outcome IN ('success', 'failure')", name="outcome"),
        Index(None, "workspace_id", "created_at"),
        Index(None, "created_at"),
    )

    # NULL for instance-level events.
    workspace_id: Mapped[uuid.UUID | None] = mapped_column()
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column()
    actor_token_id: Mapped[uuid.UUID | None] = mapped_column()
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16))
    # ``metadata`` is reserved on declarative classes, hence the attribute name.
    details: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB)
    ip: Mapped[str | None] = mapped_column(String(45))
