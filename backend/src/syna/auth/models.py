"""Accounts, browser sessions, two-step verification and personal access tokens."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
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
    # NULL for an account created through single sign-on until its owner sets a password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_instance_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # A deactivated account cannot sign in and is left out of every access scope.
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Language of the interface ("en", "it"); NULL follows the browser.
    language: Mapped[str | None] = mapped_column(String(8))
    # Two-step verification (``syna.auth.two_step``). The secret is encrypted with
    # ``syna.crypto``; it is set and inactive while the person is setting it up.
    totp_secret: Mapped[str | None] = mapped_column(Text)
    two_step_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The time step of the last accepted code: an older or equal one is refused.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)

    @property
    def two_step_enabled(self) -> bool:
        return self.two_step_enabled_at is not None

    @property
    def has_password(self) -> bool:
        return self.password_hash is not None


class UserSession(Base):
    __tablename__ = "sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # When a second step was last confirmed in this session (sign-in or later).
    two_step_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TwoStepChallenge(Base):
    """The proof that the password was right, waiting for the second step. It is not a session."""

    __tablename__ = "two_step_challenges"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RecoveryCode(Base):
    __tablename__ = "recovery_codes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
    # Content restricted to an audience (private channels, direct conversations) is
    # out of reach of a token unless it was created with this option.
    include_conversations: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
