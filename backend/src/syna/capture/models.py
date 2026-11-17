"""The personal inbox of quick captures, and the tokens that may only add to it."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, text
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
