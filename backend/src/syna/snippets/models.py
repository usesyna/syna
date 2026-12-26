import uuid

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class Snippet(UpdatedAtMixin, Base):
    """A reusable text of a person, or of the workspace when it has no owner."""

    __tablename__ = "snippets"
    __table_args__ = (
        # Personal ones are removed with the membership.
        ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_snippets_workspace_member",
            ondelete="CASCADE",
        ),
        Index(
            "uq_snippets_workspace_name",
            "workspace_id",
            func.lower(text("name")),
            unique=True,
            postgresql_where=text("owner_id IS NULL"),
        ),
        Index(
            "uq_snippets_owner_name",
            "workspace_id",
            "owner_id",
            func.lower(text("name")),
            unique=True,
            postgresql_where=text("owner_id IS NOT NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    owner_id: Mapped[uuid.UUID | None] = mapped_column()
    name: Mapped[str] = mapped_column(String(80))
    body: Mapped[str] = mapped_column(Text)
