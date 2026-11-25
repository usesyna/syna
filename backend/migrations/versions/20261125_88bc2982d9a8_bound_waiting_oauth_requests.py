"""Bound the OAuth requests waiting for an answer, and find expired ones by index.

Revision ID: 88bc2982d9a8
Revises: ceeb285177b7
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "88bc2982d9a8"
down_revision: str | Sequence[str] | None = "ceeb285177b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "oauth_authorizations", sa.Column("source_ip", sa.String(length=45), nullable=True)
    )
    op.create_index(
        op.f("ix_oauth_authorizations_expires_at"),
        "oauth_authorizations",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth_authorizations_source_ip"),
        "oauth_authorizations",
        ["source_ip"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_oauth_authorizations_source_ip"), table_name="oauth_authorizations")
    op.drop_index(op.f("ix_oauth_authorizations_expires_at"), table_name="oauth_authorizations")
    op.drop_column("oauth_authorizations", "source_ip")
