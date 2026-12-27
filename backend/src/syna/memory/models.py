"""The unified memory: items, the evidence of facts and reports."""

import enum
import uuid
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, NamedTuple

from pydantic_core import to_json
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
    Uuid,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.auth.models import PersonName
from syna.db import Base, ChangeSequence, UpdatedAtMixin, string_enum


class MemoryKind(enum.StrEnum):
    SOURCE = "source"
    FACT = "fact"
    PAGE = "page"


class FactOrigin(enum.StrEnum):
    # Extracted by a model or written by an agent: labelled until a human verifies it.
    AUTO = "auto"
    MANUAL = "manual"


class ReviewStatus(enum.StrEnum):
    APPROVED = "approved"
    PENDING = "pending"
    REJECTED = "rejected"


class TrashReason(enum.StrEnum):
    USER = "user"
    # Deleted in the source, or not seen by a full sync: seeing it again restores it.
    SOURCE = "source"


class ReportReason(enum.StrEnum):
    WRONG = "wrong"
    OUTDATED = "outdated"


class ReportStatus(enum.StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class MemoryItem(ChangeSequence, UpdatedAtMixin, Base):
    """One entry of the memory.

    ``workspace_id`` is repeated next to ``project_id`` so the database
    guarantees that an item, its project, its workspace and its level never
    disagree. ``created_at`` and ``updated_at`` are the row's; the timestamps of
    the source are ``source_created_at`` and ``source_updated_at``.
    """

    __tablename__ = "memory_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_memory_items_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_memory_items_level",
        ),
        # No ON DELETE action: an audience cannot go away and leave its content public.
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_memory_items_audience",
        ),
        # Target of the composite foreign keys that keep parents, evidence and
        # facts inside one project.
        UniqueConstraint("project_id", "id"),
        ForeignKeyConstraint(
            ["project_id", "parent_id"],
            ["memory_items.project_id", "memory_items.id"],
            name="fk_memory_items_parent",
            ondelete="SET NULL (parent_id)",
        ),
        # Connector upserts: one item per external id of a connection.
        UniqueConstraint("connection_id", "external_id"),
        # Ingest API: one item per external id, project and writer.
        Index(
            "uq_memory_items_ingest_external_id",
            "project_id",
            "source_type",
            "created_by_user_id",
            "external_id",
            unique=True,
            postgresql_where=text("connection_id IS NULL AND kind = 'source'"),
        ),
        # Page mirrors: one per page, whose id is the external id.
        Index(
            "uq_memory_items_page_external_id",
            "external_id",
            unique=True,
            postgresql_where=text("kind = 'page'"),
        ),
        CheckConstraint(
            "(kind = 'fact') = (origin IS NOT NULL) "
            "AND (kind = 'fact') = (review_status IS NOT NULL)",
            name="fact_fields",
        ),
        CheckConstraint("(trashed_at IS NULL) = (trash_reason IS NULL)", name="trash_fields"),
        Index(None, "project_id", "occurred_at", "id"),
        Index(None, "project_id", "change_seq"),
        Index(
            "ix_memory_items_project_activity",
            "project_id",
            "verified_at",
            "id",
            postgresql_where=text("verified AND trashed_at IS NULL"),
        ),
        Index(None, "parent_id"),
        # Children that arrived before their parent.
        Index(
            "ix_memory_items_unresolved_parent",
            "connection_id",
            "parent_external_id",
            postgresql_where=text("parent_id IS NULL AND parent_external_id IS NOT NULL"),
        ),
        Index(
            "ix_memory_items_trashed_at",
            "trashed_at",
            postgresql_where=text("trashed_at IS NOT NULL"),
        ),
        Index(
            "ix_memory_items_audience_id",
            "audience_id",
            postgresql_where=text("audience_id IS NOT NULL"),
        ),
        Index(
            "ix_memory_items_pending_review",
            "project_id",
            postgresql_where=text("review_status = 'pending'"),
        ),
    )

    kind: Mapped[MemoryKind] = mapped_column(string_enum(MemoryKind, "kind"))
    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    level_rank: Mapped[int] = mapped_column(Integer)
    # Set for content of a private channel or a direct conversation: only the
    # members of the audience read it (see syna.permissions.audience_visible).
    audience_id: Mapped[uuid.UUID | None] = mapped_column()

    # Where it comes from: a connector key (github, jira, webhook), or ingest,
    # manual, mcp, automation, page.
    source_type: Mapped[str] = mapped_column(String(32))
    # No foreign key yet: the connections table belongs to a later change.
    connection_id: Mapped[uuid.UUID | None] = mapped_column()
    external_id: Mapped[str | None] = mapped_column(String(512))
    url: Mapped[str | None] = mapped_column(String(2048))
    item_type: Mapped[str] = mapped_column(String(64))

    title: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, server_default="")
    body_format: Mapped[str] = mapped_column(String(16), server_default="markdown")
    summary: Mapped[str | None] = mapped_column(Text)
    author_name: Mapped[str | None] = mapped_column(PersonName(255))
    author_external_id: Mapped[str | None] = mapped_column(String(255))
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    labels: Mapped[list[str]] = mapped_column(ARRAY(String(120)), server_default=text("'{}'"))
    # Label -> who put it there: ``{"user_id": ...}`` or ``{"rule_id": ...}``. Labels that came
    # with the source, or from before this was recorded, have no entry.
    label_origins: Mapped[dict[str, dict[str, str]]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    # ``metadata`` is reserved on declarative classes, hence the attribute name.
    meta: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )

    # When it happened in the source: what lists sort and filter by.
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    source_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str] = mapped_column(String(64))
    # Last time a sync or a webhook emitted the item: what a sweep compares.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    parent_id: Mapped[uuid.UUID | None] = mapped_column()
    # Kept so that a parent arriving after its children can adopt them.
    parent_external_id: Mapped[str | None] = mapped_column(String(512))

    # Who wrote the row into the memory, as opposed to the author in the source.
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Kept after the token is revoked, like the audit log does.
    created_by_token_id: Mapped[uuid.UUID | None] = mapped_column()
    client_name: Mapped[str | None] = mapped_column(String(120))

    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trash_reason: Mapped[TrashReason | None] = mapped_column(
        string_enum(TrashReason, "trash_reason")
    )

    # A null actor kind leaves only the original creation attributable.
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), deferred=True
    )
    updated_by_is_agent: Mapped[bool | None] = mapped_column(Boolean, deferred=True)
    updated_by_client: Mapped[str | None] = mapped_column(String(120), deferred=True)

    # Facts only.
    origin: Mapped[FactOrigin | None] = mapped_column(string_enum(FactOrigin, "origin"))
    # Title and body edits record their writer separately from the original creator, and so
    # does each writer of the evidence (``evidence:<user>:<token>``, with when they last
    # changed it).
    fact_text_authors: Mapped[dict[str, dict[str, str]]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    review_status: Mapped[ReviewStatus | None] = mapped_column(
        string_enum(ReviewStatus, "review_status")
    )
    verified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The evidence changed or must be confirmed again.
    evidence_changed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    evidence_needs_confirmation: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Some evidence was purged: set on the manual and verified facts that outlive it.
    evidence_lost: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    # Summaries (a fact or the mirror of a page): someone, a person or an agent, says it must
    # be written again. A signal, never a verification: rewriting the summary or a person
    # confirming it clears it (``syna.memory.derivations``). Deferred, like every column
    # added later, so that earlier data migrations can still load an item.
    redo_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), deferred=True, deferred_group="summary"
    )
    redo_requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), deferred=True, deferred_group="summary"
    )
    redo_requested_by_agent: Mapped[bool | None] = mapped_column(
        Boolean, deferred=True, deferred_group="summary"
    )
    redo_note: Mapped[str | None] = mapped_column(Text, deferred=True, deferred_group="summary")
    # A source changed after the summary was written, and its link was removed since: the
    # summary stays possibly stale until it is rewritten or a person confirms it.
    stale_since: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), deferred=True, deferred_group="summary"
    )
    # When the text of a summary was last written (a fact's body, the text of a page): a
    # source linked later that changed after it makes the summary possibly stale. Null on
    # what was written before it was kept.
    written_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), deferred=True, deferred_group="summary"
    )
    # When the content of the item last changed (its content hash): a summary linked to it
    # afterwards is possibly stale if it changed after the summary was written. On what was
    # kept before it: its last update then.
    content_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        deferred=True,
        deferred_group="summary",
    )
    # The content hash of the text the ``summary`` of an automation was written from. Null when
    # that is not known.
    summary_of: Mapped[str | None] = mapped_column(
        String(64), deferred=True, deferred_group="summary"
    )
    # On the mirror of a page: the mark of a stored change (``Page.memory_sync_requested_at``)
    # it took in last. A page marked otherwise has text its mirror does not show yet.
    synced_mark_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), deferred=True, deferred_group="summary"
    )
    # On a fact: private evidence was removed from it while its text stayed. It keeps the
    # audience it took from that evidence, whatever happens to what it still names, until
    # its text is written again.
    audience_held: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), deferred=True, deferred_group="summary"
    )

    @property
    def review_revision(self) -> str | None:
        if self.kind is MemoryKind.FACT:
            reviewed: list[object] = [self.title, self.body]
            if evidence := sorted(
                (writer, author)
                for writer, author in (self.fact_text_authors or {}).items()
                if writer.startswith("evidence:")
            ):
                # A change of its evidence is a new version of the fact to review.
                reviewed.append(evidence)
            return sha256(to_json(reviewed)).hexdigest()
        return None


@event.listens_for(MemoryItem.content_hash, "set")
def _content_changed(target: MemoryItem, value: object, oldvalue: object, _: object) -> None:
    """Keep when the content of an item last changed (``content_changed_at``): a summary
    linked to it later is possibly stale only if it changed after the summary was written,
    whatever else of it changed since (a verification, a label)."""
    if value != oldvalue:
        target.content_changed_at = datetime.now(UTC)


class MemoryItemInputs(Base):
    """Upstream inputs of a materialized page mirror or fact."""

    __tablename__ = "memory_item_inputs"
    id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), primary_key=True
    )
    input_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    unknown: Mapped[bool] = mapped_column(server_default=text("false"))


class FactEvidence(Base):
    """A fact was derived from a source or page item.

    ``project_id`` belongs to both foreign keys: evidence of another project
    cannot be stored.
    """

    __tablename__ = "memory_fact_evidence"
    __table_args__ = (
        UniqueConstraint("fact_id", "source_id"),
        ForeignKeyConstraint(
            ["project_id", "fact_id"],
            ["memory_items.project_id", "memory_items.id"],
            name="fk_memory_fact_evidence_fact",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["project_id", "source_id"],
            ["memory_items.project_id", "memory_items.id"],
            name="fk_memory_fact_evidence_source",
            ondelete="CASCADE",
        ),
        CheckConstraint("fact_id <> source_id", name="not_itself"),
        Index(None, "source_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column()
    fact_id: Mapped[uuid.UUID] = mapped_column()
    source_id: Mapped[uuid.UUID] = mapped_column()
    # Content hash of the evidence when the fact was derived, or last verified.
    content_hash: Mapped[str] = mapped_column(String(64))


class MemoryDerivation(Base):
    """The mirror of a page was written from another item: what it summarises.

    A fact's sources are its evidence (:class:`FactEvidence`); this link carries no access
    rule. It is shown only to who can read both sides, and the pinned hash tells when the
    source changed after the summary was written (it is then possibly stale).
    """

    __tablename__ = "memory_derivations"
    __table_args__ = (
        UniqueConstraint("item_id", "source_id"),
        CheckConstraint("item_id <> source_id", name="not_itself"),
        Index(None, "source_id"),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_items.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_items.id", ondelete="CASCADE"))
    # Content hash of the source when the link was made or the summary last rewritten.
    content_hash: Mapped[str] = mapped_column(String(64))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by_agent: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class MemoryReport(Base):
    """A reader says an item is wrong or outdated; editors see it in the review inbox."""

    __tablename__ = "memory_reports"

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), index=True
    )
    reporter_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reason: Mapped[ReportReason] = mapped_column(string_enum(ReportReason, "reason"))
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[ReportStatus] = mapped_column(
        string_enum(ReportStatus, "status"), server_default=ReportStatus.OPEN.value
    )
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# The ``source_type`` of the mirror of a whiteboard (``syna.whiteboards``). An item of kind
# ``page`` with any other source type mirrors a page.
WHITEBOARD_SOURCE_TYPE = "whiteboard"


class Mirrored(NamedTuple):
    """What an item of kind ``page`` mirrors: at most one of the two is set."""

    page_id: uuid.UUID | None = None
    whiteboard_id: uuid.UUID | None = None


def mirrored(item: Any) -> Mirrored:
    """The page or the whiteboard a memory item mirrors, for whoever describes the item.

    ``item`` is a `MemoryItem` or a row with its ``kind``, ``external_id`` and
    ``source_type``. The one place that tells the two apart: a whiteboard is not
    a page, and its id opens nothing as a ``page_id``.
    """
    if item is None or item.kind is not MemoryKind.PAGE or item.external_id is None:
        return Mirrored()
    try:
        target = uuid.UUID(item.external_id)
    except ValueError:
        return Mirrored()
    if item.source_type == WHITEBOARD_SOURCE_TYPE:
        return Mirrored(whiteboard_id=target)
    return Mirrored(page_id=target)
