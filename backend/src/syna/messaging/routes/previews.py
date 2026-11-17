"""Link previews of a message: the author removes the ones they do not want."""

from typing import Annotated

from fastapi import APIRouter, Query, status

from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import messages, previews
from syna.messaging.routes.messages import MessageDep

router = APIRouter()


@router.delete(
    "/messages/{message_id}/previews",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def remove_link_preview(
    url: Annotated[str, Query(max_length=2048, description="The link of the preview.")],
    found: MessageDep,
    session: SessionDep,
) -> None:
    """Remove the preview of a link (the author). Editing the message does not bring it back;
    readers receive `message.updated`."""
    message, access = found
    await previews.remove(session, message, access.user_id, url)
    await messages.publish_updated(session, access.conversation, message)
    await session.commit()
