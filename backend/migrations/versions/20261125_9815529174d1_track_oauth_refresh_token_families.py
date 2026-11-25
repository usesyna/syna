"""Track the refresh tokens of an OAuth grant as one family, to detect any spent one.

Revision ID: 9815529174d1
Revises: 49e3deab859d
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9815529174d1"
down_revision: str | Sequence[str] | None = "49e3deab859d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "oauth_spent_refresh_tokens",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("grant_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["grant_id"],
            ["oauth_grants.id"],
            name=op.f("fk_oauth_spent_refresh_tokens_grant_id_oauth_grants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oauth_spent_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_oauth_spent_refresh_tokens_token_hash")),
    )
    op.create_index(
        op.f("ix_oauth_spent_refresh_tokens_grant_id"),
        "oauth_spent_refresh_tokens",
        ["grant_id"],
        unique=False,
    )
    # A grant made before has no family to recognise its spent tokens by: it ends, and its
    # client connects again.
    op.execute("DELETE FROM personal_access_tokens WHERE id IN (SELECT token_id FROM oauth_grants)")
    op.add_column("oauth_grants", sa.Column("family_hash", sa.String(length=64), nullable=False))
    op.drop_index(op.f("ix_oauth_grants_previous_refresh_hash"), table_name="oauth_grants")
    op.create_unique_constraint(
        op.f("uq_oauth_grants_family_hash"), "oauth_grants", ["family_hash"]
    )
    op.drop_column("oauth_grants", "previous_refresh_hash")
    op.drop_column("oauth_grants", "rotated_at")


def downgrade() -> None:
    op.add_column(
        "oauth_grants",
        sa.Column(
            "rotated_at", postgresql.TIMESTAMP(timezone=True), autoincrement=False, nullable=True
        ),
    )
    op.add_column(
        "oauth_grants",
        sa.Column(
            "previous_refresh_hash", sa.VARCHAR(length=64), autoincrement=False, nullable=True
        ),
    )
    op.drop_constraint(op.f("uq_oauth_grants_family_hash"), "oauth_grants", type_="unique")
    op.create_index(
        op.f("ix_oauth_grants_previous_refresh_hash"),
        "oauth_grants",
        ["previous_refresh_hash"],
        unique=False,
    )
    op.drop_column("oauth_grants", "family_hash")
    op.drop_index(
        op.f("ix_oauth_spent_refresh_tokens_grant_id"), table_name="oauth_spent_refresh_tokens"
    )
    op.drop_table("oauth_spent_refresh_tokens")
