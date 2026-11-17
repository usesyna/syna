"""whiteboards nested under pages and embedded in pages

A whiteboard may sit under a page of its project, with a position among the
children of that page; a page may refer to a whiteboard it embeds.

Revision ID: 4783868b3012
Revises: a78e9cc7c3e6
Create Date: 2026-11-17 11:53:31.993361

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4783868b3012"
down_revision: str | Sequence[str] | None = "a78e9cc7c3e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_BEFORE = ("memory_item", "page")
_TARGETS_AFTER = (*_TARGETS_BEFORE, "whiteboard")


def _reference_targets(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_page_references_target_type"), "page_references", type_="check")
    listed = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(
        op.f("ck_page_references_target_type"), "page_references", f"target_type IN ({listed})"
    )


def upgrade() -> None:
    _reference_targets(_TARGETS_AFTER)
    op.add_column("whiteboards", sa.Column("parent_page_id", sa.Uuid(), nullable=True))
    op.add_column(
        "whiteboards",
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index(
        op.f("ix_whiteboards_parent_page_id_position"),
        "whiteboards",
        ["parent_page_id", "position"],
        unique=False,
        postgresql_where=sa.text("parent_page_id IS NOT NULL"),
    )
    op.create_foreign_key(
        "fk_whiteboards_parent_page",
        "whiteboards",
        "pages",
        ["project_id", "parent_page_id"],
        ["project_id", "id"],
        onupdate="CASCADE",
        ondelete="SET NULL (parent_page_id)",
    )


def downgrade() -> None:
    op.execute("DELETE FROM page_references WHERE target_type = 'whiteboard'")
    _reference_targets(_TARGETS_BEFORE)
    op.drop_constraint("fk_whiteboards_parent_page", "whiteboards", type_="foreignkey")
    op.drop_index(
        op.f("ix_whiteboards_parent_page_id_position"),
        table_name="whiteboards",
        postgresql_where=sa.text("parent_page_id IS NOT NULL"),
    )
    op.drop_column("whiteboards", "position")
    op.drop_column("whiteboards", "parent_page_id")
