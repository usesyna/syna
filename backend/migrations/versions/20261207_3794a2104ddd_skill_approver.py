"""Record who approved a skill version apart from the decision.

``skill_versions.decided_by_id`` is cleared when the person who decided is deleted, and a
published version would then name nobody as its approver. ``approved_by_id`` keeps the id
of who approved it, with no reference that a deletion clears. Approved versions take it
from their decision or, when a deletion cleared that, from the audit event of the approval:
the one ``skill.approve`` of that version, revision and approved content, by one person.
One whose approver neither tells keeps none, and is served again only once approved anew.

Revision ID: 3794a2104ddd
Revises: 60655c6e1c90
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3794a2104ddd"
down_revision: str | Sequence[str] | None = "60655c6e1c90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("skill_versions", sa.Column("approved_by_id", sa.Uuid(), nullable=True))
    op.execute(
        "UPDATE skill_versions SET approved_by_id = decided_by_id "
        "WHERE state = 'approved' AND approved_hash IS NOT NULL"
    )
    # Audit events are never changed nor deleted, and outlive the person they name.
    op.execute(
        """
        UPDATE skill_versions AS v
        SET approved_by_id = found.actor_user_id
        FROM (
            SELECT
                e.target_id,
                e.metadata ->> 'version_id' AS version_id,
                e.metadata ->> 'revision' AS revision,
                e.metadata ->> 'content_hash' AS content_hash,
                (array_agg(e.actor_user_id))[1] AS actor_user_id
            FROM audit_events AS e
            WHERE e.action = 'skill.approve'
                AND e.outcome = 'success'
                AND e.target_type = 'skill'
            GROUP BY 1, 2, 3, 4
            HAVING count(DISTINCT e.actor_user_id) = 1 AND bool_and(e.actor_user_id IS NOT NULL)
        ) AS found
        WHERE v.state = 'approved'
            AND v.approved_hash IS NOT NULL
            AND v.approved_by_id IS NULL
            AND found.target_id = v.skill_id::text
            AND found.version_id = v.id::text
            AND found.revision = v.revision::text
            AND found.content_hash = v.approved_hash
        """
    )


def downgrade() -> None:
    op.drop_column("skill_versions", "approved_by_id")
