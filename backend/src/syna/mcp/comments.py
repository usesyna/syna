"""Discussions on pages and memory items, through the comment service."""

from typing import Annotated, Literal

from pydantic import Field
from sqlalchemy import select

from syna.comments import service, targets
from syna.comments.models import Comment, CommentThread
from syna.comments.schemas import MAX_BODY_CHARACTERS, MAX_BODY_NODES, CommentOut, CommentThreadOut
from syna.comments.targets import Target
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    ToolError,
    _audit_write,
    _lines,
    tool,
)
from syna.memory.models import MemoryItem
from syna.pages.models import Page


class CommentTarget(Arguments):
    target_type: Literal["page", "memory_item"]
    target_id: Id


class ListThreads(CommentTarget):
    status: service.Status = "open"
    limit: int = Field(default=20, ge=1, le=100)
    cursor: Id | None = None


class ThreadRef(Arguments):
    thread_id: Id


class ReadThread(ThreadRef):
    limit: int = Field(default=20, ge=1, le=100)
    cursor: Id | None = Field(default=None, description="Continue after this comment id.")


Body = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_BODY_CHARACTERS,
        description="Plain text; newlines are preserved.",
    ),
]


def _body(text: str) -> list[dict]:
    nodes = []
    for index, line in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n")):
        if index:
            nodes.append({"type": "hardBreak"})
        if line:
            nodes.append({"type": "text", "text": line})
    if not text.strip() or len(nodes) > MAX_BODY_NODES:
        raise ToolError("request.invalid", "A comment needs text and at most 500 inline nodes.")
    return nodes


def _follow(call: Call, target: Target) -> None:
    # The resolver reads columns. Keep the target and its visibility in the final check.
    model = Page if target.type == "page" else MemoryItem
    call.authorization.follow(
        model,
        target.id,
        project_id=target.project_id,
        audience_id=target.audience_id,
        level_rank=target.level_rank,
        trashed_at=None,
    )

    async def recheck() -> None:
        if not await targets.find(call.session, call.principal, target.type, [target.id]):
            raise ToolError("comment_target.not_found", "There is nothing to comment on here.")

    call.authorization.guard(recheck)


def _recheck_threads(call: Call, threads: list[CommentThreadOut]) -> None:
    call.authorization.recheck(
        select(
            CommentThread.id,
            CommentThread.target_id,
            CommentThread.target_type,
            CommentThread.quote,
            CommentThread.block_id,
            CommentThread.last_activity_at,
            CommentThread.resolved_at,
        ).where(CommentThread.id.in_([t.id for t in threads])),
        [
            (
                t.id,
                t.target_id,
                t.target_type,
                t.quote,
                t.block_id,
                t.last_activity_at,
                t.resolved_at,
            )
            for t in threads
        ],
        "busy",
    )
    comments = [comment for thread in threads for comment in thread.comments]
    call.authorization.recheck(
        select(
            Comment.id, Comment.thread_id, Comment.deleted_at.is_not(None), Comment.edited_at
        ).where(Comment.id.in_([c.id for c in comments])),
        [(c.id, c.thread_id, c.deleted, c.edited_at) for c in comments],
        "busy",
    )


def _comment_line(comment: CommentOut) -> str:
    parts = []
    for node in comment.body or []:
        match node.type:
            case "text":
                parts.append(node.text)
            case "hardBreak":
                parts.append("\n")
            case "userMention":
                parts.append(f"@{node.attrs.userId}")
            case "pageMention":
                parts.append(f"[page mention: {node.attrs.pageId}]")
            case "memoryCitation":
                parts.append(f"[memory citation: {node.attrs.itemId}]")
    body = "(deleted)" if comment.deleted else "".join(parts)
    author = comment.author.name if comment.author else "(deleted account)"
    if comment.agent is not None and not comment.deleted:
        author += " (written by an agent)"
    reactions = " ".join(f"{r.emoji} {r.count}" for r in comment.reactions)
    return f"  {author} (comment={comment.id}): {body}" + (f" [{reactions}]" if reactions else "")


def _thread_text(thread: CommentThreadOut) -> str:
    anchor = f" block={thread.block_id}" if thread.block_id else ""
    if thread.quote:
        anchor = f" quoted passage: {thread.quote}"
    return "\n".join(
        [
            f"- {thread.status} thread={thread.id}{anchor} ({thread.comment_count} comments)",
            *(_comment_line(c) for c in thread.comments),
        ]
    )


@tool(
    "list_comment_threads",
    ListThreads,
    target="comment_target",
    description=(
        "List a readable page or memory item's threads, newest first. Filter by status and "
        "continue with next_cursor. Use get_comment_thread to read replies."
    ),
)
async def list_comment_threads(call: Call, args: ListThreads) -> Outcome:
    target = await service.get_target(
        call.session, call.principal, args.target_type, args.target_id
    )
    _follow(call, target)
    threads, cursor = await service.list_threads(
        call.session,
        call.principal,
        target,
        status_=args.status,
        cursor=args.cursor,
        limit=args.limit,
    )
    items, _ = await service.threads_out(
        call.session, call.principal, target, threads, comments_limit=1
    )
    names = await Names.load(call.session, [target.workspace_id])
    level = names.level(target.workspace_id, target.level_rank)
    level_name = names.level_name(target.workspace_id, target.level_rank)
    _recheck_threads(call, items)
    lines = [_thread_text(item) for item in items]
    if cursor:
        lines.append(f"More: cursor={cursor}")
    return Outcome(
        {
            "items": [item.model_dump(mode="json") for item in items],
            "next_cursor": cursor,
            "level": level,
        },
        _lines(
            f"Threads on {target.title or '(untitled)'} [{level_name}]:",
            lines,
            "No matching threads.",
        ),
    )


@tool(
    "get_comment_thread",
    ReadThread,
    target="comment_thread",
    description=(
        "Read a thread and its comments, oldest first, including reactions. Pass next_cursor "
        "to continue."
    ),
)
async def get_comment_thread(call: Call, args: ReadThread) -> Outcome:
    thread, target = await service.get_thread(call.session, call.principal, args.thread_id)
    _follow(call, target)
    out, _ = await service.thread_out(
        call.session, call.principal, thread, target, comments_limit=0
    )
    comments, cursor = await service.list_comments(
        call.session, call.principal, thread, after=args.cursor, limit=args.limit
    )
    out.comments = await service.comments_out(call.session, call.principal, target, comments)
    _recheck_threads(call, [out])
    out.more_comments = cursor is not None
    names = await Names.load(call.session, [target.workspace_id])
    level_name = names.level_name(target.workspace_id, target.level_rank)
    return Outcome(
        {
            "thread": out.model_dump(mode="json"),
            "next_cursor": cursor,
            "level": names.level(target.workspace_id, target.level_rank),
        },
        f"{target.title or '(untitled)'} [{level_name}]\n"
        + _thread_text(out)
        + (f"\nMore: cursor={cursor}" if cursor else ""),
    )


class CreateThread(CommentTarget):
    body: Body
    block_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Anchor to this page block; omit for the whole target.",
    )


async def _written(
    call: Call, target: Target, thread: CommentThread, text: str, *, comment_id: Id | None = None
) -> Outcome:
    _follow(call, target)
    await _audit_write(
        call,
        workspace_id=target.workspace_id,
        target_type=target.type,
        target_id=target.id,
        thread_id=str(thread.id),
        comment_id=str(comment_id) if comment_id else None,
    )
    result = {"thread_id": thread.id}
    if comment_id:
        result["comment_id"] = comment_id
    return Outcome(
        result, f"{text} thread={thread.id}" + (f" comment={comment_id}" if comment_id else "")
    )


@tool(
    "create_comment_thread",
    CreateThread,
    replay={"thread_id": "comment_thread"},
    target="comment_target",
    writes=True,
    description=(
        "Open a discussion on a readable page or memory item with a plain-text comment. Supply "
        "block_id to anchor it to a whole page block. Viewers may comment."
    ),
)
async def create_comment_thread(call: Call, args: CreateThread) -> Outcome:
    target = await service.get_target(
        call.session, call.principal, args.target_type, args.target_id, lock=True
    )
    thread, _ = await service.create_thread(
        call.session,
        call.principal,
        target,
        body=_body(args.body),
        quote=None,
        block_id=args.block_id,
    )
    return await _written(call, target, thread, "Opened")


class Reply(ThreadRef):
    body: Body


@tool(
    "reply_to_comment_thread",
    Reply,
    replay={"thread_id": "comment_thread", "comment_id": "comment"},
    target="comment_thread",
    writes=True,
    description="Reply with plain text. A reply reopens a resolved thread.",
)
async def reply_to_comment_thread(call: Call, args: Reply) -> Outcome:
    thread, target = await service.get_thread(
        call.session, call.principal, args.thread_id, lock=True
    )
    comment, _ = await service.reply(call.session, call.principal, thread, target, _body(args.body))
    return await _written(call, target, thread, "Replied to", comment_id=comment.id)


class Resolve(ThreadRef):
    resolved: bool


@tool(
    "resolve_comment_thread",
    Resolve,
    target="comment_thread",
    writes=True,
    description=(
        "Resolve a thread, or reopen it with resolved=false. Requires its author or an editor "
        "of the target."
    ),
)
async def resolve_comment_thread(call: Call, args: Resolve) -> Outcome:
    thread, target = await service.get_thread(
        call.session, call.principal, args.thread_id, lock=True
    )
    await service.set_resolved(call.session, call.principal, thread, target, args.resolved)
    return await _written(call, target, thread, "Resolved" if args.resolved else "Reopened")


class EditComment(Arguments):
    comment_id: Id
    body: Body


@tool(
    "edit_comment",
    EditComment,
    target="comment",
    writes=True,
    description="Replace the text of one of your own comments. Other readers see it as edited.",
)
async def edit_comment(call: Call, args: EditComment) -> Outcome:
    comment, thread, target = await service.get_comment(
        call.session, call.principal, args.comment_id
    )
    await service.edit(call.session, call.principal, comment, thread, target, _body(args.body))
    return await _written(call, target, thread, "Edited comment in", comment_id=comment.id)


class React(Arguments):
    comment_id: Id
    emoji: str = Field(min_length=1, max_length=32, pattern=r"^\S+$")
    add: bool = Field(default=True, description="False removes your reaction.")


@tool(
    "react_to_comment",
    React,
    target="comment",
    writes=True,
    description=(
        "Add or remove your emoji reaction to a readable comment. Repeating the action is harmless."
    ),
)
async def react_to_comment(call: Call, args: React) -> Outcome:
    comment, thread, target = await service.get_comment(
        call.session, call.principal, args.comment_id
    )
    await service.react(call.session, call.principal, comment, args.emoji, add=args.add)
    return await _written(call, target, thread, "Updated reaction in", comment_id=comment.id)
