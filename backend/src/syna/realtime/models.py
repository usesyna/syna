"""The short-lived event log of the realtime stream and the live connections."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class RealtimeEvent(Base):
    """One published event, kept for a while so a client can resume after a disconnection.

    ``seq`` grows in commit order (see ``syna.realtime.hub.publish``): it is the
    cursor of the stream.
    """

    __tablename__ = "realtime_events"
    __table_args__ = (
        Index(None, "created_at"),
        Index(None, "subject", postgresql_where=text("subject IS NOT NULL")),
    )

    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    type: Mapped[str] = mapped_column(String(64))
    # Who may receive it, resolved again at every delivery (``Recipients.to_json``).
    recipients: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # What the payload carries content of, so it can be forgotten with it (``forget``).
    subject: Mapped[str | None] = mapped_column(String(100))


class RealtimeConnection(Base):
    """A WebSocket held by one API process. Presence is derived from these rows."""

    __tablename__ = "realtime_connections"

    # The process (hub) holding the socket: it refreshes ``last_seen_at`` of its rows.
    hub_id: Mapped[uuid.UUID] = mapped_column(index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # False while the person is idle: connected but away.
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
