"""The Google account a person connected."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class GoogleAccount(UpdatedAtMixin, Base):
    """One per person: connecting another Google account replaces it.

    ``refresh_token`` is encrypted with ``syna.crypto`` and never leaves the server.
    """

    __tablename__ = "google_accounts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    # The Google account: its stable id and the address it showed when connected.
    subject: Mapped[str] = mapped_column(String(255))
    # The OAuth client that issued the grant, the only one it can be used with, and its
    # Google Cloud project (``syna.google.oauth.project_of``).
    client_id: Mapped[str] = mapped_column(String(255))
    project: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(320))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    refresh_token: Mapped[str] = mapped_column(Text)


class GoogleConnectAttempt(Base):
    """A connection started in a browser session and not yet back from Google.

    Each one is used once: the callback deletes it before exchanging the code, so two tabs
    connecting at once each keep their own, and a code arriving twice is refused the second
    time. Signing out, or deactivating the account, ends its attempts with its sessions.
    """

    __tablename__ = "google_connect_attempts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    # The SHA-256 of ``state``, which only the browser and Google see.
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The PKCE verifier, encrypted with ``syna.crypto``.
    verifier: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    next_path: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GoogleRevocation(Base):
    """A grant Syna gave up, by the Google account (``subject``) and the Google Cloud project
    (``project``) it belongs to.

    Google ends every token of a person for the project when one is revoked, so a grant is
    revoked only while no person in Syna keeps one of the same Google account and project.
    Until Google confirms, the row keeps the refresh token, encrypted, and a periodic task
    tries again, less often after each failure and without ever giving up a token it can
    still read; once confirmed, ``revoked_at`` is set and the token cleared, which tells a
    connection of the same Google account that was under way that its new token ended too.
    """

    __tablename__ = "google_revocations"
    __table_args__ = (Index("ix_google_revocations_project_subject", "project", "subject"),)

    # None for a grant whose id token named no Google account: the periodic task asks Google
    # whose it is before revoking it.
    subject: Mapped[str | None] = mapped_column(String(255))
    # The OAuth client that issued the grant: only it can ask Google whose grant it is.
    client_id: Mapped[str] = mapped_column(String(255))
    project: Mapped[str] = mapped_column(String(255))
    # Whose grant it was, for the audit log.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    refresh_token: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When to try again; the delay doubles after each failure, up to a day.
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # When the audit log said Google had not confirmed for a long time.
    overdue_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
