"""What a message cites, resolved for the reader (the assistant's sources among them)."""

from fastapi import APIRouter

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep

# Imported for its subscriber: mentions of the assistant are answered.
from syna.messaging import assistant as _assistant  # noqa: F401
from syna.messaging import citations
from syna.messaging.integration_schemas import MessageReferences
from syna.messaging.routes.messages import MessageDep
from syna.messaging.schemas import ReferencesLookup, ReferencesOut

router = APIRouter()


@router.get("/messages/{message_id}/references")
async def get_message_references(
    found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageReferences:
    """The memory items, pages and whiteboards the message refers to, as the caller may see
    them.

    Pages the caller cannot open are omitted. Unavailable memory items and whiteboards
    have a placeholder (`restricted` or `removed`) without a title or excerpt.
    """
    return await citations.resolve(
        session, principal, found[0], workspace_id=found[1].conversation.workspace_id
    )


@router.post("/message-references")
async def resolve_message_references(
    payload: ReferencesLookup, principal: PrincipalDep, session: SessionDep
) -> ReferencesOut:
    """The people, channels, pages, whiteboards and memory items a page of messages refers
    to, in one call.

    Each comes once with its name or title, kind, level and state. Unreadable messages
    and pages are omitted. Other unavailable references have state `restricted`
    or `removed` without detail.
    """
    return ReferencesOut(
        references=await citations.resolve_many(session, principal, payload.message_ids)
    )
