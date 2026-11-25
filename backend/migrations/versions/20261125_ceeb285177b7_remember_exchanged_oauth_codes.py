"""Remember what an OAuth code was exchanged for, to revoke it on a second exchange.

Revision ID: ceeb285177b7
Revises: 9815529174d1
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ceeb285177b7"
down_revision: str | Sequence[str] | None = "9815529174d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("oauth_authorizations", sa.Column("token_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_oauth_authorizations_token_id_personal_access_tokens"),
        "oauth_authorizations",
        "personal_access_tokens",
        ["token_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    # Without the mark, a code already exchanged would read as one still to exchange.
    op.execute("DELETE FROM oauth_authorizations WHERE token_id IS NOT NULL")
    op.drop_constraint(
        op.f("fk_oauth_authorizations_token_id_personal_access_tokens"),
        "oauth_authorizations",
        type_="foreignkey",
    )
    op.drop_column("oauth_authorizations", "token_id")
