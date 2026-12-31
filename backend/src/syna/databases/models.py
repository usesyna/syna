"""Databases: a property schema on a page of kind ``database``, rows that are pages of kind ``row``.

A database is a page, so it sits in the page tree, carries a confidentiality
level and goes to the trash like any page; ``databases`` adds its schema under
the same id. Each row is a child page of kind ``row``: its title is the page
title, its body the page document, and it follows the tree rules (a row is at
least as confidential as its database and can be raised on its own).
``database_rows`` adds the property values under the id of the row page.

Storage of values
-----------------
The values of a row are one JSONB object keyed by property id, in
``database_rows.values``, rather than a typed table with one row per value:

* a row is one tuple, so an update with its version check is a single write,
  and reading a page of rows needs no pivot;
* changing the type of a property rewrites one key in place;
* filters and sorts compile to expressions on ``values -> '<property id>'``
  evaluated over the rows of one database, which ``ix_database_rows_order``
  narrows and gives in their own order; the GIN index
  (``jsonb_path_ops``) serves the containment filters of select, multi-select,
  people and relations (``values @> '{"<id>": [...]}'``).

Computed properties (formulas, rollups) are never stored: they are evaluated
for the reader, under the reader's access.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    Double,
    FetchedValue,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, ChangeStamp, UpdatedAtMixin, string_enum
from syna.workspaces.models import RowPageLayout as RowPageLayout


class Database(ChangeStamp, Base):
    """The schema of a database page; ``id`` is the id of that page."""

    __tablename__ = "databases"

    id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), primary_key=True, sort_order=-1
    )
    description: Mapped[str] = mapped_column(Text, server_default="")
    # Ordered property definitions: {"id", "name", "type", "config", "deleted_at"}.
    properties: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    task_settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # NULL follows the project, then the workspace, then the instance.
    page_layout: Mapped[RowPageLayout | None] = mapped_column(
        string_enum(RowPageLayout, "page_layout", length=16)
    )
    # Person properties: only the people in them, who created a row and the admins read it.
    # NULL leaves the rows open to everyone who reads the database.
    restricted_by: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    # The people of the project who read the database, besides its admins. NULL: all of them.
    restricted_to: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    # The number the next row gets (unique id property).
    next_number: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    # Incremented by every schema change.
    schema_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # The latest mapped conversion, loaded only when undoing it.
    conversion_undo: Mapped[dict[str, Any] | None] = mapped_column(JSONB, deferred=True)


class DatabaseRow(ChangeStamp, Base):
    """The property values of a row page; ``id`` is the id of that page."""

    __tablename__ = "database_rows"
    __table_args__ = (
        Index(
            "ix_database_rows_values",
            "values",
            postgresql_using="gin",
            postgresql_ops={"values": "jsonb_path_ops"},
        ),
        # The rows of a database in its own order: see ``ROW_POSITION``.
        Index(
            "ix_database_rows_order",
            "database_id",
            text("coalesce(position, 'Infinity'::float8)"),
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), primary_key=True, sort_order=-1
    )
    values: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # Incremented by every change of the values or the title: the update checks it.
    version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # The parent of its page, kept by triggers on both tables: what a query of a large
    # database looks its rows up by. No foreign key: the page already has one.
    database_id: Mapped[uuid.UUID | None] = mapped_column(server_default=FetchedValue())
    # Manual order inside the database; a row moved between two others takes the midpoint.
    position: Mapped[float | None] = mapped_column(Double)
    number: Mapped[int | None] = mapped_column(Integer)
    public_form_submission: Mapped[bool] = mapped_column(server_default=text("false"))


class DatabaseRowChange(Base):
    """What somebody changed in a row at once, before it was here: the history the product it
    comes from had of it (``syna.atlassian_import``). Nothing is added to it here."""

    __tablename__ = "database_row_changes"
    __table_args__ = (Index(None, "row_id", "changed_at", "id"),)

    row_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("database_rows.id", ondelete="CASCADE"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Of who has no account here.
    author_name: Mapped[str | None] = mapped_column(String(120))
    # {"field", "old", "new"} as words of there, with "property_id" when it is one of here.
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


# Rows without a place of their own come last. Written as the index has it.
ROW_POSITION = func.coalesce(DatabaseRow.position, literal_column("'Infinity'::float8"))


class DatabaseSource(Base):
    """The connection a database follows (``syna.databases.synced``); ``id`` is the database."""

    __tablename__ = "database_sources"

    id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("databases.id", ondelete="CASCADE"), primary_key=True, sort_order=-1
    )
    # No foreign key: a connection can go and leave its items, whose rows stay as they are.
    connection_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # Where it was set up: a database moved elsewhere stops following.
    project_id: Mapped[uuid.UUID] = mapped_column()
    connector_key: Mapped[str] = mapped_column(String(64))
    item_types: Mapped[list[str]] = mapped_column(JSONB)
    # The property each part of an item is written in: {"state": "<property id>", ...}.
    fields: Mapped[dict[str, str]] = mapped_column(JSONB)
    # Who set it up: a sync reads and writes with their access.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    problem: Mapped[str | None] = mapped_column(String(16))
    full: Mapped[bool] = mapped_column(server_default=text("false"), default=False)


class DatabaseSourceRow(Base):
    """The imported item a row follows; ``id`` is the row."""

    __tablename__ = "database_source_rows"
    __table_args__ = (UniqueConstraint("database_id", "item_id"),)

    id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("database_rows.id", ondelete="CASCADE"), primary_key=True, sort_order=-1
    )
    database_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("database_sources.id", ondelete="CASCADE")
    )
    # No foreign key: once the item is purged, its row still has to go.
    item_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # The state of the item the row was last written from.
    item_seq: Mapped[int | None] = mapped_column(BigInteger)
    # In the trash because its item went away: back when the item is.
    withdrawn: Mapped[bool] = mapped_column(server_default=text("false"), default=False)


class RowPullRequest(Base):
    """A pull request that names a row, found in the background (``pull_requests``)."""

    __tablename__ = "row_pull_requests"
    __table_args__ = (UniqueConstraint("row_id", "item_id"),)

    row_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("database_rows.id", ondelete="CASCADE"))
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), index=True
    )
    # Named by the branch, as last told: the source does not always tell it.
    by_branch: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    # Whether it still names the row. One that stopped is kept for its state, so that a
    # reference put back does not act again.
    named: Mapped[bool] = mapped_column(server_default=text("true"), default=True)
    # Open, draft, merged or closed, as last acted on: null before the first time.
    state: Mapped[str | None] = mapped_column(String(8))
    # When what last moved the row happened, by the property it moved: what happened before
    # that, read later, moves it no more.
    moved: Mapped[dict[str, str]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), default=dict
    )


class DatabaseViewLayout(enum.StrEnum):
    TABLE = "table"
    BOARD = "board"
    LIST = "list"
    CALENDAR = "calendar"
    GALLERY = "gallery"
    TIMELINE = "timeline"
    CHART = "chart"
    FORM = "form"
    FEED = "feed"
    MAP = "map"


DETACHED_VIEW_OPTIONS = "_detached_options"


class DatabaseView(ChangeStamp, UpdatedAtMixin, Base):
    __tablename__ = "database_views"
    __table_args__ = (Index(None, "database_id", "position"),)

    database_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("databases.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    layout: Mapped[DatabaseViewLayout] = mapped_column(string_enum(DatabaseViewLayout, "layout"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    filter_revision: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The page whose ``databaseView`` block owns this view: hidden from the database's own
    # views, removed with that block and kept until the page itself is purged.
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )

    @property
    def active_config(self) -> dict[str, Any]:
        return {key: value for key, value in self.config.items() if key != DETACHED_VIEW_OPTIONS}


class DatabaseForm(ChangeStamp, Base):
    """Configuration and submission capability owned by a form view."""

    __tablename__ = "database_forms"

    id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("database_views.id", ondelete="CASCADE"), primary_key=True, sort_order=-1
    )
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB)
    editor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    project_id: Mapped[uuid.UUID] = mapped_column()
    level_rank: Mapped[int] = mapped_column(Integer)
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    token_encrypted: Mapped[str | None] = mapped_column(Text)
    confirmed_digest: Mapped[str | None] = mapped_column(String(64))
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    needs_attention: Mapped[bool] = mapped_column(server_default=text("false"))


class DatabaseTemplate(ChangeStamp, UpdatedAtMixin, Base):
    """Default title, values and body for new rows."""

    __tablename__ = "database_templates"
    __table_args__ = (Index(None, "database_id", "position"),)

    database_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("databases.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(255), server_default="")
    icon: Mapped[str | None] = mapped_column(String(64))
    values: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # Plain text, one paragraph per line.
    body: Mapped[str] = mapped_column(Text, server_default="")
    # The document of the row it was made from, taken over ``body`` when set.
    state: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    has_content: Mapped[bool] = mapped_column(
        Boolean, Computed("state IS NOT NULL", persisted=True)
    )
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class CalendarFeed(Base):
    __tablename__ = "calendar_feeds"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)


class ReminderSweep(Base):
    __tablename__ = "reminder_sweeps"

    name: Mapped[str] = mapped_column(String(64), unique=True)
    swept_through: Mapped[datetime] = mapped_column(DateTime(timezone=True))
