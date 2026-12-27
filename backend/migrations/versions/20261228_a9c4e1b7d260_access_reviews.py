"""The periodic check of who has access.

Revision ID: a9c4e1b7d260
Revises: f7d3a0c2b951
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a9c4e1b7d260"
down_revision: str | Sequence[str] | None = "f7d3a0c2b951"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _moment(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _to(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    # The tables are new and empty: their constraints and indexes make nobody wait.
    op.create_table(
        "access_review_plans",
        _id(),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("months", sa.SmallInteger(), nullable=True),
        sa.Column("next_on", sa.Date(), nullable=True),
        _moment("created_at"),
        _moment("updated_at"),
        sa.CheckConstraint("months IN (3, 6, 12)", name=op.f("ck_access_review_plans_months")),
        _to("access_review_plans", "workspace_id", "workspaces", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_review_plans")),
        sa.UniqueConstraint("workspace_id", name=op.f("uq_access_review_plans_workspace_id")),
    )
    op.create_table(
        "access_reviews",
        _id(),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("started_by_id", sa.Uuid(), nullable=True),
        sa.Column("stage", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        _moment("stage_at"),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        _moment("created_at"),
        _to("access_reviews", "workspace_id", "workspaces", "CASCADE"),
        _to("access_reviews", "started_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_reviews")),
    )
    op.create_index(
        op.f("ix_access_reviews_workspace_id_created_at"),
        "access_reviews",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "uq_access_reviews_open",
        "access_reviews",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("finished_at IS NULL"),
    )
    op.create_table(
        "access_review_lists",
        _id(),
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        _moment("created_at"),
        sa.CheckConstraint(
            "kind IN ('group', 'project', 'admins')", name=op.f("ck_access_review_lists_kind")
        ),
        _to("access_review_lists", "review_id", "access_reviews", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_review_lists")),
    )
    op.create_index(op.f("ix_access_review_lists_review_id"), "access_review_lists", ["review_id"])
    op.create_index(
        op.f("ix_access_review_lists_kind_target_id"), "access_review_lists", ["kind", "target_id"]
    )
    op.create_table(
        "access_review_entries",
        _id(),
        sa.Column("list_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("is_external", sa.Boolean(), nullable=False),
        sa.Column("holds", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("answer", sa.String(length=16), nullable=True),
        sa.Column("answered_by_id", sa.Uuid(), nullable=True),
        sa.Column("answered_by", sa.Text(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("by_group", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _moment("created_at"),
        sa.CheckConstraint(
            "answer IN ('keep', 'remove', 'gone', 'trashed')",
            name=op.f("ck_access_review_entries_answer"),
        ),
        _to("access_review_entries", "list_id", "access_review_lists", "CASCADE"),
        _to("access_review_entries", "user_id", "users", "SET NULL"),
        _to("access_review_entries", "answered_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_review_entries")),
    )
    op.create_index(op.f("ix_access_review_entries_list_id"), "access_review_entries", ["list_id"])
    op.create_index(op.f("ix_access_review_entries_user_id"), "access_review_entries", ["user_id"])


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("DELETE FROM notifications WHERE source_type LIKE 'access_review%'")
    for table in (
        "access_review_entries",
        "access_review_lists",
        "access_reviews",
        "access_review_plans",
    ):
        op.drop_table(table)
