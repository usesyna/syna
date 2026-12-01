"""Keep the Google account each person connected, with its encrypted refresh token.

Revision ID: 2bb2130ce8c2
Revises: af30db59cb64
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2bb2130ce8c2"
down_revision: str | Sequence[str] | None = "af30db59cb64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "google_accounts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("scopes", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_google_accounts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_google_accounts")),
        sa.UniqueConstraint("user_id", name=op.f("uq_google_accounts_user_id")),
    )


def downgrade() -> None:
    # The version before knows no Google Meet calls and would refuse these settings: the
    # workspaces that use them turn calls off.
    op.execute(
        """
        UPDATE workspaces SET settings = jsonb_set(settings, '{calls}', '"off"')
        WHERE settings->>'calls' = 'google_meet'
        """
    )
    op.drop_table("google_accounts")
