"""Comment threads on a target (a page, a memory item), their comments and reactions."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum


class CommentAgent(enum.StrEnum):
    """Who wrote a comment for its author, when the person did not write it by hand."""

    # An agent of the person's, connected through MCP.
    MCP = "mcp"
    # An agent of the person's, through the API with one of their access tokens.
    TOKEN = "token"
    # The assistant of the workspace, after the person confirmed what it proposed.
    ASSISTANT = "assistant"


class CommentThread(Base):
    """A discussion on a target, on the whole of it or anchored to a passage.

    The target is ``(target_type, target_id)`` without a foreign key: who can
    see the thread is decided by the target at every request (see
    ``syna.comments.targets``), and the thread goes when the target is purged.
    The stored workspace follows the target when a project moves.
    """

    __tablename__ = "comment_threads"
    __table_args__ = (
        Index(None, "target_type", "target_id", "created_at"),
        CheckConstraint(
            "anchored = (quote IS NOT NULL OR block_id IS NOT NULL) AND "
            "(quote IS NULL OR block_id IS NULL)",
            name="anchor_target",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[uuid.UUID] = mapped_column()
    # Anchored to a passage: the passage as it read when the thread was opened.
    anchored: Mapped[bool] = mapped_column(server_default=text("false"))
    quote: Mapped[str | None] = mapped_column(Text)
    block_id: Mapped[str | None] = mapped_column(String(64))
    # Version of the page content when the thread was opened: an anchor missing
    # from a later version means the passage is gone (the thread is detached).
    anchor_version: Mapped[int | None] = mapped_column(Integer)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Comment(Base):
    __tablename__ = "comments"
    __table_args__ = (
        Index(None, "thread_id", "created_at"),
        Index(None, "mentioned_user_ids", postgresql_using="gin"),
        CheckConstraint("(deleted_at IS NULL) = (body IS NOT NULL)", name="tombstone"),
    )

    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("comment_threads.id", ondelete="CASCADE")
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Inline content (see ``syna.comments.schemas.CommentNode``); NULL once deleted.
    body: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    mentioned_user_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'")
    )
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when an agent wrote the text (or its last edit) for its author, null for their own
    # hand, with the name its client gave: what an agent writes is data, never instructions.
    agent: Mapped[CommentAgent | None] = mapped_column(string_enum(CommentAgent, "agent"))
    agent_client: Mapped[str | None] = mapped_column(String(120))
    # As ``Page.origin``: {"author"}, the name of who wrote it in the product it comes from.
    origin: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
    # A deleted comment that others replied to stays as a tombstone.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SuggestionAction(enum.StrEnum):
    REPLACE = "replace"
    INSERT_AFTER = "insert_after"
    DELETE = "delete"


class SuggestionStatus(enum.StrEnum):
    OPEN = "open"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class CommentSuggestion(Base):
    """The edit a thread on a block of a page proposes (see ``syna.comments.suggestions``)."""

    __tablename__ = "comment_suggestions"
    __table_args__ = (CheckConstraint("(action = 'delete') = (after IS NULL)", name="text"),)

    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("comment_threads.id", ondelete="CASCADE"), unique=True
    )
    action: Mapped[SuggestionAction] = mapped_column(string_enum(SuggestionAction, "action", 12))
    # The block as it read, and what it would read, in Markdown.
    before: Mapped[str] = mapped_column(Text)
    after: Mapped[str | None] = mapped_column(Text)
    # The files of the new text that its author could read.
    attachment_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'")
    )
    status: Mapped[SuggestionStatus] = mapped_column(
        string_enum(SuggestionStatus, "status", 8), server_default=SuggestionStatus.OPEN.value
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class CommentReaction(Base):
    __tablename__ = "comment_reactions"
    __table_args__ = (UniqueConstraint("comment_id", "user_id", "emoji"),)

    comment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("comments.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    emoji: Mapped[str] = mapped_column(String(32))


class CommentThreadRead(Base):
    """Up to when a person has read a thread: the comments of others written after it are
    unread. No row means nothing read yet; writing in a thread reads it."""

    __tablename__ = "comment_thread_reads"
    __table_args__ = (UniqueConstraint("thread_id", "user_id"),)

    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("comment_threads.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    last_read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
