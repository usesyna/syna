"""llm usage tool operation

Revision ID: c06674b29c94
Revises: bf7d47830d26
Create Date: 2026-11-20 12:06:18.395609

"""

from collections.abc import Sequence

from alembic import op

revision: str = "c06674b29c94"
down_revision: str | Sequence[str] | None = "bf7d47830d26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_WITH_TOOL = "operation IN ('completion', 'embedding', 'tool')"
_WITHOUT_TOOL = "operation IN ('completion', 'embedding')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_llm_usage_operation"), "llm_usage", type_="check")
    op.create_check_constraint(op.f("ck_llm_usage_operation"), "llm_usage", _WITH_TOOL)


def downgrade() -> None:
    op.execute("DELETE FROM llm_usage WHERE operation = 'tool'")
    op.drop_constraint(op.f("ck_llm_usage_operation"), "llm_usage", type_="check")
    op.create_check_constraint(op.f("ck_llm_usage_operation"), "llm_usage", _WITHOUT_TOOL)
