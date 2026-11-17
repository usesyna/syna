"""Connections, their sync runs, webhook deliveries and the items their source restricts."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class ConnectionScope(enum.StrEnum):
    # Created by a workspace admin; what it imports is for the project at its level.
    SHARED = "shared"
    # Owned by one user and visible only to them.
    PERSONAL = "personal"


class ConnectionState(enum.StrEnum):
    # Being set up: never synced, webhooks refused.
    DRAFT = "draft"
    ACTIVE = "active"
    # Stopped by a person, or because its owner lost access.
    PAUSED = "paused"
    # Stopped until someone fixes what the error message says, then retries.
    ERROR = "error"
    # Being removed with what it imported.
    DISABLED = "disabled"


class RunStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    # The worker stopped in the middle; the next run resumes from the last checkpoint.
    INTERRUPTED = "interrupted"
    # Stopped because the connection was paused or removed meanwhile.
    CANCELLED = "cancelled"


class RunTrigger(enum.StrEnum):
    SCHEDULE = "schedule"
    MANUAL = "manual"
    ACTIVATE = "activate"
    RETRY = "retry"


class DeliveryStatus(enum.StrEnum):
    # Accepted and waiting for the worker.
    PENDING = "pending"
    PROCESSED = "processed"
    # The source sent a delivery id it had sent before: ignored.
    DUPLICATE = "duplicate"
    # Refused before reading it: bad signature, too large, malformed.
    REJECTED = "rejected"
    # Accepted, but the connection was paused or removed before it was processed.
    DROPPED = "dropped"


class RestrictionState(enum.StrEnum):
    # The source restricts the item: it is stored at the top level.
    RESTRICTED = "restricted"
    # The source no longer restricts it: a person decides whether to lower it.
    LIFTED = "lifted"
    # A person chose to keep it at the top level.
    KEPT = "kept"


class Connection(UpdatedAtMixin, Base):
    """A configured instance of a connector.

    ``project_id``, ``level_rank`` and ``audience_id`` are where new items go;
    an imported item keeps them for good, like the memory service guarantees.
    ``secrets`` holds the encrypted JSON of the secret fields; ``secret_fields``
    lists which are set, so they can be shown without decrypting.
    """

    __tablename__ = "connections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_connections_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_connections_level",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_connections_audience",
        ),
        CheckConstraint("(scope = 'personal') = (owner_id IS NOT NULL)", name="personal_owner"),
        CheckConstraint("sync_interval_minutes > 0", name="interval_positive"),
        Index(None, "workspace_id"),
        Index(None, "owner_id"),
        Index("ix_connections_due", "next_sync_at", postgresql_where=text("state = 'active'")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    level_rank: Mapped[int] = mapped_column(Integer)
    # Personal connections that keep what they import for their owner alone.
    audience_id: Mapped[uuid.UUID | None] = mapped_column()
    scope: Mapped[ConnectionScope] = mapped_column(string_enum(ConnectionScope, "scope"))
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    connector_key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    secrets: Mapped[str | None] = mapped_column(Text)
    secret_fields: Mapped[list[str]] = mapped_column(ARRAY(String(64)), server_default=text("'{}'"))

    state: Mapped[ConnectionState] = mapped_column(
        string_enum(ConnectionState, "state"), server_default=ConnectionState.DRAFT.value
    )
    # Why it is paused or disabled, in plain language, and the code of that sentence.
    state_message: Mapped[str | None] = mapped_column(Text)
    state_message_code: Mapped[str | None] = mapped_column(String(64))
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, server_default=text("60"))
    # Unguessable part of the public webhook URL.
    hook_id: Mapped[str] = mapped_column(String(64), unique=True)

    # Position of the last checkpoint; empty asks for a full sync.
    cursor: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # Set while a full sync is under way, across interrupted runs: what the sweep compares.
    full_sync_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Held by the run in progress; another run starts only once it has expired.
    lease_token: Mapped[uuid.UUID | None] = mapped_column()
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when removal with purge was asked; a sweeper finishes it if its job is lost.
    remove_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(String(32))
    error_message: Mapped[str | None] = mapped_column(Text)
    error_fix: Mapped[str | None] = mapped_column(Text)
    # The codes of those two sentences (see ``syna.connections.errors``) and the values they state.
    error_message_code: Mapped[str | None] = mapped_column(String(64))
    error_fix_code: Mapped[str | None] = mapped_column(String(64))
    error_params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class ConnectionRun(Base):
    """One sync run, with its totals. ``created_at`` is when it started."""

    __tablename__ = "connection_runs"
    __table_args__ = (Index(None, "connection_id", "created_at"),)

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    trigger: Mapped[RunTrigger] = mapped_column(string_enum(RunTrigger, "trigger"))
    full: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[RunStatus] = mapped_column(
        string_enum(RunStatus, "status"), server_default=RunStatus.RUNNING.value
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seen: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    updated: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    deleted: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    skipped: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    failed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # The first problems met, as [{"external_id": ..., "message": ..., "code": ..., "params": ...}];
    # never content.
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error_code: Mapped[str | None] = mapped_column(String(32))
    # What happened, in plain language, with the code of that sentence and the values it states.
    message: Mapped[str | None] = mapped_column(Text)
    message_code: Mapped[str | None] = mapped_column(String(64))
    message_params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )


class WebhookDelivery(Base):
    """A request received on the webhook URL of a connection. ``created_at`` is its arrival.

    ``events`` holds what the connector extracted until the worker applies it,
    then it is cleared: deliveries are kept for their status, not their content.
    """

    __tablename__ = "connection_deliveries"
    __table_args__ = (
        UniqueConstraint("connection_id", "delivery_id"),
        Index(None, "connection_id", "created_at"),
        Index(None, "created_at"),
        Index(
            "ix_connection_deliveries_pending",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE")
    )
    # Identifier given by the source, used to drop a delivery seen before.
    delivery_id: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[DeliveryStatus] = mapped_column(string_enum(DeliveryStatus, "status"))
    events: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    event_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    message: Mapped[str | None] = mapped_column(Text)
    message_code: Mapped[str | None] = mapped_column(String(64))
    message_params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )


class RestrictedItem(Base):
    """An item a connection imported as restricted by its source, at the top level."""

    __tablename__ = "connection_restricted_items"
    __table_args__ = (Index(None, "connection_id", "state"),)

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), unique=True
    )
    state: Mapped[RestrictionState] = mapped_column(string_enum(RestrictionState, "state"))
    # When the source stopped restricting it.
    lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
