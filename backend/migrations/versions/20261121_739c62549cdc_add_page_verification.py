"""add page verification

Revision ID: 739c62549cdc
Revises: 7db72e4f4efe
Create Date: 2026-11-21 12:28:35.195596

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "739c62549cdc"
down_revision: str | Sequence[str] | None = "7db72e4f4efe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("pages", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.add_column("pages", sa.Column("verified_by_id", sa.Uuid(), nullable=True))
    op.add_column("pages", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "pages", sa.Column("verification_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "pages", sa.Column("verification_notified_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        op.f("ix_pages_verification_expires_at"),
        "pages",
        ["verification_expires_at"],
        unique=False,
        postgresql_where=sa.text("verification_notified_at IS NULL AND trashed_at IS NULL"),
    )
    op.create_foreign_key(
        op.f("fk_pages_owner_id_users"), "pages", "users", ["owner_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        op.f("fk_pages_verified_by_id_users"),
        "pages",
        "users",
        ["verified_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "projects",
        sa.Column("verification_days", sa.Integer(), server_default=sa.text("90"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_projects_verification_days_known"),
        "projects",
        "verification_days IN (0, 30, 90, 180)",
    )
    op.add_column(
        "projects",
        sa.Column(
            "verification_reset_on_edit",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("projects", "verification_reset_on_edit")
    op.drop_constraint(op.f("ck_projects_verification_days_known"), "projects", type_="check")
    op.drop_column("projects", "verification_days")
    op.drop_constraint(op.f("fk_pages_verified_by_id_users"), "pages", type_="foreignkey")
    op.drop_constraint(op.f("fk_pages_owner_id_users"), "pages", type_="foreignkey")
    op.drop_index(
        op.f("ix_pages_verification_expires_at"),
        table_name="pages",
        postgresql_where=sa.text("verification_notified_at IS NULL AND trashed_at IS NULL"),
    )
    op.drop_column("pages", "verification_notified_at")
    op.drop_column("pages", "verification_expires_at")
    op.drop_column("pages", "verified_at")
    op.drop_column("pages", "verified_by_id")
    op.drop_column("pages", "owner_id")
