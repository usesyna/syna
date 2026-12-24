"""retire protected writing answer blocks

Revision ID: c1779e13dc46
Revises: c3439d323acf
Create Date: 2026-11-21 13:59:07.535646

"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pycrdt import XmlElement, XmlFragment
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from sqlalchemy.orm import defer
from sqlalchemy.util import await_only

from syna.pages import document, writing_scope
from syna.pages.models import Page, PageRevision

revision: str = "c1779e13dc46"
down_revision: str | Sequence[str] | None = "c3439d323acf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


async def _convert(connection: AsyncConnection) -> None:
    # The model has the columns that later revisions add: they are not there to read yet.
    there = await connection.run_sync(
        lambda bind: {column["name"] for column in sa.inspect(bind).get_columns("pages")}
    )
    later = [
        defer(getattr(Page, column.key))
        for column in sa.inspect(Page).column_attrs
        if column.columns[0].name not in there
    ]
    async with AsyncSession(connection) as session:
        for model in (Page, PageRevision):
            # Copies can contain an orphan marker even if their original was deleted.
            rows = await session.stream(
                sa.select(model.id, model.state)
                .where(sa.text("position('writingAnswer'::bytea in state) > 0"))
                .execution_options(yield_per=32)
            )
            async for id, state in rows:
                row = await session.get(model, id, options=later if model is Page else [])
                page = row if model is Page else await session.get(Page, row.page_id, options=later)
                doc = document.load(state)
                root = doc.get(document.FRAGMENT, type=XmlFragment)
                changed = False
                for _, _, block in list(document.block_containers(root, into_living=True)):
                    body = next(iter(block.children), None)
                    if not isinstance(body, XmlElement) or body.tag != "writingAnswer":
                        continue
                    answer = (
                        await session.execute(
                            sa.text(
                                "SELECT level_rank, source_ids, content FROM page_writing_answers "
                                "WHERE page_id = :page AND id::text = :id"
                            ),
                            {"page": page.id, "id": block.attributes.get("id")},
                        )
                    ).first()
                    inline = []
                    if answer and answer.level_rank <= min(row.level_rank, page.level_rank):
                        ids = [uuid.UUID(value) for value in answer.source_ids]
                        if await writing_scope.fits_page(session, page, ids):
                            inline = answer.content
                    del block.children[0]
                    document.insert_node(block, 0, {"type": "paragraph", "content": inline})
                    changed = True
                if changed:
                    page.has_inserted_answer = True
                    row.state = doc.get_update()
                    if model is Page:
                        row.content_text, row.content_json = document.derive(doc)
                        row.version += 1
                        row.memory_sync_requested_at = sa.func.now()
                    await session.flush()
        # Template snapshots never granted access to answers on the original page.
        templates = sa.table(
            "page_templates", sa.column("id", sa.UUID()), sa.column("content", postgresql.JSONB())
        )
        rows = await session.execute(
            sa.select(templates.c.id, templates.c.content).where(
                sa.text("""content @? '$.** ? (@.type == "column" || @.type == "writingAnswer")'""")
            )
        )
        for template_id, content in rows:
            changed = False
            for node in document.nodes(content):
                if node["type"] == "writingAnswer":
                    node.clear()
                    node["type"] = "paragraph"
                    changed = True
                elif node["type"] == "column" and not node.get("content"):
                    node["content"] = [
                        {
                            "type": "blockContainer",
                            "attrs": {"id": str(uuid.uuid4())},
                            "content": [{"type": "paragraph"}],
                        }
                    ]
                    changed = True
            if changed:
                await session.execute(
                    templates.update().where(templates.c.id == template_id).values(content=content)
                )


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column(
            "has_inserted_answer", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        if_not_exists=True,
    )
    op.execute(
        """
        UPDATE pages SET has_inserted_answer = true
        WHERE id IN (SELECT page_id FROM page_writing_answers)
        """
    )
    bind = op.get_bind()
    await_only(_convert(AsyncConnection(AsyncEngine(bind.engine), bind)))
    op.drop_index(op.f("ix_page_writing_answers_page_id"), table_name="page_writing_answers")
    op.drop_table("page_writing_answers")


def downgrade() -> None:
    op.create_table(
        "page_writing_answers",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("page_id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("level_rank", sa.INTEGER(), autoincrement=False, nullable=False),
        sa.Column(
            "source_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "content", postgresql.JSONB(astext_type=sa.Text()), autoincrement=False, nullable=False
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_writing_answers_page_id_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_writing_answers")),
    )
    op.create_index(
        op.f("ix_page_writing_answers_page_id"), "page_writing_answers", ["page_id"], unique=False
    )
