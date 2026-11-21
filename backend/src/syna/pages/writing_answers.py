"""Resolve protected answer blocks for an authenticated reader of the containing page."""

import dataclasses
import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived
from syna.pages import document, reading, service
from syna.pages.models import DOCUMENT_KINDS, Page, PageWritingAnswer
from syna.permissions import Principal
from syna.search import service as search


def inline_answer(text: str, citations: dict[int, uuid.UUID]) -> list[document.Json]:
    content: list[document.Json] = []
    for index, part in enumerate(re.split(r"(\[\d+(?:, \d+)*\])", text)):
        if not part:
            continue
        if index % 2:
            for number in part[1:-1].split(", "):
                if item_id := citations.get(int(number)):
                    content.append(
                        {
                            "type": document.MEMORY_CITATION,
                            "attrs": {document.CITATION_ATTRIBUTE: str(item_id)},
                        }
                    )
        else:
            for line_index, line in enumerate(part.split("\n")):
                if line_index:
                    content.append({"type": "hardBreak"})
                if line:
                    content.append({"type": "text", "text": line})
    return content


async def readable_answers(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, list[document.Json]]:
    if not ids:
        return {}
    # Refresh the scope after loading the snapshot, including the credential's ceiling.
    current = await service.find_page(session, principal, page_id)
    if current is None:
        return {}
    rows = list(
        await session.scalars(
            select(PageWritingAnswer).where(
                PageWritingAnswer.id.in_(ids),
                PageWritingAnswer.page_id == current.page.id,
                PageWritingAnswer.level_rank <= current.access.clearance_rank,
            )
        )
    )
    sources = {uuid.UUID(id) for row in rows for id in row.source_ids}
    readable = await search.readable_now(
        session, current.principal, sources, workspace_ids=[current.page.workspace_id]
    )
    return {
        row.id: row.content
        for row in rows
        if all(uuid.UUID(id) in readable for id in row.source_ids)
    }


async def project(
    session: AsyncSession, found: service.PageAccess, snapshot: document.Json
) -> document.Json:
    ids = {id for node in document.nodes(snapshot) if (id := document.writing_answer_id(node))}
    return document.project_writing_answers(
        snapshot, await readable_answers(session, found.principal, found.page.id, ids)
    )


async def stored_snapshot(
    session: AsyncSession, found: service.PageAccess, body: reading.Content
) -> document.Json | None:
    """The stored document with its answer blocks, masked as :func:`reading.content` is."""
    if body.snapshot is None or found.page.kind not in DOCUMENT_KINDS:
        return None
    state = await session.scalar(select(Page.state).where(Page.id == found.page.id))
    if not state:
        return None
    doc = document.load(state)
    if body.snapshot_only:
        hidden = await session.scalars(derived.hidden_rules(found.page.id))
        document.blank_living_blocks(doc, {str(rule) for rule in hidden})
    return document.to_json(doc)


async def content(session: AsyncSession, found: service.PageAccess) -> reading.Content:
    """:func:`reading.content` with the answer blocks this reader may see projected in."""
    body = await reading.content(session, found.page.id)
    stored = await stored_snapshot(session, found, body)
    if stored is None or not any(
        document.writing_answer_id(node) for node in document.nodes(stored)
    ):
        return body
    snapshot = await project(session, found, stored)
    projected = document.load(None)
    document.replace_content(projected, snapshot)
    return dataclasses.replace(body, text=document.plain_text(projected), snapshot=snapshot)


async def read_block(
    session: AsyncSession, found: service.PageAccess, state: bytes | None, id: uuid.UUID
) -> list[document.Json] | None:
    snapshot = document.to_json(document.load(state))
    if not any(document.writing_answer_id(node) == id for node in document.nodes(snapshot)):
        return None
    return (await readable_answers(session, found.principal, found.page.id, {id})).get(id)
