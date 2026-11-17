"""The stored favourites of a member."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base

# Exactly one target per row; its column says what kind of thing it is.
TARGET_COLUMNS = ("project_id", "page_id", "whiteboard_id", "conversation_id")


class Favourite(Base):
    """A shortcut of a person in a workspace, at its place in their list."""

    __tablename__ = "favourites"
    __table_args__ = (
        # Removed with the membership.
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_favourites_workspace_member",
            ondelete="CASCADE",
        ),
        CheckConstraint(f"num_nonnulls({', '.join(TARGET_COLUMNS)}) = 1", name="one_target"),
        *(UniqueConstraint("workspace_id", "user_id", column) for column in TARGET_COLUMNS),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
    # Removed with the target when it is deleted for good.
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )
    whiteboard_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("whiteboards.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
