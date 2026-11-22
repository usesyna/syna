"""Public sites and the scope confirmed by their publisher."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, ForeignKey, String, Table, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class PublicSite(Base):
    __tablename__ = "public_sites"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), unique=True
    )
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    title: Mapped[str] = mapped_column(String(120))
    icon: Mapped[str | None] = mapped_column(String(64))
    theme: Mapped[str] = mapped_column(String(8))
    level_rank: Mapped[int]
    # Scope survives unpublishing, including a root that has since been removed.
    root_id: Mapped[uuid.UUID | None]
    excluded_ids: Mapped[list[str]] = mapped_column(JSONB)
    confirmed: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    visits: Mapped[int] = mapped_column(server_default=text("0"))


# Reservations survive project deletion so an old link cannot lead to someone else's site.
site_slug_reservations = Table(
    "site_slug_reservations",
    Base.metadata,
    Column("slug", String(63), primary_key=True),
    Column("project_id", Uuid, nullable=False),
)


# A row is needed only after a page or whiteboard changes its publication scope.
# Keeping the revisions here also leaves the historical content models unchanged.
site_content_revisions = Table(
    "site_content_revisions",
    Base.metadata,
    Column("id", Uuid, primary_key=True),
    Column("revision", Uuid, server_default=text("gen_random_uuid()"), nullable=False),
)
