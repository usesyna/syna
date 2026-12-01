"""Keep the Google account each person connected, with its encrypted refresh token, the
connections started and not yet back from Google, and the grants given up at Google.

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
        sa.Column("client_id", sa.String(length=255), nullable=False),
        sa.Column("project", sa.String(length=255), nullable=False),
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
    op.create_table(
        "google_connect_attempts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("state_hash", sa.String(length=64), nullable=False),
        sa.Column("verifier", sa.Text(), nullable=False),
        sa.Column("scopes", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("next_path", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_google_connect_attempts_session_id_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_google_connect_attempts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_google_connect_attempts")),
        sa.UniqueConstraint("state_hash", name=op.f("uq_google_connect_attempts_state_hash")),
    )
    op.create_table(
        "google_revocations",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=True),
        sa.Column("client_id", sa.String(length=255), nullable=False),
        sa.Column("project", sa.String(length=255), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("overdue_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_google_revocations_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_google_revocations")),
    )
    op.create_index(
        "ix_google_revocations_project_subject",
        "google_revocations",
        ["project", "subject"],
        unique=False,
    )
    op.create_index(
        op.f("ix_google_connect_attempts_session_id"),
        "google_connect_attempts",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_google_connect_attempts_user_id"),
        "google_connect_attempts",
        ["user_id"],
        unique=False,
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
    # Grants Google has not confirmed revoking are forgotten with the table: the version
    # before has nothing to retry them with.
    op.drop_table("google_revocations")
    op.drop_table("google_connect_attempts")
    op.drop_table("google_accounts")
