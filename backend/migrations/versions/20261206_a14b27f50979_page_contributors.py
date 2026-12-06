"""Keep every person who wrote in a page.

A collaborative save keeps one author at most on the page and in its checkpoints: who
else wrote in it between two checkpoints was not known. Each save now records every one of
its editors, at the level the page had then. What the checkpoints and the pages kept is
carried over.

Who chose to follow a thread is told apart from who follows it for writing in it or being
mentioned in a reply (``thread_followers.explicit``); which of the followers kept chose to
was not recorded, so none of them is taken as having chosen.

Revision ID: a14b27f50979
Revises: 843fe2c591ab
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a14b27f50979"
down_revision: str | Sequence[str] | None = "843fe2c591ab"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "thread_followers",
        sa.Column("explicit", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "page_contributors",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_contributors_page_id_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_page_contributors_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_contributors")),
        sa.UniqueConstraint(
            "page_id", "user_id", name=op.f("uq_page_contributors_page_id_user_id")
        ),
    )
    op.create_index(op.f("ix_page_contributors_user_id"), "page_contributors", ["user_id"])
    # The authors the checkpoints kept, and those the page keeps now (the next save by someone
    # else replaces them), each at the lowest level they were kept at.
    op.execute("""
        INSERT INTO page_contributors (page_id, user_id, level_rank)
        SELECT page_id, user_id, min(level_rank)
        FROM (
            SELECT page_id, content_author_id AS user_id, level_rank
            FROM page_revisions
            WHERE content_author_id IS NOT NULL
            UNION ALL
            SELECT id, content_author_id, level_rank FROM pages
            WHERE content_author_id IS NOT NULL
            UNION ALL
            SELECT id, updated_by_id, level_rank FROM pages
            WHERE updated_by_id IS NOT NULL
        ) AS authors
        GROUP BY page_id, user_id
    """)


def downgrade() -> None:
    op.drop_column("thread_followers", "explicit")
    op.drop_index(op.f("ix_page_contributors_user_id"), table_name="page_contributors")
    op.drop_table("page_contributors")
