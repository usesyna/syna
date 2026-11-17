"""public links confirmed scope

A link stores the pages and files that were confirmed instead of the sub-pages
withdrawn since. Existing links keep what they serve now.

Revision ID: ebfdd8793ed8
Revises: bbf86b3fe830
Create Date: 2026-11-17 03:40:35.653489

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ebfdd8793ed8"
down_revision: str | Sequence[str] | None = "bbf86b3fe830"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ids_column(name: str) -> sa.Column:
    return sa.Column(
        name, postgresql.ARRAY(sa.Uuid()), server_default=sa.text("'{}'"), nullable=False
    )


def upgrade() -> None:
    op.add_column("public_links", _ids_column("confirmed_page_ids"))
    op.add_column("public_links", _ids_column("confirmed_attachment_ids"))
    # The pages each link serves now: the shared page, and with sub-pages the
    # descendants reached through pages that qualify and were not withdrawn.
    op.execute(
        """
        WITH RECURSIVE tree AS (
            SELECT l.id AS link_id, l.page_id
            FROM public_links l
            WHERE l.status <> 'revoked'
            UNION ALL
            SELECT t.link_id, c.id
            FROM tree t
            JOIN public_links l ON l.id = t.link_id
            JOIN pages c ON c.parent_id = t.page_id
            WHERE l.include_subpages
              AND c.trashed_at IS NULL
              AND c.level_rank <= l.level_rank
              AND NOT (c.id = ANY (l.excluded_page_ids))
        )
        UPDATE public_links l
        SET confirmed_page_ids = ARRAY(SELECT t.page_id FROM tree t WHERE t.link_id = l.id)
        WHERE l.status <> 'revoked'
        """
    )
    # The files those pages show (attribute values pointing at an attachment) that
    # qualify for the link.
    op.execute(
        """
        UPDATE public_links l
        SET confirmed_attachment_ids = ARRAY(
            SELECT a.id
            FROM attachments a
            WHERE a.workspace_id = l.workspace_id
              AND a.project_id = l.project_id
              AND a.level_rank <= l.level_rank
              AND a.trashed_at IS NULL
              AND a.id::text IN (
                  SELECT lower(m[1])
                  FROM pages p,
                       jsonb_path_query(p.content_json, 'lax $.**.attrs.*') AS v,
                       regexp_matches(
                           v #>> '{}', '/api/v1/attachments/([0-9a-fA-F-]{36})/content', 'g'
                       ) AS m
                  WHERE p.id = ANY (l.confirmed_page_ids)
                    AND jsonb_typeof(v) = 'string'
              )
        )
        WHERE l.status <> 'revoked'
        """
    )
    op.drop_column("public_links", "excluded_page_ids")


def downgrade() -> None:
    op.add_column("public_links", _ids_column("excluded_page_ids"))
    op.drop_column("public_links", "confirmed_attachment_ids")
    op.drop_column("public_links", "confirmed_page_ids")
