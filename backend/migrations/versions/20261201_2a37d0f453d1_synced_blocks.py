"""synced blocks

A synced block is kept once, with its original page, and shown on several pages
through a block that carries its id; each change keeps a revision. The pages
showing one refer to it in ``page_references`` (target ``synced_block``). Nothing
exists yet to backfill: the feature is new and off by default.

Revision ID: 2a37d0f453d1
Revises: 482b5b0efb85
Create Date: 2026-12-01 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "2a37d0f453d1"
down_revision: str | Sequence[str] | None = "482b5b0efb85"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_BEFORE = ("memory_item", "page", "whiteboard", "attachment")
_TARGETS_AFTER = (*_TARGETS_BEFORE, "synced_block")


_VALIDATE = "ALTER TABLE page_references VALIDATE CONSTRAINT ck_page_references_target_type"


def _reference_targets(values: tuple[str, ...]) -> None:
    op.execute(
        "ALTER TABLE page_references DROP CONSTRAINT IF EXISTS ck_page_references_target_type"
    )
    listed = ", ".join(f"'{value}'" for value in values)
    op.execute(
        "ALTER TABLE page_references ADD CONSTRAINT ck_page_references_target_type "
        f"CHECK (target_type IN ({listed})) NOT VALID"
    )


def upgrade() -> None:
    # Every step can run again: the validation below commits what comes before it, so an
    # upgrade stopped during it finds the tables already there when it runs again.
    op.create_table(
        "synced_blocks",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("source_page_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), server_default="", nullable=False),
        sa.Column(
            "lines",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("updated_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_synced_blocks_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_page_id"],
            ["pages.id"],
            name=op.f("fk_synced_blocks_source_page_id_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_synced_blocks_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name=op.f("fk_synced_blocks_updated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_synced_blocks")),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_synced_blocks_workspace_id"),
        "synced_blocks",
        ["workspace_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_synced_blocks_source_page_id"),
        "synced_blocks",
        ["source_page_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "synced_block_revisions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("block_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["block_id"],
            ["synced_blocks.id"],
            name=op.f("fk_synced_block_revisions_block_id_synced_blocks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_synced_block_revisions_author_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_synced_block_revisions")),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_synced_block_revisions_block_id_version"),
        "synced_block_revisions",
        ["block_id", "version"],
        unique=True,
        if_not_exists=True,
    )
    _reference_targets(_TARGETS_AFTER)
    # The replacement is short and committed first; the scan that validates it runs on
    # its own, under a lock that lets pages keep storing their references.
    with op.get_context().autocommit_block():
        op.execute(_VALIDATE)


def downgrade() -> None:
    # In the downgrade's own transaction: a later step that refuses rolls it back whole.
    op.execute("DELETE FROM page_references WHERE target_type = 'synced_block'")
    _reference_targets(_TARGETS_BEFORE)
    op.execute(_VALIDATE)
    op.drop_index(
        op.f("ix_synced_block_revisions_block_id_version"), table_name="synced_block_revisions"
    )
    op.drop_table("synced_block_revisions")
    op.drop_index(op.f("ix_synced_blocks_source_page_id"), table_name="synced_blocks")
    op.drop_index(op.f("ix_synced_blocks_workspace_id"), table_name="synced_blocks")
    op.drop_table("synced_blocks")
