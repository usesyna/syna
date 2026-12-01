"""Connections, their sync runs, webhook deliveries, the items their source restricts, and
the rules that route what they import."""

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
    # Created by an instance admin: its routing rules choose where items go, and what no
    # rule takes waits in its workspace, the fallback, until someone files it.
    INSTANCE = "instance"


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

    ``project_id``, ``level_rank`` and ``audience_id`` are where new items go
    when no routing rule takes them (see :class:`RoutingRule`); an imported item
    keeps them for good, like the memory service guarantees. An instance
    connection may have no project: what no rule takes then waits, unrouted,
    in its workspace.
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
        CheckConstraint(
            "(project_id IS NULL) = (level_rank IS NULL) "
            "AND (project_id IS NOT NULL OR scope = 'instance')",
            name="default_target",
        ),
        Index(None, "workspace_id"),
        Index(None, "owner_id"),
        Index("ix_connections_due", "next_sync_at", postgresql_where=text("state = 'active'")),
    )

    # Its own key too: an instance connection without a project goes with its workspace.
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # Unset only on an instance connection without a default project.
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    level_rank: Mapped[int | None] = mapped_column(Integer)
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
    # Where what it wrote, held or removed is (see ``syna.connections.service.reaches``);
    # None when that is not known, and its details are then shown to nobody.
    reach: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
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
        UniqueConstraint("connection_id", "replay_key"),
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
    # What the source signed, such as a hash of the body: dropped when seen again too.
    replay_key: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[DeliveryStatus] = mapped_column(string_enum(DeliveryStatus, "status"))
    events: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    event_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Where what applying it wrote, held or removed is, like a run's.
    reach: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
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
    # The latest version of the source seen restricted, kept even when its content was not
    # (a copy filed in another workspace keeps what it said): an older version never lifts it.
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RouteState(enum.StrEnum):
    ACTIVE = "active"
    # Waits for an owner or admin of the target workspace to accept it.
    PENDING = "pending"
    # Its author can no longer file into the target, or the target project is gone.
    PAUSED = "paused"


class RouteVia(enum.StrEnum):
    RULE = "rule"
    # The connection's own project: no rule took the item.
    DEFAULT = "default"
    # Where its parent went: a parent and its children share a project.
    PARENT = "parent"
    # Filed by a person from where it waited.
    MANUAL = "manual"


class RoutingRule(UpdatedAtMixin, Base):
    """Where the new items of a connection that match ``conditions`` go.

    Rules are tried by ``position``, the first that matches wins; an item no rule
    takes goes to the connection's own target. A rule files with the access of its
    author (``created_by_id``), checked when it is saved and on every run: an author
    who can no longer administer the project, or read its level, pauses it. While it
    is pending or paused, what it takes waits as an unrouted item instead of falling
    through to the next rule.
    """

    __tablename__ = "connection_routing_rules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_connection_routing_rules_project",
            ondelete="SET NULL (project_id)",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_connection_routing_rules_level",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_connection_routing_rules_audience",
        ),
        CheckConstraint("position >= 0", name="position_positive"),
        Index(None, "connection_id", "position"),
        Index(None, "workspace_id"),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    # ``syna.connections.routing.RouteConditions``.
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # Unset once the project is deleted: the rule then holds what it takes.
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    level_rank: Mapped[int] = mapped_column(Integer)
    # For a private personal connection: its owner alone reads what the rule files.
    audience_id: Mapped[uuid.UUID | None] = mapped_column()
    state: Mapped[RouteState] = mapped_column(string_enum(RouteState, "state"))
    # Why it is paused, in plain language, and the code of that sentence.
    state_message: Mapped[str | None] = mapped_column(Text)
    state_message_code: Mapped[str | None] = mapped_column(String(64))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    accepted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UnroutedItem(UpdatedAtMixin, Base):
    """An item of a connection that waits for a destination, kept out of the memory.

    It waits in ``workspace_id``: the workspace of the rule that took it (pending or
    paused), or the connection's workspace when nothing took it, when the source
    restricts it, or while it waits for its parent. It is filed there or nowhere.
    ``item`` is the content as the memory would store it, so it can be filed
    without asking the source again; it is forgotten when the source has not sent
    it for a while (see ``syna.connections.tasks``).
    """

    __tablename__ = "connection_unrouted_items"
    __table_args__ = (
        UniqueConstraint("connection_id", "external_id"),
        Index(None, "workspace_id", "created_at"),
        Index(None, "connection_id", "parent_external_id"),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connection_routing_rules.id", ondelete="SET NULL"), index=True
    )
    external_id: Mapped[str] = mapped_column(String(512))
    parent_external_id: Mapped[str | None] = mapped_column(String(512))
    item: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # When the source last changed ``item``: an older delivery never replaces it.
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The source restricted it while it waited: filed at the top level of the connection's
    # workspace, until a person agrees to lower it.
    restricted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Whether the version in ``item`` is restricted by the source: once it is filed, a
    # person is asked to lower it when this is false and ``restricted`` is true.
    source_restricted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # It names a parent not imported yet, and waits for it in the connection's workspace.
    awaiting_parent: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The lowest level it may be filed at, from the connection and the rule that held it,
    # and whether only the owner of the connection may see and file it: kept with the item,
    # so neither goes away with the rule, and neither ever goes down.
    min_level_rank: Mapped[int | None] = mapped_column(Integer)
    private: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # It waits where the connection kept what it could not place when it got there, not
    # where a rule or its parent took it: it stays there when the fallback moves.
    home: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RoutedItem(Base):
    """The routing log: where an imported item went when it was created, and why."""

    __tablename__ = "connection_routed_items"

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), unique=True
    )
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connection_routing_rules.id", ondelete="SET NULL"), index=True
    )
    via: Mapped[RouteVia] = mapped_column(string_enum(RouteVia, "via"))
    # The level the route gave it, before any restriction of the source raised it.
    level_rank: Mapped[int] = mapped_column(Integer)
    # Where it was filed then, which a later move does not change; null when that place is
    # gone, or for a row logged before it was kept.
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL")
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL")
    )
