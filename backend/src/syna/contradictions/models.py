"""Pairs of approved facts, or of other sources, that disagree, and how a reviewer resolved
them."""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class Relation(enum.StrEnum):
    # Both cannot be true at the same time.
    CONTRADICT = "contradict"
    # One is a newer version of the other.
    UPDATE = "update"
    # The same text, found without a model.
    DUPLICATE = "duplicate"


class Status(enum.StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


class Resolution(enum.StrEnum):
    # One fact stays; the other is rejected.
    KEEP = "keep"
    # Both stay; the winner applies from a date and the other is its history.
    SUPERSEDE = "supersede"
    # Both stay, each with the context in which it holds.
    BOTH = "both"
    # A new fact replaces both, which are rejected.
    MERGE = "merge"


class FactContradiction(UpdatedAtMixin, Base):
    """Two facts of one project compared, as they read then, and whether they disagree.

        ``first_id`` is the smaller id, so a pair of texts is stored once: each fact's
        ``*_revision`` is that of its title and text when compared
        (``service.text_revision``). An edited fact is compared again; a decision taken on
        older texts stays in the history, and so does a decision that set a fact aside once
    that fact is approved again: the same texts are then open again in a new row.
    ``relation`` is None when the model found that
        they agree: kept so that the same texts are not sent again, never listed. Nothing here says
        where the pair lives or who may read it: the project and the access check
        are read from ``memory_items`` at query time, and a pair is shown only to
        someone who can read both facts. ``reason`` is written by the model
        from the text of both facts and has their highest level.

    A pair may also be of two sources an answer of Ask found to disagree, at least one of
    them not a fact of the same project (``service.report``). It has one row, opened again
    when a source changed since the decision and they still disagree. Its ``reason`` holds
    what each source says, word for word: two lines, that of ``first_id`` first.
    """

    __tablename__ = "memory_fact_contradictions"
    __table_args__ = (
        # One open comparison of two texts. A decision that set a fact aside opens the
        # pair again once both are approved again: the decision stays in the history.
        Index(
            "uq_memory_fact_contradictions_open",
            "first_id",
            "second_id",
            "first_revision",
            "second_revision",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        CheckConstraint("first_id < second_id", name="ordered"),
        CheckConstraint("(status = 'resolved') = (resolution IS NOT NULL)", name="resolved"),
        Index(None, "first_id", "second_id"),
        Index(None, "second_id"),
    )

    first_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_items.id", ondelete="CASCADE"))
    second_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_items.id", ondelete="CASCADE"))
    first_revision: Mapped[str] = mapped_column(String(64))
    second_revision: Mapped[str] = mapped_column(String(64))
    relation: Mapped[Relation | None] = mapped_column(string_enum(Relation, "relation"))
    reason: Mapped[str | None] = mapped_column(Text)
    # False: found only by an answer to someone who does not edit both. It is in the review of
    # who does, and told to nobody else until they decide.
    confirmed: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Whether the worker compared the two as they read here, whatever it found: what only an
    # answer says does not spare the comparison, and is not a reason to repeat it.
    judged: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    status: Mapped[Status] = mapped_column(
        string_enum(Status, "status"), server_default=Status.OPEN.value
    )
    resolution: Mapped[Resolution | None] = mapped_column(string_enum(Resolution, "resolution"))
    winner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memory_items.id", ondelete="SET NULL")
    )
    # Supersede: the day from which the winner applies.
    effective_on: Mapped[date | None] = mapped_column(Date)
    # Both: when each fact holds.
    first_context: Mapped[str | None] = mapped_column(Text)
    second_context: Mapped[str | None] = mapped_column(Text)
    # Merge: the fact written to replace both.
    merged_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memory_items.id", ondelete="SET NULL")
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
