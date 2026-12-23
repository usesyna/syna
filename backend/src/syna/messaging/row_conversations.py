"""The conversation of a database row: a channel that belongs to the row.

It is made the first time someone writes in it and takes the project, the level and the name
of the row. Who reads it is decided by ``access.row_open``: when the row becomes stricter
than the conversation the conversation closes by itself, and opening it from the row brings
it in line again. It is never made less confidential: what was said at a level stays there.
"""

import uuid

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.audiences.models import Audience
from syna.errors import ApiError
from syna.messaging import conversations
from syna.messaging.access import ConversationAccess, require_access
from syna.messaging.models import Conversation, ConversationKind
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal

MAX_NAME = 80


def _refused(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, f"conversation.{code}", detail)


def _name(page: Page) -> str:
    title = " ".join(page.title.split())
    return (title if len(title) <= MAX_NAME else title[: MAX_NAME - 3].rstrip() + "...") or "..."


async def _row(session: AsyncSession, principal: Principal, row_id: uuid.UUID) -> Page:
    if not permissions.reaches_conversations(principal):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "conversation.token_not_allowed",
            "This access token does not reach conversations",
        )
    page = (await pages.get_page(session, principal, row_id, in_trash=False)).page
    if page.kind is not PageKind.ROW:
        raise _refused("not_a_row", "Only a database row has a conversation")
    if page.audience_id is not None and not await session.scalar(
        select(Audience.row_id).where(Audience.id == page.audience_id)
    ):
        raise _refused("row_private", "A row limited to some people has no conversation")
    return page


async def find(
    session: AsyncSession, principal: Principal, row_id: uuid.UUID
) -> ConversationAccess | None:
    """The conversation of a row the caller can open, or None when nobody has started it."""
    page = await _row(session, principal, row_id)
    conversation = await session.scalar(
        select(Conversation).where(Conversation.page_id == page.id).with_for_update()
    )
    if conversation is None:
        return None
    if conversation.workspace_id != page.workspace_id:
        raise _refused("row_elsewhere", "The row left the workspace of its conversation")
    changed = False
    if conversation.audience_id != page.audience_id:
        conversation.audience_id = page.audience_id
        await session.flush()
    if conversation.project_id != page.project_id:
        conversation.project_id, changed = page.project_id, True
    if conversation.level_rank < page.level_rank:
        conversation.level_rank, changed = page.level_rank, True
    if conversation.name != _name(page):
        conversation.name, changed = _name(page), True
    if changed:
        await session.flush()
        await conversations.publish_updated(session, conversation)
    return await require_access(session, principal, conversation.id)


async def open_row(
    session: AsyncSession, principal: Principal, row_id: uuid.UUID
) -> ConversationAccess:
    """The conversation of a row the caller can open, started when there is none."""
    # Two people may start it together: the second finds the one of the first.
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(str(row_id), 61)))
    )
    found = await find(session, principal, row_id)
    if found is not None:
        return found
    page = await _row(session, principal, row_id)
    conversation = Conversation(
        workspace_id=page.workspace_id,
        kind=ConversationKind.CHANNEL,
        is_private=False,
        project_id=page.project_id,
        level_rank=page.level_rank,
        page_id=page.id,
        audience_id=page.audience_id,
        name=_name(page),
        exclude_from_memory=True,
        created_by_id=principal.user_id,
    )
    session.add(conversation)
    await session.flush()
    await conversations.announce_created(session, conversation)
    return await require_access(session, principal, conversation.id)
