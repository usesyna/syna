"""repair whiteboard image references

Revision ID: d83d86d684c2
Revises: a7c392e8f01b
"""

import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from syna.whiteboards import document

revision = "d83d86d684c2"
down_revision = "a7c392e8f01b"


def _stale_keys(files: dict, allowed: dict) -> set[str]:
    stale = set()
    for key, ref in files.items():
        try:
            attachment_id = str(uuid.UUID(ref["attachmentId"]))
            if attachment_id in allowed and ref.get("mimeType") == allowed[attachment_id]:
                continue
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
        stale.add(key)
    return stale


def upgrade() -> None:
    bind = op.get_bind()
    boards = bind.execute(
        sa.text("""
            SELECT b.id, b.state, b.content_json, COALESCE((
                SELECT jsonb_object_agg(a.id, a.content_type)
                FROM whiteboard_images i JOIN attachments a ON a.id = i.attachment_id
                WHERE i.whiteboard_id = b.id AND a.trashed_at IS NULL
                  AND (a.workspace_id, a.project_id, a.level_rank) =
                      (b.workspace_id, b.project_id, b.level_rank)
                  AND a.content_type IN (
                      'image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/svg+xml'
                  )
            ), '{}'::jsonb) AS allowed
            FROM whiteboards b
            WHERE b.state IS NOT NULL OR b.content_json ? 'files'
        """).execution_options(yield_per=100)
    ).mappings()
    repair = sa.text("""
        UPDATE whiteboards
        SET state = :state, content_json = :snapshot,
            preview = NULL, preview_type = NULL, version = version + 1
        WHERE id = :id
    """).bindparams(sa.bindparam("snapshot", type_=JSONB(none_as_null=True)))
    for board in boards:
        state, snapshot, allowed = board["state"], board["content_json"], board["allowed"]
        doc = document.load(state)
        stale_state = _stale_keys(document.file_references(doc), allowed)
        files = (snapshot or {}).get("files", {})
        stale_snapshot = _stale_keys(files, allowed)
        if stale_state or stale_snapshot:
            if stale_state:
                document.remove_file_references(doc, stale_state)
                state = doc.get_update()
            if stale_snapshot:
                snapshot["files"] = {
                    key: ref for key, ref in files.items() if key not in stale_snapshot
                }
            bind.execute(repair, {"id": board["id"], "state": state, "snapshot": snapshot})


def downgrade() -> None:
    # Removed references pointed to attachments that could not be read by the board.
    pass
