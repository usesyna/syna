"""Record one-time upload link redemptions.

Revision ID: 58a933f8ae43
Revises: d8e68ce4ff2d
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "58a933f8ae43"
down_revision: str | Sequence[str] | None = "d8e68ce4ff2d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "redeemed_upload_links",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_redeemed_upload_links")),
    )
    op.create_index(
        op.f("ix_redeemed_upload_links_expires_at"), "redeemed_upload_links", ["expires_at"]
    )


def downgrade() -> None:
    op.execute("LOCK TABLE redeemed_upload_links IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM redeemed_upload_links WHERE expires_at > now()) THEN
                RAISE EXCEPTION
                    'Wait for redeemed upload links to expire (up to 15 minutes), then retry';
            END IF;
        END
        $$
        """)
    op.drop_table("redeemed_upload_links")
