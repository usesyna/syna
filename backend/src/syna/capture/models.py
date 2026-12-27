"""The personal inbox of quick captures, and the tokens that may only add to it."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class FetchState(enum.StrEnum):
    # The page behind the URL is being read by the worker.
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class Capture(UpdatedAtMixin, Base):
    """Something dropped into a person's inbox, to be filed into a project later.

    It belongs to its owner alone, outside every workspace: no role reaches it.
    Filing turns it into ordinary content of a project and removes it.
    """

    __tablename__ = "captures"
    __table_args__ = (
        Index(None, "owner_id", "created_at"),
        Index(
            "ix_captures_fetch_pending",
            "fetch_requested_at",
            postgresql_where=text("fetch_state = 'pending'"),
        ),
        # A message forwarded twice, or delivered again by the provider, is kept once.
        Index(
            "uq_captures_owner_message",
            "owner_id",
            "message_id",
            unique=True,
            postgresql_where=text("message_id IS NOT NULL"),
        ),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    url: Mapped[str | None] = mapped_column(String(2048))
    title: Mapped[str | None] = mapped_column(Text)
    # Text the person selected on the page.
    selection: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    # Where it came from: bookmarklet, share, api.
    client_name: Mapped[str | None] = mapped_column(String(120))

    # Set when only a URL was given: the worker reads the page (untrusted content).
    fetch_state: Mapped[FetchState | None] = mapped_column(string_enum(FetchState, "fetch_state"))
    fetch_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Runs of the job since the fetch was asked for; past a few it fails for good.
    fetch_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Why the page could not be read, in plain language.
    fetch_error: Mapped[str | None] = mapped_column(Text)
    page_title: Mapped[str | None] = mapped_column(Text)
    page_text: Mapped[str | None] = mapped_column(Text)

    # Sent by e-mail to the owner's capture address: who sent it, and the Message-ID.
    sender: Mapped[str | None] = mapped_column(String(320))
    message_id: Mapped[str | None] = mapped_column(String(255))


class CaptureFile(Base):
    """A file of a capture: attached to a mail, or added by its person.

    It lives in the blob store under ``storage_key`` and belongs to its capture alone:
    filing the capture copies it into the project, discarding it purges the blob.
    """

    __tablename__ = "capture_files"

    capture_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("captures.id", ondelete="CASCADE"), index=True
    )
    file_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)


class CaptureReceipt(Base):
    """A message a person's capture address took, by its Message-ID or, without one, the
    digest of its source: delivered again (a provider's retry, a mailbox read again) it is
    not kept twice, even once its capture was filed or deleted. Kept a few weeks.

    One made by a client that chose an ``attempt_id`` has a receipt too, which leads to its
    capture while it is in the inbox."""

    __tablename__ = "capture_receipts"
    __table_args__ = (UniqueConstraint("owner_id", "message_key"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    message_key: Mapped[str] = mapped_column(String(255))
    capture_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("captures.id", ondelete="SET NULL"), index=True
    )
    # Of what an attempt sent: the capture itself may be edited since.
    digest: Mapped[str | None] = mapped_column(String(64))


class CaptureAddress(Base):
    """A private e-mail address, capture+<token>@<domain>, that adds what it receives.

    A person's lands in their captures; one of an e-mail connection (a workspace address,
    created by its admins) goes through the routing rules of that connection. A new token
    replaces the old one, which stops working at once.
    """

    __tablename__ = "capture_addresses"
    __table_args__ = (
        CheckConstraint("(user_id IS NULL) <> (connection_id IS NULL)", name="one_owner"),
    )

    token: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE"), unique=True
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaptureToken(Base):
    """A token that can only add to its owner's inbox: ``Authorization: Bearer syna_cap_...``.

    Unlike a personal access token it reads nothing and reaches no workspace,
    so it can live in a share shortcut or a script without much at stake.
    """

    __tablename__ = "capture_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
