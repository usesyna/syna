"""Add an optional emoji icon to whiteboards.

Revision ID: ef28537c42e1
Revises: 73a8da5c18b4
"""

from alembic import op

revision = "ef28537c42e1"
down_revision = "73a8da5c18b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE whiteboards ADD COLUMN IF NOT EXISTS icon VARCHAR(64)")


def downgrade() -> None:
    # Keep icons when rolling back to an application version that ignores the column.
    pass
