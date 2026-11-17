"""automation outbound writes

Revision ID: c42e7b9a1d63
Revises: 8a1d5c7e2f90
Create Date: 2026-11-17 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c42e7b9a1d63"
down_revision: str | Sequence[str] | None = "8a1d5c7e2f90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automation_outbound_writes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=True),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name=op.f("fk_automation_outbound_writes_connection_id_connections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["automation_rules.id"],
            name=op.f("fk_automation_outbound_writes_rule_id_automation_rules"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_automation_outbound_writes_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_outbound_writes")),
    )
    op.create_index(
        op.f("ix_automation_outbound_writes_connection_id_url"),
        "automation_outbound_writes",
        ["connection_id", "url"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_automation_outbound_writes_connection_id_url"),
        table_name="automation_outbound_writes",
    )
    op.drop_table("automation_outbound_writes")
