"""Agents of a workspace and their runs.

Revision ID: a9e0c4d17b52
Revises: d4b8f1a6c273
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a9e0c4d17b52"
down_revision: str | Sequence[str] | None = "d4b8f1a6c273"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "bots",
        sa.Column("was_agent", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    jsonb = postgresql.JSONB(astext_type=sa.Text())
    now = sa.text("now()")
    ids = postgresql.ARRAY(sa.Uuid())
    op.create_table(
        "agents",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("bot_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("sponsor_id", sa.Uuid(), nullable=True),
        sa.Column("template", sa.String(length=32), nullable=True),
        sa.Column("language", sa.String(length=8), server_default="en", nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("read_project_ids", ids, nullable=False),
        sa.Column("write_project_ids", ids, server_default=sa.text("'{}'::uuid[]"), nullable=False),
        sa.Column("max_level_rank", sa.Integer(), nullable=False),
        sa.Column("abilities", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("schedule", jsonb, nullable=True),
        sa.Column("event", jsonb, nullable=True),
        sa.Column("on_mention", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("monthly_budget_usd", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("max_actions", sa.Integer(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pause_reason", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.CheckConstraint("max_actions >= 0", name=op.f("ck_agents_max_actions")),
        sa.CheckConstraint("monthly_budget_usd > 0", name=op.f("ck_agents_monthly_budget")),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_agents_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["sponsor_id"],
            ["users.id"],
            name=op.f("fk_agents_sponsor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_agents_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_agents_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agents")),
        sa.UniqueConstraint("bot_id", name=op.f("uq_agents_bot_id")),
        sa.UniqueConstraint("user_id", name=op.f("uq_agents_user_id")),
    )
    op.create_index(op.f("ix_agents_workspace_id"), "agents", ["workspace_id"])
    op.create_index(
        "ix_agents_due",
        "agents",
        ["next_run_at"],
        postgresql_where=sa.text("next_run_at IS NOT NULL"),
    )
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("source", jsonb, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("asked_by_id", sa.Uuid(), nullable=True),
        sa.Column("token_id", sa.Uuid(), nullable=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("project_ids", ids, server_default=sa.text("'{}'::uuid[]"), nullable=False),
        sa.Column("provenance", jsonb, server_default=sa.text("'[]'"), nullable=False),
        sa.Column("steps", jsonb, server_default=sa.text("'[]'"), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("sources", jsonb, server_default=sa.text("'[]'"), nullable=False),
        sa.Column("verification", jsonb, nullable=True),
        sa.Column("reason", sa.String(length=32), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("model_calls", sa.Integer(), server_default="0", nullable=False),
        sa.Column("actions", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "cost_usd", sa.Numeric(precision=14, scale=8), server_default="0", nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'limited', 'stopped', 'failed')",
            name=op.f("ck_agent_runs_status"),
        ),
        sa.CheckConstraint(
            "trigger IN ('manual', 'schedule', 'event', 'mention')",
            name=op.f("ck_agent_runs_trigger"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_agent_runs_agent_id_agents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asked_by_id"],
            ["users.id"],
            name=op.f("fk_agent_runs_asked_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["token_id"],
            ["personal_access_tokens.id"],
            name=op.f("fk_agent_runs_token_id_personal_access_tokens"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_agent_runs_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_runs")),
    )
    op.create_index(
        op.f("ix_agent_runs_agent_id_created_at"), "agent_runs", ["agent_id", "created_at"]
    )
    op.create_index(
        op.f("ix_agent_runs_workspace_id_created_at"), "agent_runs", ["workspace_id", "created_at"]
    )
    op.create_index(op.f("ix_agent_runs_token_id"), "agent_runs", ["token_id"])
    op.create_index(
        op.f("ix_agent_runs_provenance"),
        "agent_runs",
        ["provenance"],
        postgresql_using="gin",
        postgresql_ops={"provenance": "jsonb_path_ops"},
    )
    op.create_index(
        "uq_agent_runs_running",
        "agent_runs",
        ["agent_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "agent_spending",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column(
            "cost_usd", sa.Numeric(precision=14, scale=8), server_default="0", nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_agent_spending_agent_id_agents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_spending")),
        sa.UniqueConstraint("agent_id", "month", name=op.f("uq_agent_spending_agent_id_month")),
    )
    op.create_table(
        "agent_run_changes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("data", jsonb, nullable=False),
        sa.Column("counted", sa.Integer(), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["agent_runs.id"],
            name=op.f("fk_agent_run_changes_run_id_agent_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_run_changes")),
        sa.UniqueConstraint(
            "run_id", "position", name=op.f("uq_agent_run_changes_run_id_position")
        ),
    )
    op.create_index(
        op.f("ix_agent_run_changes_data"),
        "agent_run_changes",
        ["data"],
        postgresql_using="gin",
        postgresql_ops={"data": "jsonb_path_ops"},
    )


def downgrade() -> None:
    # Older code withdraws nothing of a kind it does not know, so each becomes one it does,
    # which takes away as much or more: the values of a row the whole row, a comment what it
    # is on.
    op.execute(
        "UPDATE content_dependencies SET target_kind = 'page_blocks' "
        "WHERE target_kind = 'page_blocks_past'"
    )
    op.execute(
        "UPDATE content_dependencies SET target_kind = 'page', element_ids = NULL "
        "WHERE target_kind IN ('page_values', 'page_values_past')"
    )
    op.execute(
        "UPDATE content_dependencies d SET target_kind = t.target_type, target_id = t.target_id, "
        "source_ids = array_remove(d.source_ids, t.target_id), element_ids = NULL "
        "FROM comments c JOIN comment_threads t ON t.id = c.thread_id "
        "WHERE d.target_kind = 'comment' AND c.id = d.target_id"
    )
    # What is left is about a comment that is gone, or says nothing any more.
    op.execute(
        "DELETE FROM content_dependencies WHERE target_kind = 'comment' OR source_ids = '{}'"
    )
    op.drop_column("bots", "was_agent")
    op.drop_table("agent_run_changes")
    op.drop_table("agent_spending")
    op.drop_table("agent_runs")
    op.drop_table("agents")
