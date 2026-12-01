"""What Home keeps between requests."""

import uuid
from datetime import date
from typing import Any

from sqlalchemy import Date, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class BriefingSummary(Base):
    """The summary of a person's briefing, written by a model at most once a day.

    Each sentence keeps the items it cites; it is shown only while the person can
    still read every one of them.
    """

    __tablename__ = "briefing_summaries"
    __table_args__ = (UniqueConstraint("user_id", "day", "language"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date)
    language: Mapped[str] = mapped_column(String(8))
    sentences: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
