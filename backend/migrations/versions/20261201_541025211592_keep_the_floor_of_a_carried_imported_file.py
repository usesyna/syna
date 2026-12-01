"""keep the floor of a carried imported file

An imported file a move carried above its page's level keeps that level as its
floor: no later raise and lowering of the page takes the file below it. The
files already above their page's level get it now.

Revision ID: 541025211592
Revises: 1a5bfc9c6416
Create Date: 2026-12-01 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "541025211592"
down_revision: str | Sequence[str] | None = "1a5bfc9c6416"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("import_assets", sa.Column("level_floor", sa.Integer(), nullable=True))
    op.execute(
        """
        UPDATE import_assets
        SET level_floor = attachments.level_rank
        FROM attachments, pages
        WHERE attachments.id = import_assets.attachment_id
          AND pages.id = import_assets.page_id
          AND attachments.level_rank > pages.level_rank
        """
    )


def downgrade() -> None:
    op.drop_column("import_assets", "level_floor")
