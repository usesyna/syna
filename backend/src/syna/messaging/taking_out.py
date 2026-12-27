"""What leaves a conversation because someone takes it out: a message forwarded to another
conversation, or made into a row of a database.

Both copy text to where other people read it, which its readers may do by hand; so both are
done only by a person who reads the message, and never lower than its level: a message of a
channel is forwarded only to a channel of the same workspace at its level or above, or to a
direct conversation, and the row it makes takes the higher of the two levels. An answer of
the assistant, whose sources each reader is checked for, is not taken out.
"""

import re
import uuid
from collections.abc import Mapping
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import shown_name
from syna.databases import rows
from syna.databases.access import get_database
from syna.errors import ApiError
from syna.messaging import groups
from syna.messaging.access import ConversationAccess, require_access
from syna.messaging.messages import Forwarded, post_message, publish_update
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    Message,
    MessageAttachment,
    MessageRow,
    from_slack,
)
from syna.messaging.references import invited_names, mentioned_users, with_names
from syna.pages import document
from syna.pages import service as pages
from syna.pages.markdown import markdown_to_page_content
from syna.pages.models import Page
from syna.permissions import Principal
from syna.workspaces import people
from syna.workspaces.models import Role

MAX_ROW_TITLE = 255
_PAGE = re.compile(r"\[\[page:([0-9a-fA-F-]{36})\]\]")


def _refused(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, detail)


def _require_takeable(message: Message) -> None:
    if (
        message.deleted_at is not None
        or message.author_kind in (AuthorKind.SYSTEM, AuthorKind.ASSISTANT)
        or "input_ids" in (message.integration or {})
        or message.system_event is not None
    ):
        raise _refused("message.not_takeable", "This message can't be taken out of here")


async def written_out(
    session: AsyncSession, principal: Principal, message: Message
) -> tuple[str, str]:
    """The text of a message with its references written out, and the name of its author."""
    ids = mentioned_users(message.mentions)
    if message.author_id is not None:
        ids.add(message.author_id)
    names = await people.names(session, principal, ids)
    author = names.get(message.author_id) if message.author_id else None
    if author is None:
        author = str((message.integration or {}).get("name") or "")
    if from_slack(message.integration):
        author = f"{author} (Slack)"
    workspace_id = await session.scalar(
        select(Conversation.workspace_id).where(Conversation.id == message.conversation_id)
    )
    names |= invited_names(message.mentions)
    names |= await groups.names(session, workspace_id, message.mentions)
    return with_names(message.body, names), author


async def forward(
    session: AsyncSession,
    principal: Principal,
    message: Message,
    source: ConversationAccess,
    conversation_id: uuid.UUID,
    note: str = "",
) -> Message:
    """Post in another conversation a message that quotes this one."""
    _require_takeable(message)
    target = await require_access(session, principal, conversation_id)
    origin, place = source.conversation, target.conversation
    if place.id == origin.id:
        raise _refused("message.forward_same", "It is already in this conversation")
    if place.workspace_id != origin.workspace_id:
        raise _refused("message.forward_elsewhere", "It stays in its workspace")
    if (
        origin.level_rank is not None
        and place.level_rank is not None
        and place.level_rank < origin.level_rank
    ):
        raise _refused(
            "message.forward_lower", "The other conversation is less confidential than this one"
        )
    if message.forwarded and not message.body:
        quote = dict(message.forwarded)
        original = message.forwarded_from_id or message.id
    else:
        text, author = await written_out(session, principal, message)
        files = await session.scalar(
            select(func.count()).where(MessageAttachment.message_id == message.id)
        )
        original = message.id
        quote = {
            "author_id": str(message.author_id) if message.author_id else None,
            "author_name": author,
            "body": text,
            "created_at": message.created_at.isoformat(),
            "files": files or 0,
        }
    return await post_message(session, target, body=note, forwarded=Forwarded(original, quote))


def _with_links(text: str) -> str:
    """The pages a message refers to as links, which each reader opens with their own access."""
    return _PAGE.sub(lambda match: f"[/pages/{match.group(1)}](/pages/{match.group(1)})", text)


def _title(text: str) -> str:
    line = next((line.strip(" #>*-") for line in text.splitlines() if line.strip(" #>*-")), "")
    return line if len(line) <= 120 else line[:117].rstrip() + "..."


async def make_row(
    session: AsyncSession,
    principal: Principal,
    message: Message,
    source: ConversationAccess,
    database_id: uuid.UUID,
    *,
    title: str = "",
    values: Mapping[str, Any] | None = None,
    template_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Make a row from a message: its page quotes the message and links to it, and the
    message shows the row to those who read it."""
    _require_takeable(message)
    found = await get_database(session, principal, database_id, Role.EDITOR)
    if found.page.workspace_id != source.conversation.workspace_id:
        raise _refused("message.row_elsewhere", "Choose a database of the same workspace")
    text, author = await written_out(session, principal, message)
    if message.forwarded and not text:
        text, author = message.forwarded["body"] or "", shown_name(message.forwarded["author_name"])
    level = source.conversation.level_rank
    row_id = await rows.create_row(
        session,
        principal,
        found,
        title=(title.strip() or _title(text))[:MAX_ROW_TITLE],
        values=values,
        level_rank=max(level, found.page.level_rank) if level is not None else None,
        template_id=template_id,
    )
    quote = "\n".join(f"> {line}" for line in (_with_links(text) or "...").splitlines())
    address = f"/messages/{message.conversation_id}?message={message.id}"
    day = message.created_at.strftime("%d/%m/%Y")
    page = await session.get_one(Page, row_id)
    doc = document.load(await session.scalar(select(Page.state).where(Page.id == row_id)))
    document.append_content(
        doc, markdown_to_page_content(f"{quote}\n\n[{author or 'Message'}, {day}]({address})")
    )
    plain, snapshot = document.derive(doc)
    await pages.store_content(
        session,
        page.id,
        state=doc.get_update(),
        text=plain,
        snapshot=snapshot,
        editor_id=found.access.user_id,
    )
    session.add(MessageRow(message_id=message.id, row_id=row_id, created_by_id=principal.user_id))
    await session.flush()
    await publish_update(session, source.conversation, message)
    return row_id
