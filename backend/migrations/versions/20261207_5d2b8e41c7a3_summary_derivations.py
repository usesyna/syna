"""Link summaries to what they were written from, and let them be flagged for a redo.

A page can say which items it summarises (``memory_derivations``, from the mirror of the
page): the hash of each source is pinned, so a source whose content changes
(``content_changed_at``) after the summary was written (``written_at``) makes it possibly
stale (also once its link is removed: ``stale_since``), and a fact keeps the audience of
private evidence removed from it (``audience_held``). A
summary (a fact or the mirror of a page) can be flagged as needing a redo, by a person or
an agent, until it is rewritten or a person confirms it.

Revision ID: 5d2b8e41c7a3
Revises: a14b27f50979
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5d2b8e41c7a3"
down_revision: str | Sequence[str] | None = "60655c6e1c90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What was written before it was kept dates from its last change then, once: a later rename of
# its page moves ``source_updated_at`` on, never when its text was written.
WRITTEN_BEFORE = (
    "UPDATE memory_items SET written_at = coalesce(source_updated_at, created_at)"
    " WHERE written_at IS NULL AND kind IN ('fact', 'page')"
)


def upgrade() -> None:
    op.add_column(
        "memory_items", sa.Column("redo_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("memory_items", sa.Column("redo_requested_by_id", sa.Uuid(), nullable=True))
    op.add_column("memory_items", sa.Column("redo_requested_by_agent", sa.Boolean(), nullable=True))
    op.add_column("memory_items", sa.Column("redo_note", sa.Text(), nullable=True))
    op.add_column(
        "memory_items", sa.Column("stale_since", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "memory_items", sa.Column("written_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(WRITTEN_BEFORE)
    op.add_column(
        "memory_items",
        sa.Column(
            "content_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
    )
    # What changed before it was kept: its last update is the latest its content can date from.
    op.execute("UPDATE memory_items SET content_changed_at = updated_at")
    op.add_column(
        "memory_items", sa.Column("synced_mark_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "memory_items",
        sa.Column("audience_held", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_foreign_key(
        op.f("fk_memory_items_redo_requested_by_id_users"),
        "memory_items",
        "users",
        ["redo_requested_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "memory_derivations",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_by_agent", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("item_id <> source_id", name=op.f("ck_memory_derivations_not_itself")),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_memory_derivations_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_derivations_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_derivations_source_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_derivations")),
        sa.UniqueConstraint(
            "item_id", "source_id", name=op.f("uq_memory_derivations_item_id_source_id")
        ),
    )
    op.create_index(op.f("ix_memory_derivations_source_id"), "memory_derivations", ["source_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_memory_derivations_source_id"), table_name="memory_derivations")
    op.drop_table("memory_derivations")
    op.drop_constraint(
        op.f("fk_memory_items_redo_requested_by_id_users"), "memory_items", type_="foreignkey"
    )
    op.drop_column("memory_items", "audience_held")
    op.drop_column("memory_items", "synced_mark_at")
    op.drop_column("memory_items", "content_changed_at")
    op.drop_column("memory_items", "written_at")
    op.drop_column("memory_items", "stale_since")
    op.drop_column("memory_items", "redo_note")
    op.drop_column("memory_items", "redo_requested_by_agent")
    op.drop_column("memory_items", "redo_requested_by_id")
    op.drop_column("memory_items", "redo_requested_at")
