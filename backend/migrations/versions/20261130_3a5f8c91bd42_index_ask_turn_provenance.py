"""index ask turns by their recorded sources

Revision ID: 3a5f8c91bd42
Revises: e65ee18b7d27
Create Date: 2026-11-30

"""

from collections.abc import Sequence

from alembic import op

revision: str = "3a5f8c91bd42"
down_revision: str | Sequence[str] | None = "e65ee18b7d27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_ask_turns_provenance"),
        "ask_turns",
        ["provenance"],
        postgresql_using="gin",
        postgresql_ops={"provenance": "jsonb_path_ops"},
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_ask_turns_provenance"), table_name="ask_turns")
