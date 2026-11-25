"""Public links: a page published read-only to anyone who has the link."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class PublicLinkStatus(enum.StrEnum):
    ACTIVE = "active"
    # Stopped by a change to the page or to the settings: resuming needs a new confirmation.
    SUSPENDED = "suspended"
    REVOKED = "revoked"


class SuspendReason(enum.StrEnum):
    LEVEL_RAISED = "level_raised"
    TRASHED = "trashed"
    MOVED = "moved"
    SETTING_OFF = "setting_off"
    # Who confirmed the link may no longer publish it (role, workspace rule, clearance,
    # membership). Decided when the link is read, never stored: it ends as soon as that
    # person may publish again or someone else confirms the link.
    CANNOT_PUBLISH = "cannot_publish"


class PublicLink(UpdatedAtMixin, Base):
    """A page published with a link. At most one link per page is not revoked.

    What was confirmed is stored (project, level, the pages and the files shown
    in the preview); what is served is computed at every view from the current
    state of the pages, and never goes beyond what was confirmed.
    """

    __tablename__ = "public_links"
    __table_args__ = (
        Index(
            "uq_public_links_page_id_live",
            "page_id",
            unique=True,
            postgresql_where=text("status <> 'revoked'"),
        ),
        Index(None, "workspace_id", "status"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    # The project and level of the page when the link was last confirmed.
    project_id: Mapped[uuid.UUID] = mapped_column()
    level_rank: Mapped[int] = mapped_column(Integer)
    include_subpages: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The pages (the shared page and its sub-pages) and the files confirmed. A sub-page
    # or a file that stopped qualifying since leaves this list for good; nothing joins it
    # until a new confirmation.
    confirmed_page_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'")
    )
    confirmed_attachment_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'")
    )
    # Whether the confirmation covered the values databases show (their views and the
    # properties of their rows). Links confirmed before databases showed them keep
    # serving database pages as a title and their sub-pages until confirmed again.
    database_values: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Encrypted with syna.crypto, to show the link again to who manages it; NULL once revoked.
    token_encrypted: Mapped[str | None] = mapped_column(Text)
    status: Mapped[PublicLinkStatus] = mapped_column(
        string_enum(PublicLinkStatus, "status"), server_default=PublicLinkStatus.ACTIVE.value
    )
    suspended_reason: Mapped[SuspendReason | None] = mapped_column(
        string_enum(SuspendReason, "suspended_reason")
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Who confirmed what is published (on creation, then on every resume). The
    # link serves only while this person could still publish it.
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    view_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
