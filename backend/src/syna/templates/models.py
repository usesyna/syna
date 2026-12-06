"""Snapshots of document pages and of whole projects that can be reused as templates."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class PageTemplate(Base):
    __tablename__ = "page_templates"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    shared: Mapped[bool]
    level_rank: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500))
    icon: Mapped[str | None] = mapped_column(String(64))
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    has_inserted_answer: Mapped[bool] = mapped_column(server_default=text("false"))


class SavedProjectTemplate(UpdatedAtMixin, Base):
    """A project saved as a template (``syna.templates.saved``).

    ``snapshot`` holds the pages, databases and automations of the project as they were
    when it was saved, each part with its level; who uses the template receives only the
    parts at or below their own clearance. Files travel as attachments owned by the
    template. ``instance_wide`` lets the admins of every workspace use it.
    """

    __tablename__ = "project_templates"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    source_project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), server_default="")
    icon: Mapped[str | None] = mapped_column(String(64))
    include_content: Mapped[bool]
    include_automations: Mapped[bool]
    instance_wide: Mapped[bool] = mapped_column(server_default=text("false"))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
