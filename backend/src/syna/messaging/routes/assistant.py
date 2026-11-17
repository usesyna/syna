"""What a message cites, resolved for the reader (the assistant's sources among them)."""

from fastapi import APIRouter

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep

# Imported for its subscriber: mentions of the assistant are answered.
from syna.messaging import assistant as _assistant  # noqa: F401
from syna.messaging import citations
from syna.messaging.integration_schemas import MessageReferences
from syna.messaging.routes.messages import MessageDep

router = APIRouter()


@router.get("/messages/{message_id}/references")
async def get_message_references(
    found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageReferences:
    """The memory items, pages and whiteboards the message refers to, as the caller may see
    them.

    An item, a page or a whiteboard the caller cannot open is a placeholder (`restricted` or
    `removed`) without title or excerpt: the citations of an answer of the
    assistant are checked for every reader, also one who joined later.
    """
    return await citations.resolve(
        session, principal, found[0], workspace_id=found[1].conversation.workspace_id
    )
