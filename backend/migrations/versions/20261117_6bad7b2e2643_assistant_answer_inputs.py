"""assistant answer inputs

Every item an answer of the assistant was written from: the answer is shown
only to a reader who can read all of them now. Answers written before have
none recorded (null) and are withheld.

Revision ID: 6bad7b2e2643
Revises: fc7b143853c4
Create Date: 2026-11-17 16:51:14.091841

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "6bad7b2e2643"
down_revision: str | Sequence[str] | None = "fc7b143853c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assistant_requests", sa.Column("item_ids", postgresql.ARRAY(sa.Uuid()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("assistant_requests", "item_ids")
