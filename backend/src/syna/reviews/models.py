"""What a review of the accesses found, and what was answered."""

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
    SmallInteger,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.auth.models import PersonNameText
from syna.db import Base, UpdatedAtMixin, string_enum


class ListKind(enum.StrEnum):
    GROUP = "group"
    PROJECT = "project"
    # Who administers the workspace, whole or in part.
    ADMINS = "admins"


class Answer(enum.StrEnum):
    KEEP = "keep"
    REMOVE = "remove"
    # They lost it in another way before anyone answered.
    GONE = "gone"
    # The project was in the trash: nobody opens it, and restored it is as before.
    TRASHED = "trashed"


class AccessReviewPlan(UpdatedAtMixin, Base):
    """How often the accesses of a workspace are checked. Without a row: never."""

    __tablename__ = "access_review_plans"
    __table_args__ = (CheckConstraint("months IN (3, 6, 12)", name="months"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), unique=True
    )
    months: Mapped[int | None] = mapped_column(SmallInteger)
    next_on: Mapped[date | None] = mapped_column(Date)


class AccessReview(Base):
    __tablename__ = "access_reviews"
    __table_args__ = (
        Index(None, "workspace_id", "created_at"),
        Index(
            "uq_access_reviews_open",
            "workspace_id",
            unique=True,
            postgresql_where=text("finished_at IS NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # Null when it started by itself.
    started_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # 0 asked, 1 and 2 reminded, 3 passed to the owners.
    stage: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    stage_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccessReviewList(Base):
    __tablename__ = "access_review_lists"
    __table_args__ = (Index(None, "review_id"), Index(None, "kind", "target_id"))

    review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("access_reviews.id", ondelete="CASCADE")
    )
    kind: Mapped[ListKind] = mapped_column(string_enum(ListKind, "kind"))
    # The group, the project or the workspace: it may go before the record does.
    target_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(Text)


class AccessReviewEntry(Base):
    """One person of a list, as they were when the review started."""

    __tablename__ = "access_review_entries"
    __table_args__ = (Index(None, "list_id"), Index(None, "user_id"))

    list_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("access_review_lists.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(PersonNameText)
    email: Mapped[str] = mapped_column(Text)
    is_external: Mapped[bool] = mapped_column(Boolean)
    # A role, duties, or whether they are responsible for the group.
    holds: Mapped[list[str]] = mapped_column(JSONB)
    ends_on: Mapped[date | None] = mapped_column(Date)
    answer: Mapped[Answer | None] = mapped_column(string_enum(Answer, "answer"))
    answered_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    answered_by: Mapped[str | None] = mapped_column(PersonNameText)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Without it, they still opened the project through a group when the review ended.
    by_group: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
