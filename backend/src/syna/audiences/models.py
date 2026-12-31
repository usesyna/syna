"""Audiences and their members."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class Audience(Base):
    __tablename__ = "audiences"
    # Target of the composite foreign keys that keep an audience, its members
    # and the content it restricts inside one workspace.
    __table_args__ = (UniqueConstraint("workspace_id", "id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # Page audiences have an owner even after their workspace membership ends.
    page_owner_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    # The database row it is for: its members follow the row (``syna.databases.row_access``).
    # Or the page kept for who reads what it was made from (``syna.pages.new_readers``).
    row_id: Mapped[uuid.UUID | None] = mapped_column(index=True, unique=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The people of a direct conversation. What they write belongs to no project and has
    # no level of its own, so a token limited to some projects or capped at a level
    # never reaches it (see syna.permissions.audiences_reached).
    direct: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Of content brought in from another product, who it was kept for there, as it was written:
    # {"people": [names], "groups": [names]}. To show to who may see its members, never to
    # decide who reads. Deferred so that earlier data migrations can still load an audience.
    origin: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)


class AudienceMember(Base):
    """``workspace_id`` is repeated so that the database guarantees a member of an
    audience is a member of its workspace, and removes the row when that ends."""

    __tablename__ = "audience_members"
    __table_args__ = (
        UniqueConstraint("audience_id", "user_id"),
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_audience_members_audience",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_audience_members_workspace_member",
            ondelete="CASCADE",
        ),
        Index(None, "user_id", "audience_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    audience_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
