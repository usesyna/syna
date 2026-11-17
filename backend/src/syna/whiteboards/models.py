"""Whiteboards: an Excalidraw scene per whiteboard, synchronized as a Yjs document."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum


class MirrorState(enum.StrEnum):
    # The text of the whiteboard changed since it was last copied into the memory.
    PENDING = "pending"
    DONE = "done"


class Whiteboard(Base):
    """A whiteboard of a project.

    Whiteboards sit at the level of the project, not in the page tree: the tree
    (and the rule that a page is at least as confidential as its parent) belongs
    to the pages domain.
    """

    __tablename__ = "whiteboards"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_whiteboards_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_whiteboards_level",
        ),
        Index(None, "project_id", "created_at"),
        Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),
        Index(None, "mirror_requested_at", postgresql_where=text("mirror_state = 'pending'")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    title: Mapped[str] = mapped_column(String(255), server_default="")
    level_rank: Mapped[int] = mapped_column(Integer)

    # The Yjs document as one merged update. NULL until the first edit.
    # The content columns are loaded only when a query asks for them.
    state: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    # Derived from ``state`` on the server every time it is stored.
    content_text: Mapped[str] = mapped_column(Text, server_default="", deferred=True)
    content_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, deferred=True)
    # Incremented every time the content is stored; the scene replacement checks it.
    version: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    # A small PNG or SVG drawn by the client of an editor.
    preview: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    preview_type: Mapped[str | None] = mapped_column(String(32))

    mirror_state: Mapped[MirrorState] = mapped_column(
        string_enum(MirrorState, "mirror_state"), server_default=MirrorState.DONE.value
    )
    mirror_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Last change of the title or the content.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=101
    )
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WhiteboardImage(Base):
    """An attachment uploaded for a whiteboard.

    The link keeps the attachment at the project and level of the whiteboard
    when those change.
    """

    __tablename__ = "whiteboard_images"
    __table_args__ = (Index(None, "whiteboard_id"),)

    whiteboard_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("whiteboards.id", ondelete="CASCADE")
    )
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), unique=True
    )
