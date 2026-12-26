"""Rules, their runs, and the page blocks they keep up to date."""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class AutomationRule(UpdatedAtMixin, Base):
    """A trigger, typed conditions and one action, run with the access of its owner.

    ``trigger``, ``conditions`` and ``action`` hold the JSON of the shapes in
    ``syna.automations.schemas``. ``default_key`` marks a rule shipped by default:
    it can be edited, disabled and restored, not deleted. A paused rule
    (``paused_at``) does nothing until a person resumes it; ``pause_reason``
    says why in plain language. A rule written through the agent server keeps the
    limits of the token that wrote it in ``envelope`` (``syna.automations.envelope``).
    """

    __tablename__ = "automation_rules"
    __mapper_args__ = {"eager_defaults": True}
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_automation_rules_project",
            ondelete="CASCADE",
        ),
        UniqueConstraint("workspace_id", "default_key"),
        Index(
            "ix_automation_rules_next_run_at",
            "next_run_at",
            postgresql_where=text("enabled AND paused_at IS NULL AND next_run_at IS NOT NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    # None: the rule covers the whole workspace.
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    name: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    trigger: Mapped[dict[str, Any]] = mapped_column(JSONB)
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    action: Mapped[dict[str, Any]] = mapped_column(JSONB)
    definition_revision: Mapped[int] = mapped_column(
        BigInteger, server_default=text("1"), server_onupdate=FetchedValue()
    )
    # Whose access the rule runs with, checked again on every run.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # The limits of the access token that created or last changed the rule through the agent
    # server, which narrow the owner's access on every run; None for a rule of a person.
    envelope: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    default_key: Mapped[str | None] = mapped_column(String(64))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pause_code: Mapped[str | None] = mapped_column(String(32))
    pause_reason: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Scheduled rules: when the next run is due.
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Where the batches of an item rule stopped: the last item looked at, by (updated_at, id).
    batch_cursor_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    batch_cursor_id: Mapped[uuid.UUID | None] = mapped_column()
    # Deadline scans walk row ids inside a fixed time window across ticks.
    # The last completed window's end becomes the next window's start.
    deadline_cursor_id: Mapped[uuid.UUID | None] = mapped_column()
    deadline_window_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutomationBatchCursor(Base):
    __tablename__ = "automation_batch_cursors"
    __table_args__ = (UniqueConstraint("rule_id", "project_id"),)

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    cursor_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cursor_id: Mapped[uuid.UUID]


class AutomationDeferredItem(Base):
    """An item skipped by a batch while one of its source projects was in trash, or while its
    file was being read."""

    __tablename__ = "automation_deferred_items"
    __table_args__ = (UniqueConstraint("rule_id", "item_id"),)

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_items.id", ondelete="CASCADE"))


class AutomationHeldItem(Base):
    """An item a rule has not worked on: it came with a large import, or the budget was spent."""

    __tablename__ = "automation_held_items"
    __table_args__ = (
        UniqueConstraint("rule_id", "item_id"),
        Index("ix_automation_held_items_item_id", "item_id"),
    )

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_items.id", ondelete="CASCADE"))
    # Someone asked the rule to work on it; None: it waits for that.
    asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Someone left it alone when its text was this one (``contradictions.text_revision``): it
    # does not wait, and the rule does not work on it until the text changes.
    left_revision: Mapped[str | None] = mapped_column(String(64))


class RunStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    # Nothing to do, or not allowed to: ``skipped`` says why.
    SKIPPED = "skipped"
    FAILED = "failed"


class AutomationRun(Base):
    """One run of a rule: what started it, what it read and wrote as counts, and the cost.

    ``dedupe_key`` names what the run is about (an item and its content, a page
    and its content, a scheduled time): a second delivery of the same event
    finds the run and does nothing.
    """

    __tablename__ = "automation_runs"
    __table_args__ = (
        UniqueConstraint("rule_id", "dedupe_key"),
        Index(None, "rule_id", "created_at"),
        Index(None, "workspace_id", "created_at"),
    )

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE")
    )
    definition_revision: Mapped[int | None] = mapped_column(BigInteger)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    trigger: Mapped[str] = mapped_column(String(16))
    dedupe_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[RunStatus] = mapped_column(string_enum(RunStatus, "status"))
    target_type: Mapped[str | None] = mapped_column(String(16))
    target_id: Mapped[uuid.UUID | None] = mapped_column()
    # Until when the worker running it holds it; past it, the run was abandoned.
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    written_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Reason -> how many: confidentiality, no_access, unchanged, duplicate, ...
    skipped: Mapped[dict[str, int]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    model_calls: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Every item the run looked at (None for runs before it was recorded): who may know
    # of a run on more than one item reads all of them.
    input_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))


class AutomationPageBlock(Base):
    """A page region a rule owns: a living block, or the digest of a project.

    The document holds the block itself (see ``syna.pages.document``); this row
    lets the rule find its pages and keeps what it last wrote.
    """

    __tablename__ = "automation_page_blocks"
    __table_args__ = (UniqueConstraint("rule_id", "page_id"),)

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )
    # The project a digest page covers, for a rule writing one page per project.
    scope_project_id: Mapped[uuid.UUID | None] = mapped_column()
    source_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=text("'{}'"))
    # Everything the content was generated from (``source_ids`` is what it cites): when one
    # of them is no longer in the page's scope, the content is blanked (``provenance``).
    input_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=text("'{}'"))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The rendered block while one of its inputs is in tenancy trash.
    suspended_content: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # The state of the block (``living.STATES``): the server's, whatever a document says.
    state: Mapped[str] = mapped_column(String(16), server_default=text("'preparing'"))


class AutomationMeetingTask(Base):
    """A meeting checklist block produces at most one task across rules and runs."""

    __tablename__ = "automation_meeting_tasks"
    __table_args__ = (UniqueConstraint("meeting_row_id", "action_block_id"),)

    meeting_row_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    action_block_id: Mapped[str] = mapped_column(Text)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="SET NULL"), index=True
    )


class AutomationOnboardingProject(Base):
    """A won deal produces at most one onboarding project across rules and runs."""

    __tablename__ = "automation_onboarding_projects"
    __table_args__ = (UniqueConstraint("deal_row_id"),)

    deal_row_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )


class AutomationOutboundWrite(Base):
    """What a rule wrote in a source through a connection, by its address there.

    When the source sends it back (a webhook, the next sync), the imported item
    is recognised by its address and triggers no rule: a rule never answers itself.
    """

    __tablename__ = "automation_outbound_writes"
    __table_args__ = (Index(None, "connection_id", "url"), UniqueConstraint("key"))

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="SET NULL")
    )
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE")
    )
    # The run and item it was sent for: a redelivery of the same run finds it.
    key: Mapped[str | None] = mapped_column(String(300))
    # ``started`` until the source answered (it may have been delivered), then ``done``.
    status: Mapped[str] = mapped_column(String(16), server_default=text("'done'"))
    url: Mapped[str | None] = mapped_column(Text)


NAME_INDEX = "uq_automation_webhooks_workspace_id_lower_name"


class AutomationWebhook(UpdatedAtMixin, Base):
    """An address outside Syna that rules send signed requests to (``webhooks``).

    Admins create it for the workspace or for one project (``project_id``): it
    carries only content of that scope, at or below ``level_rank``, and never
    content of a private audience. The secret is encrypted. After repeated
    failures it is paused (``paused_at``) with the reason, until an admin resumes it.
    """

    __tablename__ = "automation_webhooks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_automation_webhooks_level",
        ),
        # Names are told apart without regard to case, as the service checks them.
        Index(NAME_INDEX, "workspace_id", text("lower(name)"), unique=True),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    # None: content of any project of the workspace.
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(80))
    url: Mapped[str] = mapped_column(String(2048))
    secret: Mapped[str] = mapped_column(Text)
    # The most confidential level whose content it may carry.
    level_rank: Mapped[int] = mapped_column(Integer)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pause_reason: Mapped[str | None] = mapped_column(String(300))
    # The current run of failed attempts: when it started and how long it is.
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class WebhookDeliveryStatus(enum.StrEnum):
    # Waiting for its next attempt.
    PENDING = "pending"
    DELIVERED = "delivered"
    # Every attempt failed.
    FAILED = "failed"
    # Not sent: the webhook was paused or changed, or the item may no longer go out.
    DROPPED = "dropped"


class AutomationWebhookDelivery(Base):
    """A signed request a rule sends to a webhook, and how it went.

    ``payload`` is what is sent; it is cleared once the delivery is settled, so the
    log keeps the status only. ``key`` names the run, item and step it was sent
    for: a run done again records it once.
    """

    __tablename__ = "automation_webhook_deliveries"
    __table_args__ = (
        Index(None, "webhook_id", "created_at"),
        Index(
            "ix_automation_webhook_deliveries_pending",
            "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
        ),
        UniqueConstraint("key"),
    )

    webhook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_webhooks.id", ondelete="CASCADE")
    )
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="SET NULL"), index=True
    )
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memory_items.id", ondelete="SET NULL"), index=True
    )
    # The rule's definition when it was recorded: a change of the rule drops it.
    rule_revision: Mapped[int | None] = mapped_column(BigInteger)
    # The level of what it carries when it was recorded: it goes out only while the
    # webhook and the owner of the rule still reach that level.
    level_rank: Mapped[int | None] = mapped_column(Integer)
    key: Mapped[str | None] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[WebhookDeliveryStatus] = mapped_column(
        string_enum(WebhookDeliveryStatus, "status")
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The HTTP status of the last answer, when there was one.
    response_status: Mapped[int | None] = mapped_column(Integer)
    # What went wrong with the last attempt, in plain language.
    error: Mapped[str | None] = mapped_column(String(300))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AutomationModelUsage(Base):
    """The model calls of a workspace's automations on one day (UTC), dry runs included.

    Each call is reserved here before it is made, in a transaction of its own,
    so concurrent runs cannot spend the same allowance twice.
    """

    __tablename__ = "automation_model_usage"
    __table_args__ = (UniqueConstraint("workspace_id", "day"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date)
    calls: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class AutomationPreviewCount(Base):
    """Dry runs counted in a window, per key (a rule, a caller or a workspace).

    Counted apart from real runs, so that previews never delay scheduled work;
    each dry run is reserved here before it runs, in a transaction of its own.
    """

    __tablename__ = "automation_preview_counts"
    __table_args__ = (UniqueConstraint("key", "window_start"),)

    key: Mapped[str] = mapped_column(String(120))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    calls: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class AutomationRowChange(Base):
    """A row edit by a rule, available to review or undo at its original version."""

    __tablename__ = "automation_row_changes"

    row_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("database_rows.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="SET NULL")
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pages.id", ondelete="SET NULL"))
    row_version: Mapped[int]
    page_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    schema_version: Mapped[int]
    previous: Mapped[dict[str, Any]] = mapped_column(JSONB)
    proposed: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_row: Mapped[bool] = mapped_column(server_default=text("false"))
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class AutomationRowDeadline(Base):
    """A deadline runs once per row and configured date, even when a check runs again."""

    __tablename__ = "automation_row_deadlines"
    __table_args__ = (
        UniqueConstraint(
            "rule_id", "row_id", "occurrence", name="uq_automation_row_deadlines_rule_id"
        ),
    )

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE")
    )
    row_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("database_rows.id", ondelete="CASCADE"))
    occurrence: Mapped[str] = mapped_column(String(100))


class PublicationState(enum.StrEnum):
    PENDING = "pending"
    # Approved and being published; then ``published`` or ``failed``.
    APPROVED = "approved"
    PUBLISHED = "published"
    FAILED = "failed"
    REJECTED = "rejected"
    EXPIRED = "expired"
    # A later run of the rule prepared a newer draft.
    REPLACED = "replaced"
    # The rule was changed: the draft no longer is what it does.
    WITHDRAWN = "withdrawn"


class AutomationPublication(Base):
    """A digest a rule prepared, waiting for its approver before it is written or posted.

    It keeps what the run wrote and what it read: approval publishes exactly this, after
    the same checks as a run (owner, destination, every source still readable there and
    by the approver). Past ``expires_at`` it can no longer be approved.
    """

    __tablename__ = "automation_publications"
    __table_args__ = (
        Index(None, "approver_id", "state"),
        Index(None, "expires_at", postgresql_where=text("state = 'pending'")),
        # A rule has one draft waiting at most: a newer one replaces it.
        Index(
            "ix_automation_publications_pending_rule_id",
            "rule_id",
            unique=True,
            postgresql_where=text("state = 'pending'"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="CASCADE"), index=True
    )
    # The definition the draft was prepared with: a changed rule cannot publish it.
    definition_revision: Mapped[int] = mapped_column(BigInteger)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("automation_runs.id", ondelete="SET NULL")
    )
    approver_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    target: Mapped[str] = mapped_column(String(16))
    page_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(120))
    # [[text, [source ids]], ...], as the run wrote them.
    statements: Mapped[list[Any]] = mapped_column(JSONB)
    input_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    # The items the run read itself, without what they derive from (in ``input_ids``).
    read_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    provenance: Mapped[list[Any]] = mapped_column(JSONB)
    state: Mapped[PublicationState] = mapped_column(
        string_enum(PublicationState, "state"), server_default=text("'pending'")
    )
    # Since when the draft tells what changed: one replacing it starts there too.
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Why a publication failed, as a code (``publications.REASONS``).
    reason: Mapped[str | None] = mapped_column(String(32))
