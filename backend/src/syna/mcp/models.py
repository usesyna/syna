"""What agents report about the MCP server itself."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum


class FeedbackKind(enum.StrEnum):
    MISSING_TOOL = "missing_tool"
    BUG = "bug"
    UNCLEAR_INSTRUCTIONS = "unclear_instructions"
    OTHER = "other"


class McpFeedback(Base):
    """A report an agent made with ``give_feedback``, for the instance admin.

    Written by an agent, so every text is untrusted. It lives in this table only: never in
    memory, search, chat, automations or a prompt. The token is known by its id, never its
    value, and a token or an account that goes away leaves the report in place.
    """

    __tablename__ = "mcp_feedback"
    __table_args__ = (Index("ix_mcp_feedback_token_id_created_at", "token_id", "created_at"),)

    kind: Mapped[FeedbackKind] = mapped_column(string_enum(FeedbackKind, "feedback_kind", 24))
    # The tool the report is about, as the agent named it.
    tool: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    # What the agent was trying to do.
    attempt: Mapped[str | None] = mapped_column(Text)
    token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("personal_access_tokens.id", ondelete="SET NULL")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    client_name: Mapped[str | None] = mapped_column(String(120))
    done: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), index=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class McpIdempotencyKey(Base):
    """A write a token made with an ``idempotency_key`` (``syna.mcp.idempotency``): the same
    key from the same token, within a day, answers with the ids of this result instead of
    writing again. Ids only: what they name is read again with the tools that read it."""

    __tablename__ = "mcp_idempotency_keys"
    __table_args__ = (UniqueConstraint("token_id", "key"),)

    token_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personal_access_tokens.id", ondelete="CASCADE")
    )
    key: Mapped[str] = mapped_column(String(255))
    tool: Mapped[str] = mapped_column(String(120))
    # The ids of the first result, as the tool's replay names them.
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)


class RedeemedUploadLink(Base):
    """The nonce of a one-time upload link, retained until the link expires."""

    __tablename__ = "redeemed_upload_links"

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
