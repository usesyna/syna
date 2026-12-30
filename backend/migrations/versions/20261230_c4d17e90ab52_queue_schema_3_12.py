"""queue schema 3.12: the queue schema of Procrastinate 3.12

Revision ID: c4d17e90ab52
Revises: 8e1b7a5f9c60
Create Date: 2026-12-30 00:40:00.000000

"""

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "c4d17e90ab52"
down_revision: str | Sequence[str] | None = "8e1b7a5f9c60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL = Path(__file__).resolve().parents[1] / "sql"


def _run_script(name: str) -> None:
    # A driver cursor without parameters runs the script as is (dollar quotes, percent signs).
    op.get_bind().connection.dbapi_connection.cursor().execute((SQL / name).read_text())


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    _run_script("procrastinate_3.12.0_upgrade.sql")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    _run_script("procrastinate_3.12.0_downgrade.sql")
