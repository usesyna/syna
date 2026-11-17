"""Accounts, browser sessions and personal access tokens."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class User(UpdatedAtMixin, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_instance_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # A deactivated account cannot sign in and is left out of every access scope.
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Language of the interface ("en", "it"); NULL follows the browser.
    language: Mapped[str | None] = mapped_column(String(8))


class UserSession(Base):
    __tablename__ = "sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PersonalAccessToken(Base):
    __tablename__ = "personal_access_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # NULL means every workspace of the owner. Deleting the workspace deletes the
    # token: it must never widen to all workspaces.
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    read_only: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Optional limits on top of the scope of the owner. NULL means no limit. Ids of
    # projects that no longer exist simply match nothing, so the limit never widens.
    project_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    max_level_rank: Mapped[int | None] = mapped_column(Integer)
    # Without it the token never reaches private channels and direct conversations.
    conversations: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Content restricted to an audience (private channels, direct conversations) is
    # out of reach of a token unless it was created with this option.
    include_conversations: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
