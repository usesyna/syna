"""Pages: a tree inside a project, the collaborative document of each page and its revisions."""

import enum
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ColumnElement,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, query_expression

from syna.db import Base, ChangeSequence, string_enum
from syna.workspaces.models import RowPageLayout


class UndoCheckpoint(Base):
    """Short-lived sequence changes in a remembered action and its replay."""

    __tablename__ = "undo_checkpoints"
    __table_args__ = (Index(None, "actor_id", "expires_at"),)

    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Older checkpoints stored only the preceding sequence.
    previous: Mapped[dict[str, tuple[int | None, int | None] | int | None]] = mapped_column(JSONB)
    replayed: Mapped[dict[str, tuple[int | None, int | None]]] = mapped_column(JSONB)
    # What went along with a tree move ("files", "items"): its undo takes back only these.
    carried: Mapped[dict[str, list[str]] | None] = mapped_column(JSONB)


class ContentDependency(Base):
    """Inputs of one committed content write, independent of its conversation or rule."""

    __tablename__ = "content_dependencies"
    __table_args__ = (Index(None, "source_ids", postgresql_using="gin"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    target_id: Mapped[uuid.UUID] = mapped_column(index=True)
    target_kind: Mapped[str] = mapped_column(String(24))
    source_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID))
    provenance: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    element_ids: Mapped[list[str] | None] = mapped_column(ARRAY(Text))


class PageKind(enum.StrEnum):
    DOC = "doc"
    DATABASE = "database"
    WHITEBOARD = "whiteboard"
    HTML = "html"
    ROW = "row"


# Kinds whose document is a BlockNote doc: the body of a database row is one too.
DOCUMENT_KINDS = frozenset({PageKind.DOC, PageKind.ROW})
# Kinds that may have a cover above their title: a doc page and the page of a database row.
COVER_KINDS = frozenset({PageKind.DOC, PageKind.ROW})
PRIVATE_PAGE_KINDS = frozenset({PageKind.DOC, PageKind.HTML})


class VerificationState(enum.StrEnum):
    VERIFIED = "verified"
    EXPIRED = "expired"
    UNVERIFIED = "unverified"


class PageRevisionKind(enum.StrEnum):
    # Kept by the server while the page is edited.
    AUTO = "auto"
    # "Save a version", asked by a person.
    MANUAL = "manual"
    # The content right after an earlier revision was restored.
    RESTORE = "restore"


class PageRevisionAgent(enum.StrEnum):
    """Who wrote a revision for its author, when the person did not write it by hand."""

    # An agent of the person's, connected through MCP.
    MCP = "mcp"
    # The assistant of the workspace, after the person confirmed what it proposed.
    ASSISTANT = "assistant"


class ChangeWriter(enum.StrEnum):
    """What a change went through (``Page.updated_by_agent``), when not the screens of Syna."""

    MCP = PageRevisionAgent.MCP.value
    ASSISTANT = PageRevisionAgent.ASSISTANT.value
    # The person themselves, from another Syna server they linked to this one. Its revisions
    # have no agent.
    LINK = "link"


class Page(ChangeSequence, Base):
    """A node of the page tree.

    Invariants kept by ``syna.pages.service``: a page is in the project of its
    parent (also guaranteed by the foreign key) and at least as confidential
    (``level_rank >= parent.level_rank``), so whoever can open a page can open
    all its ancestors. A trigger rejects containment cycles.
    """

    # Separate from recent changes. History selects this explicitly for older data migrations.
    tree_change_seq: Mapped[int | None] = mapped_column(BigInteger, deferred=True)

    __tablename__ = "pages"
    __table_args__ = (
        # Target of the parent foreign key: a child lives in the project of its parent.
        UniqueConstraint("project_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_pages_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["project_id", "parent_id"],
            ["pages.project_id", "pages.id"],
            name="fk_pages_parent",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_pages_level",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_pages_audience",
        ),
        CheckConstraint("parent_id <> id", name="not_own_parent"),
        CheckConstraint(
            "cover_token IS NULL OR cover_attachment_id IS NULL", name="cover_one_kind"
        ),
        CheckConstraint("cover_offset BETWEEN 0 AND 100", name="cover_offset_range"),
        Index(None, "project_id", "parent_id", "position"),
        Index(
            "ix_pages_deadline_scan",
            "project_id",
            "parent_id",
            "id",
            postgresql_where=text("kind = 'row' AND trashed_at IS NULL"),
        ),
        # What tells which rows of a database a person reads, without reading the pages.
        Index(
            "ix_pages_live_rows",
            "parent_id",
            "id",
            postgresql_include=["project_id", "level_rank", "audience_id"],
            postgresql_where=text("kind = 'row' AND trashed_at IS NULL"),
        ),
        Index(None, "project_id", "change_seq"),
        Index(
            "ix_pages_project_activity",
            "project_id",
            "updated_at",
            "id",
            postgresql_where=text("trashed_at IS NULL"),
        ),
        Index(
            None,
            "verification_expires_at",
            postgresql_where=text("verification_notified_at IS NULL AND trashed_at IS NULL"),
        ),
        Index(None, "source_ids", postgresql_using="gin"),
        Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),
        Index(
            None,
            "memory_sync_requested_at",
            postgresql_where=text("memory_sync_requested_at IS NOT NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    audience_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    # Every input of a saved answer, including uncited inputs and rewritten history.
    source_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID), server_default=text("'{}'"))
    readable_parent_id: Mapped[uuid.UUID | None] = query_expression()
    parent_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[PageKind] = mapped_column(string_enum(PageKind, "kind"))
    title: Mapped[str] = mapped_column(String(255), server_default="")
    # An emoji or the name of an icon; the frontend decides how to draw it.
    icon: Mapped[str | None] = mapped_column(String(64))
    # Null follows the project default, which can in turn follow the workspace.
    full_width: Mapped[bool | None] = mapped_column()
    show_subpages: Mapped[bool | None] = mapped_column()
    # Of a row, where its page shows the properties. NULL follows its database.
    page_layout: Mapped[RowPageLayout | None] = mapped_column(
        string_enum(RowPageLayout, "page_layout", length=16)
    )
    show_backlinks: Mapped[bool | None] = mapped_column()
    # The cover of a doc page or a row (``COVER_KINDS``): an image (an attachment owned by the
    # page, which follows it into the trash, to another project, to another level and out of
    # existence) or the name of a built-in colour (``CoverToken`` in the schemas, drawn by the
    # client). Neither: no cover.
    cover_attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL")
    )
    cover_token: Mapped[str | None] = mapped_column(String(32))
    # Where an image cover sits in its frame, from the top (0) to the bottom (100).
    cover_offset: Mapped[int] = mapped_column(Integer, server_default=text("50"))
    level_rank: Mapped[int] = mapped_column(Integer)
    # Order among siblings; ties are broken by id.
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    # The Yjs document as one merged update. NULL until the first edit.
    # The content columns are loaded only when a query asks for them.
    state: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    # Derived from ``state`` on the server every time it is stored.
    content_text: Mapped[str] = mapped_column(Text, server_default="", deferred=True)
    content_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, deferred=True)
    # Incremented every time the content is stored; the HTTP content update checks it.
    version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # The known author of the last stored content change.
    content_author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Once set, it follows the page through edits, restores and copies.
    has_inserted_answer: Mapped[bool] = mapped_column(server_default=text("false"))

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    owner_assignment_id: Mapped[uuid.UUID | None] = mapped_column(deferred=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verification_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verification_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Set while an editor keeps the page locked: nobody changes its title, look or content,
    # editors and agents included, until an editor unlocks it. Deferred so that earlier data
    # migrations can still load a page.
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), deferred=True)
    locked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), deferred=True
    )

    # Last change of title, icon or content: set by the service, not on every
    # write, so that moving or reordering a page does not look like an edit.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=101
    )
    # The level at the last attributed edit, even after the page changes level.
    updated_level_rank: Mapped[int | None] = mapped_column(Integer, deferred=True)
    # The agent that made the change of ``updated_at`` for a person, null when they made it
    # by hand: its kind, token, client name and user, and the level of the page then.
    # Deferred so that earlier data migrations can still load a page.
    updated_by_agent: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )
    # The agent that created the page for a person, null when they made it by hand: as
    # ``updated_by_agent``, at the level the page had then. Kept for good, where
    # ``updated_by_agent`` follows the last edit.
    created_by_agent: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )
    # Of a page brought in from another product, who wrote it there when they have no account
    # here: {"author", "editor"}, names to show as text and nothing else. Deferred so that
    # earlier data migrations can still load a page.
    origin: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
    # Pages trashed together share the same value: the subtree is restored as one.
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set in the transaction of a content change; the job that refreshes the memory
    # mirror and the references of the page clears it (see ``syna.pages.mirror``).
    memory_sync_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who restored the page while its mirror waits to come back (the fields of a
    # ``Provenance``); cleared with the mark.
    memory_sync_writer: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )


class PageRevision(Base):
    """A past state of the document of a page. ``created_at`` is when it was kept."""

    __tablename__ = "page_revisions"
    __table_args__ = (Index(None, "page_id", "created_at"),)

    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    kind: Mapped[PageRevisionKind] = mapped_column(string_enum(PageRevisionKind, "kind"))
    label: Mapped[str | None] = mapped_column(String(120))
    # Set when the person is the author but an agent wrote it for them: null for their own hand.
    agent: Mapped[PageRevisionAgent | None] = mapped_column(string_enum(PageRevisionAgent, "agent"))
    title: Mapped[str] = mapped_column(String(255))
    state: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    # ``pages.version`` of the state: tells whether the page changed since.
    page_version: Mapped[int] = mapped_column(Integer)
    # Level of the page when the revision was kept. The revision stays at least
    # this confidential when the page is lowered later: who reads it needs both.
    level_rank: Mapped[int] = mapped_column(Integer)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    restored_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("page_revisions.id", ondelete="SET NULL")
    )
    # The author of the content change captured by the checkpoint, if known.
    content_author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The token and the client name of the agent that wrote it: one agent's writes
    # go together in the history, another token's or client's do not. Deferred, like
    # every column added since, so that earlier data migrations can still load a revision.
    agent_token_id: Mapped[uuid.UUID | None] = mapped_column(deferred=True, deferred_group="agent")
    agent_client: Mapped[str | None] = mapped_column(
        String(120), deferred=True, deferred_group="agent"
    )
    # As ``Page.origin``: {"author"}.
    origin: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)


class PageContributor(Base):
    """A person who wrote in the content of a page: every save records each of its editors,
    a collaborative one too, where the page and its checkpoints keep one author at most."""

    __tablename__ = "page_contributors"
    __table_args__ = (UniqueConstraint("page_id", "user_id"), Index(None, "user_id"))

    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The lowest level the page had when they wrote in it. That they did is known to who
    # reads that level, as for a revision: the page lowered later does not tell more.
    level_rank: Mapped[int] = mapped_column(Integer)


def written_by(
    user_id: uuid.UUID, seen: Callable[[ColumnElement[int]], ColumnElement[bool]]
) -> ColumnElement[bool]:
    """Whether the person created the page or wrote in its content: the page's own authors,
    or one of its contributors at a level ``seen`` lets the reader know of (their access and
    any ceiling of what they are given), whatever the level of the page now."""
    return or_(
        Page.created_by_id == user_id,
        Page.updated_by_id == user_id,
        Page.content_author_id == user_id,
        select(PageContributor.id)
        .where(
            PageContributor.page_id == Page.id,
            PageContributor.user_id == user_id,
            seen(PageContributor.level_rank),
        )
        .exists(),
    )


class ReferenceTarget(enum.StrEnum):
    MEMORY_ITEM = "memory_item"
    PAGE = "page"
    # A whiteboard embedded in the page as a block (see ``syna.pages.document``).
    WHITEBOARD = "whiteboard"
    # An attachment the page shows in a media block (see "Attachments" there).
    ATTACHMENT = "attachment"
    # A synced block shown in the page (see "Synced blocks" in ``syna.pages.document``).
    SYNCED_BLOCK = "synced_block"
    # The invitation of a person mentioned before joining (``syna.workspaces.invited_mentions``).
    INVITE = "invite"


class PageDateReminder(Base):
    """A person's pending reminder of a date written in a page, derived from its content."""

    __tablename__ = "page_date_reminders"
    __table_args__ = (UniqueConstraint("page_id", "user_id", "due_at"), Index(None, "due_at"))

    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PageVisit(Base):
    """That a person opened a page, how often and when last (``syna.pages.visits``)."""

    __tablename__ = "page_visits"
    __table_args__ = (UniqueConstraint("page_id", "user_id"),)

    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    visits: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PurgedTarget(Base):
    """Where a memory item, page, whiteboard or skill was, once purged: who could read it.

    Written by the database as the row goes (the ``keep_purged_target`` trigger), with no
    foreign key to it, and gone with its project. A page that still holds a reference to
    the target shows it as deleted to who could have opened it, and takes it out for anyone
    else, as it would the target itself (see ``syna.pages.references``).
    """

    __tablename__ = "purged_targets"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    level_rank: Mapped[int] = mapped_column(Integer)
    audience_id: Mapped[uuid.UUID | None] = mapped_column()


class PageReference(Base):
    """What a page cites or links to, derived from its content.

    One row per distinct target. There is deliberately no foreign key to the
    target: when a cited item is purged or a linked page is deleted, the page
    still holds the citation and shows that the target is gone. The rows of a
    page go with the page.
    """

    __tablename__ = "page_references"
    __table_args__ = (
        UniqueConstraint("page_id", "target_type", "target_id"),
        # Backlinks: who points at this target.
        Index(None, "target_type", "target_id"),
    )

    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    target_type: Mapped[ReferenceTarget] = mapped_column(
        string_enum(ReferenceTarget, "target_type")
    )
    target_id: Mapped[uuid.UUID] = mapped_column()
