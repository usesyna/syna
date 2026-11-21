"""The stored sidebar layout of a member."""

import uuid
from typing import Any

from sqlalchemy import ForeignKey, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class SidebarLayout(UpdatedAtMixin, Base):
    """The sidebar of a person in a workspace. No row: the default sidebar."""

    __tablename__ = "sidebar_layouts"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id"),
        # Removed with the membership.
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_sidebar_layouts_workspace_member",
            ondelete="CASCADE",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
    layout: Mapped[dict[str, Any]] = mapped_column(JSONB)


class UnifiedSidebarLayout(UpdatedAtMixin, Base):
    """The person's arrangement when viewing all workspaces."""

    __tablename__ = "unified_sidebar_layouts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    layout: Mapped[dict[str, Any]] = mapped_column(JSONB)
