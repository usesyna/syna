"""Keep the pairs of facts that disagree and how a reviewer resolved them.

The project and who may read a pair come from its two facts at query time. A pair
holds the revision of each text it compared: an edited fact is compared again. The
same texts are open once at most; a decision that set a fact aside opens them again
once both are approved again.

Revision ID: af30db59cb64
Revises: 7c2e19b4d05a
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "af30db59cb64"
down_revision: str | Sequence[str] | None = "7c2e19b4d05a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_fact_contradictions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("first_id", sa.Uuid(), nullable=False),
        sa.Column("second_id", sa.Uuid(), nullable=False),
        sa.Column("first_revision", sa.String(length=64), nullable=False),
        sa.Column("second_revision", sa.String(length=64), nullable=False),
        sa.Column(
            "relation",
            sa.Enum(
                "contradict",
                "update",
                "duplicate",
                name="relation",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "resolved",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            server_default="open",
            nullable=False,
        ),
        sa.Column(
            "resolution",
            sa.Enum(
                "keep",
                "supersede",
                "both",
                "merge",
                name="resolution",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("winner_id", sa.Uuid(), nullable=True),
        sa.Column("effective_on", sa.Date(), nullable=True),
        sa.Column("first_context", sa.Text(), nullable=True),
        sa.Column("second_context", sa.Text(), nullable=True),
        sa.Column("merged_id", sa.Uuid(), nullable=True),
        sa.Column("decided_by_id", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'resolved') = (resolution IS NOT NULL)",
            name=op.f("ck_memory_fact_contradictions_resolved"),
        ),
        sa.CheckConstraint(
            "first_id < second_id", name=op.f("ck_memory_fact_contradictions_ordered")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_memory_fact_contradictions_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["first_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_fact_contradictions_first_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["merged_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_fact_contradictions_merged_id_memory_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["second_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_fact_contradictions_second_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["winner_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_fact_contradictions_winner_id_memory_items"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_fact_contradictions")),
    )
    op.create_index(
        "uq_memory_fact_contradictions_open",
        "memory_fact_contradictions",
        ["first_id", "second_id", "first_revision", "second_revision"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        op.f("ix_memory_fact_contradictions_first_id_second_id"),
        "memory_fact_contradictions",
        ["first_id", "second_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_memory_fact_contradictions_second_id"),
        "memory_fact_contradictions",
        ["second_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_memory_fact_contradictions_second_id"), table_name="memory_fact_contradictions"
    )
    op.drop_index(
        op.f("ix_memory_fact_contradictions_first_id_second_id"),
        table_name="memory_fact_contradictions",
    )
    op.drop_index(
        "uq_memory_fact_contradictions_open",
        table_name="memory_fact_contradictions",
        postgresql_where=sa.text("status = 'open'"),
    )
    op.drop_table("memory_fact_contradictions")
