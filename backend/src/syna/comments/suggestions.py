"""Suggested edits of a page: a comment thread on a block that carries the change proposed.

Whoever can read a page may suggest, as they may comment; the page changes only when an
editor accepts. Being a thread, a suggestion is discussed, notified and purged as one. The
change is made of one top-level block: new text for it, text after it, or its removal. It is
kept as Markdown, with the block as it read then: once the block reads otherwise, the
suggestion can no longer be accepted.
"""

import uuid
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, datetime
from typing import Any

from pycrdt import Doc
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.comments import service
from syna.comments.models import (
    CommentSuggestion,
    CommentThread,
    SuggestionAction,
    SuggestionStatus,
)
from syna.comments.schemas import CommentSuggestionOut, CommentUser, SuggestionSource
from syna.comments.targets import Target
from syna.errors import ApiError
from syna.mcp import content
from syna.memory import access
from syna.memory.models import MemoryItem
from syna.pages import document, reading
from syna.pages import service as pages
from syna.pages.models import DOCUMENT_KINDS, Page
from syna.pages.realtime import DocumentTooLarge, PageGone, rooms
from syna.permissions import Principal, Role

type Json = dict[str, Any]

# What Markdown writes back as it was: a block holding anything else cannot be rewritten.
_TEXT = {
    "paragraph",
    "heading",
    "quote",
    "callout",
    "bulletListItem",
    "numberedListItem",
    "checkListItem",
    "toggleListItem",
    "codeBlock",
    "table",
}
# How a block looks, which its Markdown does not say.
_LOOK = ("textColor", "backgroundColor", "textAlignment")


def _not_found() -> ApiError:
    return ApiError(
        404, "suggestion.block_not_found", "The page has no top-level block with this id"
    )


def _stale() -> ApiError:
    return ApiError(
        409, "suggestion.stale", "The block changed since: suggest the edit again on its new text"
    )


def _decided() -> ApiError:
    return ApiError(409, "suggestion.decided", "This suggestion was already decided")


def _markdown(block: Json) -> str:
    """The block as Markdown, whatever it points to: the same text for everybody."""
    doc = {"type": "doc", "content": [{"type": "blockGroup", "content": [block]}]}
    items, mentioned = content.references(doc)
    return content.to_markdown(doc, dict.fromkeys(items), dict.fromkeys(mentioned)).strip("\n")


def _is_text(block: Json) -> bool:
    return (
        all(
            body.get("type") in _TEXT
            for node in document.nodes({"type": "doc", "content": [block]})
            if node.get("type") == "blockContainer"
            for body in (node.get("content") or [])[:1]
        )
        and block.get("type") == "blockContainer"
    )


async def _addresses(
    session: AsyncSession, principal: Principal, texts: Collection[str | None]
) -> set[str]:
    """The ``syna://`` addresses in the texts that the principal cannot open."""
    found: dict[str, set[uuid.UUID]] = {"page": set(), "memory": set()}
    for text in texts:
        for kind, target in content.ADDRESS.findall(text or ""):
            try:
                found[kind].add(uuid.UUID(target))
            except ValueError:
                continue
    readable: set[uuid.UUID] = set()
    if found["page"]:
        readable |= set(
            await session.scalars(
                pages.visible_pages(principal)
                .with_only_columns(Page.id)
                .where(Page.id.in_(found["page"]), Page.trashed_at.is_(None))
            )
        )
    if found["memory"]:
        scope = permissions.access_scope_cte(principal)
        readable |= set(
            await session.scalars(
                select(MemoryItem.id)
                .join(scope, access.readable(principal, scope))
                .where(MemoryItem.id.in_(found["memory"]))
            )
        )
    return {
        f"syna://{kind}/{target}"
        for kind, targets in found.items()
        for target in targets
        if target not in readable
    }


def _without(text: str | None, hidden: set[str]) -> str | None:
    if text is None or not hidden:
        return text
    return content.ADDRESS.sub(
        lambda found: "" if found.group(0).lower() in hidden else found.group(0), text
    )


async def _block(session: AsyncSession, target: Target, block_id: str) -> Json:
    if target.type != "page" or target.kind not in DOCUMENT_KINDS:
        raise ApiError(409, "suggestion.not_text", "Only the text of a page takes suggestions")
    # What people are typing right now, too.
    await rooms.flush(target.id)
    snapshot = (await reading.content(session, target.id)).snapshot
    for node in document.top_level_nodes(snapshot or {}):
        if (node.get("attrs") or {}).get("id") == block_id:
            return node
    raise _not_found()


async def source(
    session: AsyncSession, principal: Principal, target: Target, block_id: str
) -> SuggestionSource:
    """The text a person starts from. Without it the block cannot be rewritten: it holds
    more than text, or a link to something they cannot open."""
    block = await _block(session, target, block_id)
    markdown = _markdown(block)
    if not _is_text(block) or await _addresses(session, principal, [markdown]):
        return SuggestionSource(markdown=None)
    return SuggestionSource(markdown=markdown)


async def create(
    session: AsyncSession,
    principal: Principal,
    target: Target,
    *,
    block_id: str,
    action: SuggestionAction,
    markdown: str | None,
    before: str | None = None,
    note: list[Json] | None = None,
) -> tuple[CommentThread, list[CommentUser]]:
    """Open a thread with a suggested edit. ``before``: the text the person started from."""
    block = await _block(session, target, block_id)
    current = _markdown(block)
    if action is SuggestionAction.REPLACE:
        if (await source(session, principal, target, block_id)).markdown is None:
            raise ApiError(
                409, "suggestion.not_text", "This block holds more than text you can rewrite"
            )
        if markdown is not None and markdown.strip() == current.strip():
            raise ApiError(409, "suggestion.unchanged", "The suggestion changes nothing")
    if before is not None and before != current:
        raise _stale()
    attachments: set[uuid.UUID] = set()
    if markdown is not None:
        # The files the author may show: accepting never adds one they could not read.
        written = await content.from_markdown_for(session, principal, target.workspace_id, markdown)
        attachments = document.attachment_ids(written)
    thread, hidden = await service.create_thread(
        session, principal, target, body=note or [], quote=None, block_id=block_id
    )
    session.add(
        CommentSuggestion(
            thread_id=thread.id,
            action=action,
            before=current,
            after=markdown,
            attachment_ids=sorted(attachments),
        )
    )
    await session.flush()
    return thread, hidden


async def out(
    session: AsyncSession,
    principal: Principal,
    target: Target,
    threads: Collection[CommentThread],
) -> dict[uuid.UUID, CommentSuggestionOut]:
    rows = list(
        await session.scalars(
            select(CommentSuggestion)
            .where(CommentSuggestion.thread_id.in_([thread.id for thread in threads]))
            .execution_options(populate_existing=True)
        )
    )
    hidden = await _addresses(
        session, principal, [text for row in rows for text in (row.before, row.after)]
    )
    return {
        row.thread_id: CommentSuggestionOut(
            action=row.action,
            status=row.status,
            before=_without(row.before, hidden) or "",
            after=_without(row.after, hidden),
            can_accept=row.status is SuggestionStatus.OPEN and target.role.at_least(Role.EDITOR),
        )
        for row in rows
    }


async def get(
    session: AsyncSession, principal: Principal, thread_id: uuid.UUID, *, lock: bool = False
) -> tuple[CommentSuggestion, CommentThread, Target]:
    thread, target = await service.get_thread(session, principal, thread_id, lock=lock)
    suggestion = await session.scalar(
        select(CommentSuggestion)
        .where(CommentSuggestion.thread_id == thread.id)
        .execution_options(populate_existing=True)
    )
    if suggestion is None:
        raise ApiError(404, "suggestion.not_found", "This thread carries no suggestion")
    return suggestion, thread, target


async def _close(
    session: AsyncSession,
    principal: Principal,
    suggestion: CommentSuggestion,
    thread: CommentThread,
    target: Target,
    status: SuggestionStatus,
) -> None:
    suggestion.status = status
    suggestion.decided_at = datetime.now(UTC)
    suggestion.decided_by_id = principal.user_id
    await session.flush()
    await service.set_resolved(session, principal, thread, target, True)


async def reject(session: AsyncSession, principal: Principal, thread_id: uuid.UUID) -> Target:
    """Turn a suggestion down (an editor) or take it back (who made it)."""
    suggestion, thread, target = await get(session, principal, thread_id, lock=True)
    if suggestion.status is not SuggestionStatus.OPEN:
        raise _decided()
    service.require_can_resolve(principal, thread, target)
    await _close(session, principal, suggestion, thread, target, SuggestionStatus.REJECTED)
    return target


def _keep_look(old: Json, new: list[Json], block_id: str) -> None:
    """The first new block takes the place of the old one: its id, and its look when it is
    still the same kind of block."""
    if not new or new[0].get("type") != "blockContainer":
        return
    first = new[0]
    first["attrs"] = {**(first.get("attrs") or {}), "id": block_id}
    was, now = ((node.get("content") or [{}])[0] for node in (old, first))
    if was.get("type") != now.get("type"):
        return
    look = {key: value for key, value in (was.get("attrs") or {}).items() if key in _LOOK}
    now["attrs"] = {**(now.get("attrs") or {}), **look}


def acceptance(
    principal: Principal, thread_id: uuid.UUID
) -> Callable[[AsyncSession, Doc], Awaitable[None]]:
    """The change of the page that accepts a suggestion, for ``rooms.write``: the page, the
    suggestion and its thread change in one transaction, or none does."""

    async def change(session: AsyncSession, doc: Doc) -> None:
        _, _, target = await get(session, principal, thread_id)
        found = await pages.get_page(session, principal, target.id, Role.EDITOR, in_trash=False)
        suggestion, thread, target = await get(session, principal, thread_id, lock=True)
        if suggestion.status is not SuggestionStatus.OPEN:
            raise _decided()
        block_id = thread.block_id or ""
        try:
            old = document.top_level_block(doc, block_id)
        except document.AnchorError:
            raise _not_found() from None
        if suggestion.action is not SuggestionAction.INSERT_AFTER and (
            _markdown(old) != suggestion.before
        ):
            raise _stale()
        if suggestion.action is SuggestionAction.DELETE:
            document.delete_block(doc, block_id)
        else:
            markdown = suggestion.after or ""
            allowed = await content.readable_attachments(
                session, principal, found.page.workspace_id, markdown
            )
            written = content.from_markdown(markdown, set(allowed) & set(suggestion.attachment_ids))
            if suggestion.action is SuggestionAction.REPLACE:
                _keep_look(old, document.top_level_nodes(written), block_id)
                document.replace_block(doc, block_id, written)
            else:
                document.insert_after_block(doc, block_id, written)
        await _close(session, principal, suggestion, thread, target, SuggestionStatus.ACCEPTED)

    return change


async def accept(session: AsyncSession, principal: Principal, thread_id: uuid.UUID) -> None:
    """Make the suggested edit, as an edit of who accepts it."""
    _, _, target = await get(session, principal, thread_id)
    page_id = target.id
    await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    # The room writes in a transaction of its own.
    await session.commit()
    try:
        await rooms.write(
            page_id,
            None,
            editor_id=principal.user_id,
            draft_change=acceptance(principal, thread_id),
            agent_revision=pages.AgentRevision.for_token(principal),
        )
    except DocumentTooLarge as too_large:
        raise ApiError(413, "page.too_large", "The page would be too large") from too_large
    except PageGone:
        raise ApiError(404, "comment_thread.not_found", "Not found") from None
