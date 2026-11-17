"""index ask turns by the items they depend on

Revision ID: 27be1e5154c6
Revises: a6a24f736fd3
Create Date: 2026-11-17 04:08:11.428894

"""

from collections.abc import Sequence

from alembic import op

revision: str = "27be1e5154c6"
down_revision: str | Sequence[str] | None = "a6a24f736fd3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_ask_turns_item_ids"), "ask_turns", ["item_ids"], postgresql_using="gin"
    )
    op.create_index(
        op.f("ix_ask_turns_sources"),
        "ask_turns",
        ["sources"],
        postgresql_using="gin",
        postgresql_ops={"sources": "jsonb_path_ops"},
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_ask_turns_sources"), table_name="ask_turns")
    op.drop_index(op.f("ix_ask_turns_item_ids"), table_name="ask_turns")
