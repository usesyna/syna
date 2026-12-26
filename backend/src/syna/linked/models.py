"""The servers people linked, the links under way and the ones to give back."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class LinkedServer(UpdatedAtMixin, Base):
    """Another Syna server a person works on from here. Only they see it."""

    __tablename__ = "linked_servers"
    __table_args__ = (UniqueConstraint("user_id", "origin"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Scheme, host and port: the only address its tokens are ever sent to.
    origin: Mapped[str] = mapped_column(String(300))
    # Chosen by the person.
    name: Mapped[str] = mapped_column(String(80))
    icon: Mapped[str | None] = mapped_column(String(64))
    # This server as the other one knows it.
    client_id: Mapped[str] = mapped_column(String(64))
    # Encrypted with ``syna.crypto``; NULL once the link ended.
    access_token: Mapped[str | None] = mapped_column(Text)
    refresh_token: Mapped[str | None] = mapped_column(Text)
    access_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # While one process renews the tokens the others wait: a refresh token is good once. Past
    # this moment that process is gone.
    renewing_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What the person approved there, and what that server said of itself.
    read_only: Mapped[bool] = mapped_column(Boolean)
    account_name: Mapped[str] = mapped_column(String(200))
    account_email: Mapped[str] = mapped_column(String(320))
    protocol: Mapped[int] = mapped_column(Integer)
    abilities: Mapped[list[str]] = mapped_column(ARRAY(Text))
    # Set when the other server no longer accepts the tokens: the person links it again.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LinkedServerAttempt(Base):
    """A person sent to the other server and not back yet. Used once, by the browser session
    that started it: signing out deletes it."""

    __tablename__ = "linked_server_attempts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    origin: Mapped[str] = mapped_column(String(300))
    client_id: Mapped[str] = mapped_column(String(64))
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The PKCE verifier, encrypted with ``syna.crypto``.
    verifier: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class LinkedServerRevocation(Base):
    """A link that ended here and that the other server has yet to be told about. It keeps the
    refresh token, encrypted, for that alone; the row goes as soon as the server answers, or
    when the grant has expired there by itself."""

    __tablename__ = "linked_server_revocations"

    origin: Mapped[str] = mapped_column(String(300))
    client_id: Mapped[str] = mapped_column(String(64))
    refresh_token: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
