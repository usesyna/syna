"""Whiteboards: an Excalidraw scene per whiteboard, synchronized as a Yjs document."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column, query_expression

from syna.db import Base, ChangeSequence, ChangeStamp, string_enum
from syna.pages.models import ReferenceTarget


class MirrorState(enum.StrEnum):
    # The text of the whiteboard changed since it was last copied into the memory.
    PENDING = "pending"
    DONE = "done"


class Whiteboard(ChangeSequence, Base):
    """A whiteboard of a project, at its top level or under a page of the project.

    A whiteboard under a page is a leaf of the page tree: nothing goes under it.
    Like a sub-page it lives in the project of its page (also guaranteed by the
    foreign key, which carries it along when the page moves to another project)
    and is at least as confidential as its page; the tree belongs to the pages
    domain, which keeps both rules (``syna.pages.service``). When the page is
    purged the foreign key detaches the whiteboard, which the page purge then
    deletes with its images and mirror.
    """

    # Separate from recent changes. History selects this explicitly for older data migrations.
    tree_change_seq: Mapped[int | None] = mapped_column(BigInteger, deferred=True)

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
        ForeignKeyConstraint(
            ["project_id", "parent_page_id"],
            ["pages.project_id", "pages.id"],
            name="fk_whiteboards_parent_page",
            ondelete="SET NULL (parent_page_id)",
            onupdate="CASCADE",
        ),
        Index(None, "project_id", "created_at"),
        Index(None, "project_id", "change_seq"),
        Index(
            None, "parent_page_id", "position", postgresql_where=text("parent_page_id IS NOT NULL")
        ),
        Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),
        Index(None, "mirror_requested_at", postgresql_where=text("mirror_state = 'pending'")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    # The page the whiteboard is nested under; None at the top level of the project.
    parent_page_id: Mapped[uuid.UUID | None] = mapped_column()
    readable_parent_id: Mapped[uuid.UUID | None] = query_expression()
    # Order among the children of the page, pages and whiteboards together; ties by id.
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    title: Mapped[str] = mapped_column(String(255), server_default="")
    # Earlier data migrations still load this model before the icon column exists.
    icon: Mapped[str | None] = mapped_column(String(64), deferred=True)
    level_rank: Mapped[int] = mapped_column(Integer)

    # The Yjs document as one merged update. NULL until the first edit.
    # The content columns are loaded only when a query asks for them.
    state: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    # Derived from ``state`` on the server every time it is stored.
    content_text: Mapped[str] = mapped_column(Text, server_default="", deferred=True)
    content_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, deferred=True)
    # Incremented every time the content is stored; the scene replacement checks it.
    version: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    # A small PNG or SVG drawn by an editor's client or the worker.
    preview: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    preview_type: Mapped[str | None] = mapped_column(String(32))
    has_preview_content = column_property(
        func.coalesce(func.jsonb_array_length(content_json["elements"]) > 0, False),
        expire_on_flush=False,
    )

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
    updated_level_rank: Mapped[int | None] = mapped_column(Integer, deferred=True)
    updated_by_agent: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )
    # Last change of the title, icon or content.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=101
    )
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WhiteboardImage(ChangeStamp, Base):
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


# What a card can show: a page refers to attachments too, a whiteboard never does.
WHITEBOARD_TARGETS = (ReferenceTarget.MEMORY_ITEM, ReferenceTarget.PAGE, ReferenceTarget.WHITEBOARD)


class WhiteboardReference(Base):
    """A page, a database or a whiteboard a whiteboard shows as a card, derived from its scene.

    The twin of ``page_references`` for a whiteboard as the source: that table
    belongs to pages (its source is a foreign key to the page, and every query
    on it reads ``page_id`` as a page). One row per distinct target, without a
    foreign key to it: a card whose target is deleted still shows that it is
    gone. The rows of a whiteboard go with the whiteboard.
    """

    __tablename__ = "whiteboard_references"
    __table_args__ = (
        UniqueConstraint("whiteboard_id", "target_type", "target_id"),
        # Backlinks: the whiteboards that show this target.
        Index(None, "target_type", "target_id"),
        CheckConstraint(
            "target_type IN ({})".format(", ".join(f"'{target}'" for target in WHITEBOARD_TARGETS)),
            name="target_type",
        ),
    )

    whiteboard_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("whiteboards.id", ondelete="CASCADE")
    )
    target_type: Mapped[ReferenceTarget] = mapped_column(
        Enum(
            ReferenceTarget,
            name="target_type",
            native_enum=False,
            length=16,
            create_constraint=False,
            values_callable=lambda cls: [member.value for member in cls],
        )
    )
    target_id: Mapped[uuid.UUID] = mapped_column()
