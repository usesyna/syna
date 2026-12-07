"""How a file of a skill is stored: text, or the base64 of a small image.

Every file stored so far is text, which the server default says without rewriting a row."""

import sqlalchemy as sa
from alembic import op

revision = "4d8e2a6c1f93"
down_revision = "9cf195a64083"
branch_labels = None
depends_on = None

TABLES = ("skill_draft_files", "skill_version_files")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("encoding", sa.String(8), server_default="text", nullable=False),
        )


def downgrade() -> None:
    # An image cannot be kept as text: its rows go with the column.
    for table in TABLES:
        op.execute(f"DELETE FROM {table} WHERE encoding = 'base64'")
        op.drop_column(table, "encoding")
