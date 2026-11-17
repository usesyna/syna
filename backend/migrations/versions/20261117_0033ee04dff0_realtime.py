"""realtime: event log and live connections

Revision ID: 0033ee04dff0
Revises: b4c693b7cc6f
Create Date: 2026-11-17 01:35:28.600578

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0033ee04dff0"
down_revision: str | Sequence[str] | None = "b4c693b7cc6f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "realtime_connections",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("hub_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_realtime_connections_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_realtime_connections")),
    )
    op.create_index(
        op.f("ix_realtime_connections_hub_id"), "realtime_connections", ["hub_id"], unique=False
    )
    op.create_index(
        op.f("ix_realtime_connections_user_id"), "realtime_connections", ["user_id"], unique=False
    )
    op.create_table(
        "realtime_events",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("recipients", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("subject", sa.String(length=100), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_realtime_events_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_realtime_events")),
        sa.UniqueConstraint("seq", name=op.f("uq_realtime_events_seq")),
    )
    op.create_index(
        op.f("ix_realtime_events_created_at"), "realtime_events", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_realtime_events_subject"),
        "realtime_events",
        ["subject"],
        unique=False,
        postgresql_where=sa.text("subject IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_realtime_events_created_at"), table_name="realtime_events")
    op.drop_table("realtime_events")
    op.drop_index(op.f("ix_realtime_connections_user_id"), table_name="realtime_connections")
    op.drop_index(op.f("ix_realtime_connections_hub_id"), table_name="realtime_connections")
    op.drop_table("realtime_connections")
