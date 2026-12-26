"""Who a page was shared with, one by one."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class GrantAccess(enum.StrEnum):
    """What the person may do, each including the ones before it."""

    READ = "read"
    COMMENT = "comment"
    # Not offered by the API: nobody edits what was shared with them yet.
    EDIT = "edit"

    def allows(self, wanted: "GrantAccess") -> bool:
        order = list(GrantAccess)
        return order.index(self) >= order.index(wanted)


class PageGrant(UpdatedAtMixin, Base):
    """A page or a database given to one person of its workspace.

    It opens nothing by itself: :func:`syna.grants.service.held` decides at every request what
    it covers now.
    """

    __tablename__ = "page_grants"
    __table_args__ = (
        UniqueConstraint("page_id", "user_id"),
        # Whoever leaves the workspace leaves what was shared with them.
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_page_grants_workspace_member",
            ondelete="CASCADE",
        ),
        Index(None, "workspace_id", "user_id"),
        Index(None, "user_id"),
    )

    # Of the page when it was shared: a page taken to another workspace is shared no more.
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column()
    access: Mapped[GrantAccess] = mapped_column(string_enum(GrantAccess, "access"))
    # Whether it covers the pages inside too. The rows of a database always go with it.
    include_inside: Mapped[bool] = mapped_column(server_default=text("false"))
    # The clearance of who shared it: they open nothing they could not read themselves.
    max_level_rank: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
