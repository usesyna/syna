"""whiteboard references

The pages, databases and whiteboards a whiteboard shows as cards, derived from
its scene. Additive: a new table. Nothing to fill: no board held a card before.

Revision ID: 6c1f0a9e2b74
Revises: d838e25d95a2
Create Date: 2026-11-17 18:20:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6c1f0a9e2b74"
down_revision: str | Sequence[str] | None = "d838e25d95a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "whiteboard_references",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("whiteboard_id", sa.Uuid(), nullable=False),
        sa.Column(
            "target_type",
            sa.Enum(
                "memory_item",
                "page",
                "whiteboard",
                name="target_type",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["whiteboard_id"],
            ["whiteboards.id"],
            name=op.f("fk_whiteboard_references_whiteboard_id_whiteboards"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_whiteboard_references")),
        sa.UniqueConstraint(
            "whiteboard_id",
            "target_type",
            "target_id",
            name=op.f("uq_whiteboard_references_whiteboard_id_target_type_target_id"),
        ),
    )
    op.create_index(
        op.f("ix_whiteboard_references_target_type_target_id"),
        "whiteboard_references",
        ["target_type", "target_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_whiteboard_references_target_type_target_id"),
        table_name="whiteboard_references",
    )
    op.drop_table("whiteboard_references")
