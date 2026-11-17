"""What a message cites and links to, as the reader may see it.

A message refers to memory items (``[[memory:<id>]]``, the citations of the
assistant's answers among them) and to pages (``[[page:<id>]]``, links to
Syna's own pages) by id only. Each reader resolves them with their own access,
like the references of a page: an item or a page they cannot open is a
placeholder with its state and nothing else, so an answer written for the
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
    session: AsyncSession, principal: Principal, message: Message
) -> MessageReferences:
    items = _ids(message, "memory")
    pages = _ids(message, "page")
    resolved = await memory_access.resolve_references(session, principal, items)
    citations = [
        MessageCitation(
            item_id=item_id,
            item=RelatedItem.of(resolved[item_id]),
            page_id=mirrored(resolved[item_id].item).page_id,
            whiteboard_id=mirrored(resolved[item_id].item).whiteboard_id,
        )
        for item_id in items
    ]
    mentions = await page_references._mentions(session, principal, pages) if pages else []
    return MessageReferences(citations=citations, pages=mentions)
