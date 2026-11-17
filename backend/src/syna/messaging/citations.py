"""What a message cites and links to, as the reader may see it.

A message refers to memory items (``[[memory:<id>]]``, the citations of the
assistant's answers among them), to pages (``[[page:<id>]]``, links to
Syna's own pages and databases) and to whiteboards (``[[whiteboard:<id>]]``,
links to them) by id only. Each reader resolves them with their own access,
like the references of a page: an item, a page or a whiteboard they cannot
open is a placeholder with its state and nothing else, so an answer written for the
readers of a conversation reveals nothing to a reader who joined later and
cannot read a source.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory import access as memory_access
from syna.memory.models import mirrored
from syna.memory.schemas import RelatedItem
from syna.messaging.integration_schemas import MessageCitation, MessageReferences
from syna.messaging.models import Message
from syna.pages import references as page_references
from syna.permissions import Principal


def _ids(message: Message, kind: str) -> list[uuid.UUID]:
    return [uuid.UUID(m["id"]) for m in message.mentions if m["type"] == kind and m.get("id")]


async def resolve(
    session: AsyncSession, principal: Principal, message: Message, *, workspace_id: uuid.UUID
) -> MessageReferences:
    """What the message refers to, for this reader; ``workspace_id`` is the one of its
    conversation: nothing of another workspace is resolved."""
    items = _ids(message, "memory")
    pages = _ids(message, "page")
    boards = _ids(message, "whiteboard")
    resolved = await memory_access.resolve_references(
        session, principal, items, workspace_id=workspace_id
    )
    citations = [
        MessageCitation(
            item_id=item_id,
            item=RelatedItem.of(resolved[item_id]),
            page_id=mirrored(resolved[item_id].item).page_id,
            whiteboard_id=mirrored(resolved[item_id].item).whiteboard_id,
        )
        for item_id in items
    ]
    return MessageReferences(
        citations=citations,
        pages=await page_references.resolve_mentions(
            session, principal, pages, workspace_id=workspace_id
        ),
        whiteboards=await page_references.resolve_whiteboards(
            session, principal, boards, workspace_id=workspace_id
        ),
    )
