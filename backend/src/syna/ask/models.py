"""Saved conversations, the questions Ask Syna could not answer and the askers' preferences."""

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
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class AskConversation(UpdatedAtMixin, Base):
    """A conversation of one person with Ask Syna, private to them.

    The scope is fixed when the conversation starts: one project, one
    workspace, or every workspace of the asker (both null).
    """

    __tablename__ = "ask_conversations"
    __table_args__ = (Index(None, "user_id", "updated_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE")
    )


class AskTurn(Base):
    """A question and how it was answered.

    ``sources`` keeps, for each source shown with the answer, its number, item,
    chunk and the excerpt used; everything else about the item is read again,
    through the access scope, whenever the turn is shown. ``item_ids`` are all
    the items the answer depended on: the answer text is shown only while the
    asker can still read every one of them. In agent mode a source may be a page,
    a whiteboard or a conversation a tool read (``kind``, no chunk), and ``item_ids``
    holds every content row the model was given.
    """

    __tablename__ = "ask_turns"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('answered', 'not_covered', 'sources_only', 'no_model', "
            "'provider_error', 'people')",
            name="outcome",
        ),
        CheckConstraint("mode IN ('answer', 'sources_only', 'agent')", name="mode"),
        CheckConstraint("feedback IN ('up', 'down')", name="feedback"),
        Index(None, "conversation_id", "created_at"),
        # The turns that depend on an item, found when the item is purged.
        Index(None, "item_ids", postgresql_using="gin"),
        Index(
            None, "sources", postgresql_using="gin", postgresql_ops={"sources": "jsonb_path_ops"}
        ),
        Index(
            None,
            "provenance",
            postgresql_using="gin",
            postgresql_ops={"provenance": "jsonb_path_ops"},
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ask_conversations.id", ondelete="CASCADE")
    )
    question: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str] = mapped_column(String(16))
    answer: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    item_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    # Legacy derived roots whose original upstream inputs could not be reconstructed.
    unknown_input_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    # The workspace whose model wrote the answer, and the highest level it was given.
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL")
    )
    level_rank: Mapped[int | None] = mapped_column(Integer)
    ceiling_limited: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    workspaces_left_out: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    retryable: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    model: Mapped[str | None] = mapped_column(String(128))
    feedback: Mapped[str | None] = mapped_column(String(8))
    feedback_reason: Mapped[str | None] = mapped_column(Text)
    # What was searched: the question, or a follow-up made standalone.
    query: Mapped[str | None] = mapped_column(Text)
    # Whether the question was counted in the knowledge health feed (nothing points to the entry).
    logged_unanswered: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The asker stopped the answer: ``answer`` is what had been written so far.
    stopped: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Agent mode: the tools the assistant called, in order. Each step keeps the tool, a
    # short summary of its arguments, an outcome code and the content rows it gave the
    # model (``{"kind", "id"}``), never what they contain.
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    # Where every content row the answer depends on was when it was read: its level, the
    # private audience it was restricted to and whether its project was private
    # (``syna.ask.provenance.Provenance.dump``). What is made of the answer later goes
    # nowhere more people read than could then. Null for a turn saved before it was kept.
    # For an external person, also the people a row named (``databases.rows.with_people``).
    provenance: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))


class AskUnanswered(Base):
    """A question of the knowledge health feed, deduplicated by its normalised text.

    Nothing here identifies who asked: no user column, and times are kept to
    the hour (``created_at`` included) so that they cannot be matched with a
    person's activity.
    """

    __tablename__ = "ask_unanswered"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_ask_unanswered_project",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "workspace_id", "project_id", "kind", "normalized", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint("kind IN ('not_covered', 'answered_badly')", name="kind"),
        CheckConstraint("status IN ('open', 'dismissed', 'addressed')", name="status"),
        Index(None, "workspace_id", "status", "last_asked_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # Set when the question was asked in one project.
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(String(16))
    question: Mapped[str] = mapped_column(Text)
    normalized: Mapped[str] = mapped_column(String(500))
    count: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    first_asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The latest reason given with a down-vote.
    last_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default=text("'open'"))
    # The page that now answers it.
    page_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pages.id", ondelete="SET NULL"))
    # What an answer voted down relied on: only people who can read all of it see the
    # entry. Its highest level, its projects and its private audiences ...
    level_rank: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    project_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    audience_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    # ... or, when that could not be established, workspace owners and admins only.
    admins_only: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class AskPreference(UpdatedAtMixin, Base):
    __tablename__ = "ask_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    # Whether the questions this person's answers could not cover feed knowledge health.
    log_questions: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    intro_seen: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class WhoKnowsPreference(UpdatedAtMixin, Base):
    """What a person chose about being suggested to colleagues (``syna.ask.who``).

    Kept when they leave the workspace: someone added back stays as they chose.
    """

    __tablename__ = "who_knows_preferences"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    suggested: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # What to ask them about, in their own words.
    ask_about: Mapped[str] = mapped_column(Text, server_default=text("''"))


class AskProposal(Base):
    """A write the assistant proposed in an agent turn: nothing is written until the
    person who asked confirms it (``syna.ask.proposals``).

    ``arguments`` are those the tool will be called with, the level floor applied and
    the person's edits included; ``preview`` is what the person was shown (where it
    goes, at which level, who will read it); ``provenance`` is what the turn had read
    (``Provenance.dump``), checked again at confirmation. ``turn_id`` is the id the turn
    is saved with when it ends: a proposal is stored, and may be confirmed, before that.
    """

    __tablename__ = "ask_proposals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'applying', 'applied', 'discarded', 'expired', 'stale', "
            "'failed')",
            name="status",
        ),
        Index(None, "conversation_id", "created_at"),
        Index(None, "turn_id"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ask_conversations.id", ondelete="CASCADE")
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    tool: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    preview: Mapped[dict[str, Any]] = mapped_column(JSONB)
    provenance: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # The highest level the turn had read in the workspace: what it writes takes at least it.
    level_floor: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), server_default=text("'pending'"))
    # Applied: the ids, link and version of what was written; failed: the refusal's code.
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
