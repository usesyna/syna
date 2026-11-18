"""Accounts, browser sessions, two-step verification, identity providers and access tokens."""

import enum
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
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class UserKind(enum.StrEnum):
    PERSON = "person"
    # A bot of a workspace (``syna.messaging.bots``): it signs in only with its tokens and
    # reaches nothing but the messaging API of the conversations it was added to.
    BOT = "bot"


class User(UpdatedAtMixin, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    email: Mapped[str] = mapped_column(String(320), unique=True)
    kind: Mapped[UserKind] = mapped_column(
        string_enum(UserKind, "kind"), server_default=UserKind.PERSON.value
    )
    name: Mapped[str] = mapped_column(String(120))
    # NULL for an account created through single sign-on until its owner sets a password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_instance_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # A deactivated account cannot sign in and is left out of every access scope.
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Language of the interface ("en", "it"); NULL follows the browser.
    language: Mapped[str | None] = mapped_column(String(8))
    # Set as away by hand: shown as away while connected, until set active again.
    away: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The person's own meeting link (a Zoom personal room), posted when they start a call
    # (``syna.messaging.calls``). Https, without credentials.
    meeting_link: Mapped[str | None] = mapped_column(String(1000))
    # The storage key of the person's profile photo (``syna.avatars``), or NULL for initials.
    avatar_key: Mapped[str | None] = mapped_column(String(200))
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

    @property
    def avatar_url(self) -> str | None:
        return avatar_url(self.id, self.avatar_key)


def avatar_url(user_id: uuid.UUID, avatar_key: str | None) -> str | None:
    """Where the person's photo is served, with its version: a new photo, a new address."""
    if avatar_key is None:
        return None
    version = avatar_key.rpartition("/")[2].partition("-")[0]
    return f"/api/v1/users/{user_id}/avatar?v={version}"


class SessionMethod(enum.StrEnum):
    PASSWORD = "password"
    # Single sign-on: the identity provider is responsible for the second factor.
    OIDC = "oidc"


class UserSession(Base):
    __tablename__ = "sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    method: Mapped[SessionMethod] = mapped_column(
        string_enum(SessionMethod, "method"), server_default=SessionMethod.PASSWORD.value
    )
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


class IdentityProvider(UpdatedAtMixin, Base):
    """An OpenID Connect provider people sign in with, managed by the instance admin."""

    __tablename__ = "identity_providers"

    name: Mapped[str] = mapped_column(String(120))
    issuer: Mapped[str] = mapped_column(String(500))
    client_id: Mapped[str] = mapped_column(String(255))
    # Encrypted with syna.crypto; never returned by the API.
    client_secret: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(64)))
    # Email domains whose people get an account on their first sign-in, and whose
    # existing accounts this provider may sign in to.
    allowed_domains: Mapped[list[str]] = mapped_column(
        ARRAY(String(253)), server_default=text("'{}'")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class IdentityLink(Base):
    """A person at an identity provider (issuer and subject) and their account."""

    __tablename__ = "identity_links"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    issuer: Mapped[str] = mapped_column(String(500))
    subject: Mapped[str] = mapped_column(String(255))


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
    # Tool calls made through the MCP server with this token.
    mcp_calls: Mapped[int] = mapped_column(Integer, server_default=text("0"))
