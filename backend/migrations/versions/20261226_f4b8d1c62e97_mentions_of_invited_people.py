"""Where people were mentioned before they joined.

Revision ID: f4b8d1c62e97
Revises: e6b2d9f4a183
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f4b8d1c62e97"
down_revision: str | Sequence[str] | None = "e6b2d9f4a183"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_BEFORE = ("memory_item", "page", "whiteboard", "attachment", "synced_block")
_TARGETS_AFTER = (*_TARGETS_BEFORE, "invite")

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
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    # It can run again: the validation below commits what comes before it.
    op.add_column(
        "invites",
        sa.Column(
            "mentioned_in",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        if_not_exists=True,
    )
    _reference_targets(_TARGETS_AFTER)
    with op.get_context().autocommit_block():
        op.execute(_VALIDATE)
        op.execute("SET lock_timeout = 0")
        # One left half built by an interrupted run is not kept.
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_messages_invited")
        op.execute(
            "CREATE INDEX CONCURRENTLY ix_messages_invited ON messages (conversation_id) "
            """WHERE mentions @> '[{"type": "invited"}]'"""
        )


def downgrade() -> None:
    # First and on its own, so that messages are never held. The rest is one transaction with
    # the steps after it: one that refuses undoes them all, and leaves only the index out.
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_messages_invited")
    op.execute("SET LOCAL lock_timeout = '2s'")
    # A mention goes back to the reference it was written as, which names nobody.
    op.execute(
        "UPDATE messages SET mentions = (SELECT coalesce(jsonb_agg(item), '[]') "
        "FROM jsonb_array_elements(mentions) AS item WHERE item->>'type' <> 'invited') "
        """WHERE mentions @> '[{"type": "invited"}]'"""
    )
    # The notifications of a kind the version before does not know.
    op.execute("DELETE FROM notifications WHERE kind = 'invited_mentions'")
    op.execute("DELETE FROM page_references WHERE target_type = 'invite'")
    _reference_targets(_TARGETS_BEFORE)
    op.execute(_VALIDATE)
    op.drop_column("invites", "mentioned_in")
