"""Tables of the agents of a workspace and of their runs."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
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

from syna.db import Base, UpdatedAtMixin


class Agent(UpdatedAtMixin, Base):
    """An agent of a workspace, set up by who may (``Action.CREATE_AGENTS``).

    Its name, picture and description are those of its bot (``bots``), whose account
    (``user_id``) signs what it posts. What it reaches is what ``sponsor_id``, who
    last changed it, reaches at each run, within the limits below.
    """

    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint("monthly_budget_usd > 0", name="monthly_budget"),
        CheckConstraint("max_actions >= 0", name="max_actions"),
        CheckConstraint("model IN ('chat', 'fast')", name="model"),
        Index(None, "workspace_id"),
        Index("ix_agents_due", "next_run_at", postgresql_where=text("next_run_at IS NOT NULL")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    bot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bots.id", ondelete="CASCADE"), unique=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    sponsor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The ready example it was made from, if any.
    template: Mapped[str | None] = mapped_column(String(32))
    # Of its fixed texts (``syna.agents.words``): the language of who made it.
    language: Mapped[str] = mapped_column(String(8), server_default="en")
    instructions: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    read_project_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    # Where it writes by itself, among those it reads: elsewhere it only proposes.
    write_project_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    max_level_rank: Mapped[int] = mapped_column(Integer)
    # Names of ``syna.agents.schemas.Ability``.
    abilities: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    # What starts it, on top of who manages it by hand (``syna.agents.schemas``).
    schedule: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    event: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    on_mention: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The slot of the workspace's models it works with (``syna.llm``).
    model: Mapped[str] = mapped_column(String(16), server_default="chat")
    monthly_budget_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    max_actions: Mapped[int] = mapped_column(Integer)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Why it stopped starting by itself (``syna.agents.schemas.PauseReason``).
    pause_reason: Mapped[str | None] = mapped_column(String(32))


class AgentRun(Base):
    """One run of an agent: why it started, what it read and changed, and what it cost.

    ``token_id`` is the credential the run works with, made for it and deleted when it ends:
    deleting it stops the run at once, a write in progress included.
    """

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'limited', 'stopped', 'failed')",
            name="status",
        ),
        CheckConstraint("trigger IN ('manual', 'schedule', 'event', 'mention')", name="trigger"),
        Index(None, "agent_id", "created_at"),
        Index(None, "workspace_id", "created_at"),
        Index(None, "token_id"),
        # One run at a time for each agent.
        Index(
            "uq_agent_runs_running",
            "agent_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        # The runs that read an item, found when the item is purged.
        Index(
            None,
            "provenance",
            postgresql_using="gin",
            postgresql_ops={"provenance": "jsonb_path_ops"},
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    trigger: Mapped[str] = mapped_column(String(16))
    # Ids of what started it: a page or row, a message or comment with its thread.
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    # Who started it by hand or mentioned the agent.
    asked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("personal_access_tokens.id", ondelete="SET NULL")
    )
    # The conversation of Ask of the person behind it where what it proposed waits.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column()
    # The projects it worked in, resolved when it started.
    project_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'::uuid[]")
    )
    # Everything it read and wrote in, as in ``AskTurn.provenance``: who may open the run
    # reads all of it.
    provenance: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    # The account of the run in the agent's words, and the sources it cites by number.
    answer: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    verification: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Why it did not finish (``syna.agents.schemas.RunReason``).
    reason: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(128))
    model_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    # The changes it made, as ``AgentRunChange.counted`` counts them.
    actions: Mapped[int] = mapped_column(Integer, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(14, 8), server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentSpending(Base):
    """What the calls of an agent to the model cost in a month (UTC), those going on counted
    at the most they can cost. A run may begin in one month and call in the next: each call
    counts in its own."""

    __tablename__ = "agent_spending"
    __table_args__ = (UniqueConstraint("agent_id", "month"),)

    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    # The first day of the month.
    month: Mapped[date] = mapped_column(Date)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(14, 8), server_default="0")


class AgentPersonSpending(Base):
    """What the agents of one person cost together in a month, counted as ``AgentSpending``. It
    outlives the agents: removing one does not give its money back."""

    __tablename__ = "agent_person_spending"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", "month"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    month: Mapped[date] = mapped_column(Date)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(14, 8), server_default="0")


class AgentRunChange(Base):
    """One change of a run, written in the transaction of the change itself: whatever happens
    to the run after, what it did is known and can be undone.

    ``data`` is what undoing it needs (``syna.agents.writing``): what was there before, and
    the versions the change left.
    """

    __tablename__ = "agent_run_changes"
    __table_args__ = (
        UniqueConstraint("run_id", "position"),
        # The changes of an item, found when the item is purged.
        Index(None, "data", postgresql_using="gin", postgresql_ops={"data": "jsonb_path_ops"}),
    )

    # A foreign key locks only the key of the run: who stops it meanwhile does not wait.
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # How many of the changes a run may make it takes; none for an answer to who asked.
    counted: Mapped[int] = mapped_column(Integer)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
