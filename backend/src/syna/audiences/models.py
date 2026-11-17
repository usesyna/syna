"""Audiences and their members."""

import uuid

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class Audience(Base):
    __tablename__ = "audiences"
    # Target of the composite foreign keys that keep an audience, its members
    # and the content it restricts inside one workspace.
    __table_args__ = (UniqueConstraint("workspace_id", "id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))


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
