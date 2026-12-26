"""Items of large imports that wait for someone to have a rule work on them.

Revision ID: f07b2d8e3a71
Revises: e94a1c7d2f60
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f07b2d8e3a71"
down_revision: str | Sequence[str] | None = "e94a1c7d2f60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "automation_held_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_automation_held_items_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["automation_rules.id"],
            name=op.f("fk_automation_held_items_rule_id_automation_rules"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_held_items")),
        sa.UniqueConstraint(
            "rule_id", "item_id", name=op.f("uq_automation_held_items_rule_id_item_id")
        ),
    )
    op.create_index("ix_automation_held_items_item_id", "automation_held_items", ["item_id"])


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_table("automation_held_items")
