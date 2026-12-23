"""Comment threads on pages and memory items."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from syna.auth.principal import PrincipalDep
from syna.comments import service, suggestions
from syna.comments.schemas import (
    CommentAnchor,
    CommentAnchorWrite,
    CommentBlockAnchor,
    CommentCount,
    CommentPage,
    CommentPosted,
    CommentThreadCreate,
    CommentThreadCreated,
    CommentThreadDetail,
    CommentThreadPage,
    CommentWrite,
    MyCommentThreadPage,
    SuggestionCreate,
    SuggestionSource,
)
from syna.db import SessionDep
from syna.errors import responses

router = APIRouter(tags=["comments"])


def _body(payload: CommentThreadCreate | CommentWrite) -> list[dict]:
    return payload.model_dump(mode="json")["body"]


Emoji = Annotated[str, Path(min_length=1, max_length=32, pattern=r"^\S+$")]


@router.get("/comment-threads", responses=responses(404, 422))
async def list_comment_threads(
    principal: PrincipalDep,
    session: SessionDep,
    target_type: Annotated[str, Query(description="`page` or `memory_item`.")],
    target_id: uuid.UUID,
    status_: Annotated[service.Status, Query(alias="status")] = "open",
    cursor: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    comments_limit: Annotated[
        int, Query(ge=1, le=100, description="Comments returned with each thread.")
    ] = 20,
) -> CommentThreadPage:
    """Threads of a target, newest first. 404 when the caller cannot read the target."""
    target = await service.get_target(session, principal, target_type, target_id)
    threads, next_cursor = await service.list_threads(
        session, principal, target, status_=status_, cursor=cursor, limit=limit
    )
    items, references = await service.threads_out(
        session, principal, target, threads, comments_limit=comments_limit
    )
    return CommentThreadPage(items=items, next_cursor=next_cursor, references=references)


@router.get("/comment-threads/counts")
async def count_comment_threads(
    principal: PrincipalDep,
    session: SessionDep,
    target_type: str,
    target_id: Annotated[list[uuid.UUID], Query(min_length=1, max_length=200)],
) -> list[CommentCount]:
    """Open and resolved threads per target. Targets the caller cannot read are left out."""
    return await service.count_threads(session, principal, target_type, target_id)


@router.get("/comment-threads/mine", responses=responses(404))
async def list_my_comment_threads(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    status_: Annotated[service.Status, Query(alias="status")] = "open",
    cursor: Annotated[
        uuid.UUID | None, Query(description="`next_cursor` of the last page.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MyCommentThreadPage:
    """Threads the caller opened, replied to or was mentioned in, latest activity first, with
    the title of what they are on, the last comment and what the caller has not read."""
    return await service.my_threads(
        session, principal, workspace_id=workspace_id, status_=status_, cursor=cursor, limit=limit
    )


@router.post(
    "/comment-threads", status_code=status.HTTP_201_CREATED, responses=responses(404, 409, 422)
)
async def create_comment_thread(
    payload: CommentThreadCreate, principal: PrincipalDep, session: SessionDep
) -> CommentThreadCreated:
    """Open a thread on a target, on the whole of it or on a passage.

    Anyone who can read the target may comment, viewers included. For a
    passage of a page, the editor marks it with ``commentAnchor`` (see
    ``syna.pages.document``) using the thread id; choosing ``id`` lets it write
    the mark before this call.
    """
    target = await service.get_target(
        session, principal, payload.target_type, payload.target_id, lock=True
    )
    thread, hidden = await service.create_thread(
        session,
        principal,
        target,
        body=_body(payload),
        quote=payload.anchor.quote if isinstance(payload.anchor, CommentAnchor) else None,
        block_id=payload.anchor.block_id
        if isinstance(payload.anchor, CommentBlockAnchor)
        else None,
        thread_id=payload.id,
    )
    await session.commit()
    out, references = await service.thread_out(session, principal, thread, target)
    return CommentThreadCreated(thread=out, references=references, mentioned_without_access=hidden)


@router.post("/comment-threads/{thread_id}/anchor", responses=responses(403, 404, 409, 413))
async def anchor_comment_thread(
    thread_id: uuid.UUID, payload: CommentAnchorWrite, principal: PrincipalDep, session: SessionDep
) -> CommentThreadDetail:
    """Mark the passage of a thread in the page, for someone who can only view it.

    Whoever opened the thread asks, with the block and the range of the passage they
    quoted (`quote` of the thread must be the text there: 409
    `comment_thread.anchor_mismatch` otherwise, when the page changed meanwhile). The server
    writes the anchor mark through its own write path and changes nothing else in the page.
    Doing it again changes nothing.
    """
    thread, target = await service.get_thread(session, principal, thread_id)
    await service.anchor_thread(
        session,
        principal,
        thread,
        target,
        block_id=payload.block_id,
        start=payload.start,
        end=payload.end,
    )
    await session.commit()
    thread, target = await service.get_thread(session, principal, thread_id)
    out, references = await service.thread_out(session, principal, thread, target)
    return CommentThreadDetail(thread=out, references=references)


@router.post(
    "/comment-threads/{thread_id}/read",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def mark_comment_thread_read(
    thread_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """The caller has read the thread: its comments written so far are no longer unread."""
    thread, _ = await service.get_thread(session, principal, thread_id)
    await service.mark_read(session, principal, thread)
    await session.commit()


@router.get("/comment-threads/{thread_id}", responses=responses(404))
async def get_comment_thread(
    thread_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> CommentThreadDetail:
    thread, target = await service.get_thread(session, principal, thread_id)
    out, references = await service.thread_out(session, principal, thread, target)
    return CommentThreadDetail(thread=out, references=references)


@router.get("/comment-threads/{thread_id}/comments", responses=responses(404))
async def list_comments(
    thread_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    after: Annotated[uuid.UUID | None, Query(description="The last comment already shown.")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> CommentPage:
    """Comments of a thread, oldest first, deleted ones as tombstones."""
    thread, target = await service.get_thread(session, principal, thread_id)
    comments, next_cursor = await service.list_comments(
        session, principal, thread, after=after, limit=limit
    )
    return CommentPage(
        items=await service.comments_out(session, principal, target, comments),
        next_cursor=next_cursor,
        references=await service.references(session, principal, target, comments),
    )


@router.post(
    "/comment-threads/{thread_id}/comments",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 422),
)
async def reply_to_comment_thread(
    thread_id: uuid.UUID, payload: CommentWrite, principal: PrincipalDep, session: SessionDep
) -> CommentPosted:
    """Reply in a thread. Replying to a resolved thread opens it again."""
    thread, target = await service.get_thread(session, principal, thread_id, lock=True)
    comment, hidden = await service.reply(session, principal, thread, target, _body(payload))
    await session.commit()
    comments = await service.comments_out(session, principal, target, [comment])
    return CommentPosted(
        comment=comments[0],
        references=await service.references(session, principal, target, [comment]),
        mentioned_without_access=hidden,
    )


async def _set_resolved(
    thread_id: uuid.UUID, principal: PrincipalDep, session: SessionDep, resolved: bool
) -> CommentThreadDetail:
    thread, target = await service.get_thread(session, principal, thread_id, lock=True)
    await service.set_resolved(session, principal, thread, target, resolved)
    await session.commit()
    out, references = await service.thread_out(session, principal, thread, target)
    return CommentThreadDetail(thread=out, references=references)


@router.post("/comment-threads/{thread_id}/resolve", responses=responses(403, 404))
async def resolve_comment_thread(
    thread_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> CommentThreadDetail:
    """Resolve a thread: who opened it, or an editor of the target."""
    return await _set_resolved(thread_id, principal, session, True)


@router.post("/comment-threads/{thread_id}/reopen", responses=responses(403, 404))
async def reopen_comment_thread(
    thread_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> CommentThreadDetail:
    return await _set_resolved(thread_id, principal, session, False)


@router.get("/pages/{page_id}/suggestion-source", responses=responses(404, 409))
async def read_suggestion_source(
    page_id: uuid.UUID,
    block_id: Annotated[str, Query(min_length=1, max_length=64)],
    principal: PrincipalDep,
    session: SessionDep,
) -> SuggestionSource:
    """The text of a top-level block, to suggest an edit of it."""
    target = await service.get_target(session, principal, "page", page_id)
    return await suggestions.source(session, principal, target, block_id)


@router.post(
    "/pages/{page_id}/suggestions",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 422),
)
async def suggest_edit(
    page_id: uuid.UUID, payload: SuggestionCreate, principal: PrincipalDep, session: SessionDep
) -> CommentThreadCreated:
    """Suggest an edit of a block. Anyone who can read the page may; the page stays as it is
    until an editor accepts."""
    target = await service.get_target(session, principal, "page", page_id, lock=True)
    thread, hidden = await suggestions.create(
        session,
        principal,
        target,
        block_id=payload.block_id,
        action=payload.action,
        markdown=payload.markdown,
        before=payload.before,
        note=payload.model_dump(mode="json")["note"],
    )
    await session.commit()
    out, references = await service.thread_out(session, principal, thread, target)
    return CommentThreadCreated(thread=out, references=references, mentioned_without_access=hidden)


@router.post(
    "/comment-threads/{thread_id}/suggestion/accept", responses=responses(403, 404, 409, 413)
)
async def accept_suggestion(
    thread_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> CommentThreadDetail:
    """Make the suggested edit in the page and resolve the thread. Editors of the page."""
    await suggestions.accept(session, principal, thread_id)
    thread, target = await service.get_thread(session, principal, thread_id)
    out, references = await service.thread_out(session, principal, thread, target)
    return CommentThreadDetail(thread=out, references=references)


@router.post("/comment-threads/{thread_id}/suggestion/reject", responses=responses(403, 404, 409))
async def reject_suggestion(
    thread_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> CommentThreadDetail:
    """Turn the suggestion down, or take one's own back. The page stays as it is."""
    await suggestions.reject(session, principal, thread_id)
    await session.commit()
    thread, target = await service.get_thread(session, principal, thread_id)
    out, references = await service.thread_out(session, principal, thread, target)
    return CommentThreadDetail(thread=out, references=references)


@router.patch("/comments/{comment_id}", responses=responses(403, 404, 422))
async def update_comment(
    comment_id: uuid.UUID, payload: CommentWrite, principal: PrincipalDep, session: SessionDep
) -> CommentPosted:
    """Change the text of one's own comment. It is shown as edited."""
    comment, thread, target = await service.get_comment(session, principal, comment_id)
    hidden = await service.edit(session, principal, comment, thread, target, _body(payload))
    await session.commit()
    comments = await service.comments_out(session, principal, target, [comment])
    return CommentPosted(
        comment=comments[0],
        references=await service.references(session, principal, target, [comment]),
        mentioned_without_access=hidden,
    )


@router.delete(
    "/comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def delete_comment(
    comment_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Delete one's own comment; admins of the project can delete any.

    The first comment of a thread with replies stays as a tombstone.
    """
    comment, thread, target = await service.get_comment(session, principal, comment_id)
    await service.delete_comment(session, principal, comment, thread, target)
    await session.commit()


@router.put(
    "/comments/{comment_id}/reactions/{emoji}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def add_comment_reaction(
    comment_id: uuid.UUID, emoji: Emoji, principal: PrincipalDep, session: SessionDep
) -> None:
    comment, _, _ = await service.get_comment(session, principal, comment_id)
    await service.react(session, principal, comment, emoji, add=True)
    await session.commit()


@router.delete(
    "/comments/{comment_id}/reactions/{emoji}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def remove_comment_reaction(
    comment_id: uuid.UUID, emoji: Emoji, principal: PrincipalDep, session: SessionDep
) -> None:
    comment, _, _ = await service.get_comment(session, principal, comment_id)
    await service.react(session, principal, comment, emoji, add=False)
    await session.commit()
