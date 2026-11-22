"""Add an optional emoji icon to whiteboards.

Revision ID: ef28537c42e1
Revises: a820fa6e3101
"""

from alembic import op

revision = "ef28537c42e1"
down_revision = "a820fa6e3101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE whiteboards ADD COLUMN IF NOT EXISTS icon VARCHAR(64)")


def downgrade() -> None:
    op.drop_column("whiteboards", "icon")
