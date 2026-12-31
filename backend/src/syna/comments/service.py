"""Comment threads: reading them through their target, writing, notifying and forgetting.

Functions add and flush; the caller commits. Every function that returns or
changes a thread first resolves its target for the caller (``targets.find``):
whoever cannot read the target now gets 404 for the thread, its comments and
its count, exactly as if it did not exist.

Notifications are events (``syna.events``) whose payload carries ids only and
``recipient_ids`` already limited to the people who can read the target:

* ``comment_thread.create``: a thread was opened; recipients: who created the target.
* ``comment.reply``: recipients: who took part in the thread (opened it or commented).
* ``comment.mention``: recipients: the people newly mentioned in a comment.
* ``comment_thread.resolve`` / ``comment_thread.reopen``: recipients: the participants.

A person is notified once per comment: a mention wins over the other reasons.
``comment.edit`` and ``comment.delete`` (audited) carry no recipients.
"""

import uuid
from collections.abc import Collection, Iterable
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import status
from pycrdt import Doc
from sqlalchemy import Select, and_, delete, exists, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions, realtime
from syna.agents.models import Agent
from syna.comments import targets
from syna.comments.models import (
    Comment,
    CommentAgent,
    CommentReaction,
    CommentThread,
    CommentThreadRead,
)
from syna.comments.schemas import (
    CommentCitedItem,
    CommentCount,
    CommentOut,
    CommentReactionCount,
    CommentReferences,
    CommentThreadOut,
    CommentUser,
    MyCommentThread,
    MyCommentThreadPage,
)
from syna.comments.targets import Target
from syna.databases import invited
from syna.db import matches_ids
from syna.errors import ApiError, raise_on_unique
from syna.memory import access
from syna.memory.models import MemoryItem, MemoryKind
from syna.memory.schemas import RelatedItem
from syna.pages import document
from syna.pages.models import Page
from syna.pages.realtime import DocumentTooLarge, PageGone, rooms
from syna.pages.references import resolve_mentions
from syna.pages.service import AgentRevision
from syna.permissions import Principal, Role
from syna.retention import copies
from syna.workspaces import hold, invited_mentions, people
from syna.workspaces.models import Project, WorkspaceMember

Status = Literal["open", "resolved", "all"]

# Visible threads considered for the unread count.
MY_THREADS_WINDOW = 200


def _not_found(what: Literal["comment_thread", "comment", "comment_target"]) -> ApiError:
    detail = {
        "comment_thread": "Comment thread not found",
        "comment": "Comment not found",
        "comment_target": "There is nothing to comment on here",
    }[what]
    return ApiError(status.HTTP_404_NOT_FOUND, f"{what}.not_found", detail)


def _forbidden(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, code, detail)


def _conflict(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, detail)


# --- Finding ----------------------------------------------------------------


async def get_target(
    session: AsyncSession,
    principal: Principal,
    target_type: str,
    target_id: uuid.UUID,
    *,
    lock: bool = False,
) -> Target:
    """The target, when the caller can read it now; otherwise 404."""
    if targets.get_type(target_type) is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "comment_target.unknown_type",
            "Comments cannot be added to this kind of content",
            params={"types": targets.types()},
        )
    if lock and (model := {"page": Page, "memory_item": MemoryItem}.get(target_type)) is not None:
        # A project transfer locks its content before moving the threads with it.
        await session.execute(
            select(model.id).where(model.id == target_id).with_for_update(read=True, key_share=True)
        )
    found = await targets.find(session, principal, target_type, [target_id])
    if target_id not in found:
        raise _not_found("comment_target")
    return found[target_id]


async def get_thread(
    session: AsyncSession, principal: Principal, thread_id: uuid.UUID, *, lock: bool = False
) -> tuple[CommentThread, Target]:
    """A thread whose target the caller can read now; otherwise 404."""
    stmt = select(CommentThread).where(CommentThread.id == thread_id, _visible_target(principal))
    if lock:
        stmt = stmt.with_for_update(of=CommentThread)
    thread = await session.scalar(stmt.execution_options(populate_existing=True))
    if thread is None:
        raise _not_found("comment_thread")
    found = await targets.find(session, principal, thread.target_type, [thread.target_id])
    if thread.target_id not in found:
        raise _not_found("comment_thread")
    return thread, found[thread.target_id]


async def get_comment(
    session: AsyncSession, principal: Principal, comment_id: uuid.UUID
) -> tuple[Comment, CommentThread, Target]:
    """A comment (not deleted) of a thread the caller can read; otherwise 404.

    The thread is locked: changes to its comments are serialized.
    """
    thread_id = await session.scalar(select(Comment.thread_id).where(Comment.id == comment_id))
    if thread_id is None:
        raise _not_found("comment")
    try:
        thread, target = await get_thread(session, principal, thread_id, lock=True)
    except ApiError:
        raise _not_found("comment") from None
    comment = await session.scalar(
        select(Comment)
        .where(Comment.id == comment_id, Comment.thread_id.in_(_visible_threads(principal)))
        .execution_options(populate_existing=True)
    )
    if comment is None or comment.deleted_at is not None:
        raise _not_found("comment")
    return comment, thread, target


# --- Bodies -----------------------------------------------------------------


def _ids(body: Iterable[dict[str, Any]] | None, node_type: str, attribute: str) -> list[uuid.UUID]:
    found = []
    for node in body or []:
        if node.get("type") == node_type:
            found.append(uuid.UUID(str(node["attrs"][attribute])))
    return found


def _mentioned(body: list[dict[str, Any]]) -> set[uuid.UUID]:
    return set(_ids(body, "userMention", "userId"))


async def _agents(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The accounts among ``user_ids`` of agents of the workspace (``syna.agents``)."""
    if not user_ids:
        return set()
    return set(
        await session.scalars(
            select(Agent.user_id).where(
                Agent.workspace_id == workspace_id, Agent.user_id.in_(user_ids)
            )
        )
    )


async def _check_mentions(
    session: AsyncSession, principal: Principal, target: Target, body: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], set[uuid.UUID]]:
    """Who a body mentions: members of the target's workspace the caller may know of, people
    invited to it, or agents of it. Returns the body as well: it names the account of who
    accepted meanwhile."""
    mentioned = _mentioned(body)
    if not mentioned:
        return body, mentioned
    known = await people.seen(session, principal, target.workspace_id)
    members = set(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == target.workspace_id,
                WorkspaceMember.user_id.in_(mentioned),
                people.among(WorkspaceMember.user_id, known),
            )
        )
    )
    if members != mentioned:
        members |= await _agents(session, target.workspace_id, mentioned - members)
    if members != mentioned:
        waiting, joined = await invited_mentions.settle(
            session, target.workspace_id, mentioned - members
        )
        members |= waiting
        if joined:
            body = invited.renamed(body, {str(old): str(new) for old, new in joined.items()})
            mentioned = _mentioned(body)
            members |= {i for i in joined.values() if known is None or i in known}
    if not mentioned <= members:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "comment.unknown_person",
            "Only members of the workspace and people invited to it can be mentioned",
            params={"user_ids": sorted(str(user_id) for user_id in mentioned - members)},
        )
    return body, mentioned


async def _users(
    session: AsyncSession, principal: Principal, user_ids: Iterable[uuid.UUID | None]
) -> dict:
    names = await people.names(session, principal, user_ids)
    return {user_id: CommentUser(id=user_id, name=name) for user_id, name in names.items()}


def _unique(ids: Iterable[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(ids))


async def references(
    session: AsyncSession, principal: Principal, target: Target, comments: Iterable[Comment]
) -> CommentReferences:
    """The people, pages and memory items the comments mention, as the caller may see them.

    Pages and items of another workspace than the target's are shown as if they did
    not exist, like those the caller cannot read.
    """
    bodies = [comment.body for comment in comments if comment.body]
    user_ids = _unique(i for body in bodies for i in _ids(body, "userMention", "userId"))
    page_ids = _unique(i for body in bodies for i in _ids(body, "pageMention", "pageId"))
    item_ids = _unique(i for body in bodies for i in _ids(body, "memoryCitation", "itemId"))
    users = await _users(session, principal, user_ids)
    if (others := set(user_ids) - users.keys()) and (
        reader := await permissions.get_workspace_access(
            session, principal, target.workspace_id, guests=True
        )
    ):
        # Their address only for who sees the invitations.
        for person in await invited.people(session, reader, others):
            if person.state != "joined":
                users[person.id] = CommentUser(
                    id=person.id, name=person.email or invited.INVITED, invited=person.state
                )
    resolved = await access.resolve_references(
        session, principal, item_ids, workspace_id=target.workspace_id
    )
    return CommentReferences(
        users=[users[user_id] for user_id in user_ids if user_id in users],
        pages=await resolve_mentions(
            session, principal, page_ids, workspace_id=target.workspace_id
        ),
        items=[
            CommentCitedItem(item_id=item_id, item=RelatedItem.of(resolved[item_id]))
            for item_id in item_ids
            if resolved[item_id].item is not None
        ],
    )


# --- Output -----------------------------------------------------------------


def can_delete(principal: Principal, comment: Comment, target: Target) -> bool:
    return comment.author_id == principal.user_id or target.role.at_least(Role.ADMIN)


def _can_resolve(principal: Principal, thread: CommentThread, target: Target) -> bool:
    return thread.created_by_id == principal.user_id or target.role.at_least(Role.EDITOR)


def require_can_resolve(principal: Principal, thread: CommentThread, target: Target) -> None:
    if not _can_resolve(principal, thread, target):
        raise _forbidden(
            "comment_thread.cannot_resolve",
            "Only who opened the thread or an editor can resolve or reopen it",
        )


async def comments_out(
    session: AsyncSession, principal: Principal, target: Target, comments: list[Comment]
) -> list[CommentOut]:
    if not comments:
        return []
    ids = [comment.id for comment in comments]
    rows = await session.execute(
        select(
            CommentReaction.comment_id,
            CommentReaction.emoji,
            func.count(),
            func.bool_or(CommentReaction.user_id == principal.user_id),
        )
        .where(
            CommentReaction.comment_id.in_(ids),
            CommentReaction.comment_id.in_(
                select(Comment.id).where(Comment.thread_id.in_(_visible_threads(principal)))
            ),
        )
        .group_by(CommentReaction.comment_id, CommentReaction.emoji)
        .order_by(CommentReaction.comment_id, func.min(CommentReaction.created_at))
    )
    reactions: dict[uuid.UUID, list[CommentReactionCount]] = {}
    for comment_id, emoji, count, mine in rows:
        reactions.setdefault(comment_id, []).append(
            CommentReactionCount(emoji=emoji, count=count, mine=mine)
        )
    users = await _users(session, principal, (comment.author_id for comment in comments))
    refs = await references(session, principal, target, comments)
    pages = {str(p.page_id) for p in refs.pages}
    items = {str(i.item_id) for i in refs.items}
    # Names from another product, in the place of who has no account here.
    nameless = [comment.id for comment in comments if comment.author_id is None]
    origins = (
        dict(
            (
                await session.execute(
                    select(Comment.id, Comment.origin).where(
                        Comment.id.in_(nameless), Comment.origin.is_not(None)
                    )
                )
            ).all()
        )
        if nameless
        else {}
    )

    def body_of(comment):
        if comment.body is None:
            return None
        return [
            node
            for node in comment.body
            if (node["type"] != "pageMention" or node["attrs"]["pageId"] in pages)
            and (node["type"] != "memoryCitation" or node["attrs"]["itemId"] in items)
        ]

    return [
        CommentOut(
            id=comment.id,
            thread_id=comment.thread_id,
            author=users.get(comment.author_id),
            origin=origins.get(comment.id),
            body=body_of(comment),
            deleted=comment.deleted_at is not None,
            edited_at=comment.edited_at,
            created_at=comment.created_at,
            reactions=reactions.get(comment.id, []),
            agent=comment.agent,
            agent_client=comment.agent_client,
            can_edit=comment.deleted_at is None and comment.author_id == principal.user_id,
            can_delete=comment.deleted_at is None and can_delete(principal, comment, target),
        )
        for comment in comments
    ]


async def threads_out(
    session: AsyncSession,
    principal: Principal,
    target: Target,
    threads: list[CommentThread],
    *,
    comments_limit: int,
) -> tuple[list[CommentThreadOut], CommentReferences]:
    """The threads with their first comments, and what those comments mention."""
    if not threads:
        return [], await references(session, principal, target, [])
    thread_ids = [thread.id for thread in threads]
    ranked = select(
        Comment,
        func.row_number()
        .over(partition_by=Comment.thread_id, order_by=(Comment.created_at, Comment.id))
        .label("n"),
    ).where(Comment.thread_id.in_(thread_ids), Comment.thread_id.in_(_visible_threads(principal)))
    ranked = ranked.subquery()
    row = aliased(Comment, ranked)
    loaded = list(
        await session.scalars(
            select(row)
            .where(ranked.c.n <= comments_limit + 1)
            .order_by(ranked.c.thread_id, ranked.c.n)
        )
    )
    counts = dict(
        (
            await session.execute(
                select(Comment.thread_id, func.count())
                .where(
                    Comment.thread_id.in_(thread_ids),
                    Comment.thread_id.in_(_visible_threads(principal)),
                    Comment.deleted_at.is_(None),
                )
                .group_by(Comment.thread_id)
            )
        ).all()
    )
    by_thread: dict[uuid.UUID, list[Comment]] = {}
    for comment in loaded:
        by_thread.setdefault(comment.thread_id, []).append(comment)
    shown = [c for thread_id in thread_ids for c in by_thread.get(thread_id, [])[:comments_limit]]
    rendered = {c.id: c for c in await comments_out(session, principal, target, shown)}
    users = await _users(
        session,
        principal,
        [thread.created_by_id for thread in threads]
        + [thread.resolved_by_id for thread in threads],
    )
    from syna.comments import suggestions

    suggested = await suggestions.out(session, principal, target, threads)
    target_type = targets.get_type(target.type)
    detached = (
        await target_type.detached(session, principal, target, threads) if target_type else set()
    )
    out = []
    for thread in threads:
        comments = by_thread.get(thread.id, [])
        out.append(
            CommentThreadOut(
                id=thread.id,
                target_type=thread.target_type,
                target_id=thread.target_id,
                anchored=thread.anchored,
                quote=thread.quote,
                block_id=thread.block_id,
                detached=thread.id in detached,
                status="resolved" if thread.resolved_at else "open",
                created_by=users.get(thread.created_by_id),
                created_at=thread.created_at,
                resolved_at=thread.resolved_at,
                resolved_by=users.get(thread.resolved_by_id),
                last_activity_at=thread.last_activity_at,
                comment_count=counts.get(thread.id, 0),
                comments=[rendered[c.id] for c in comments[:comments_limit]],
                more_comments=len(comments) > comments_limit,
                can_resolve=_can_resolve(principal, thread, target),
                suggestion=suggested.get(thread.id),
            )
        )
    return out, await references(session, principal, target, shown)


async def thread_out(
    session: AsyncSession,
    principal: Principal,
    thread: CommentThread,
    target: Target,
    *,
    comments_limit: int = 20,
) -> tuple[CommentThreadOut, CommentReferences]:
    out, refs = await threads_out(
        session, principal, target, [thread], comments_limit=comments_limit
    )
    return out[0], refs


# --- Reading ----------------------------------------------------------------


def _status_filter(stmt: Select, status_: Status) -> Select:
    if status_ == "open":
        return stmt.where(CommentThread.resolved_at.is_(None))
    if status_ == "resolved":
        return stmt.where(CommentThread.resolved_at.is_not(None))
    return stmt


async def list_threads(
    session: AsyncSession,
    principal: Principal,
    target: Target,
    *,
    status_: Status,
    cursor: uuid.UUID | None,
    limit: int,
) -> tuple[list[CommentThread], uuid.UUID | None]:
    """Threads of a target the caller can read, newest first."""
    stmt = select(CommentThread).where(
        _visible_target(principal),
        CommentThread.target_type == target.type,
        CommentThread.target_id == target.id,
    )
    stmt = _status_filter(stmt, status_)
    if cursor is not None:
        after = (
            await session.execute(
                select(CommentThread.created_at, CommentThread.id).where(
                    _visible_target(principal),
                    CommentThread.id == cursor,
                    CommentThread.target_type == target.type,
                    CommentThread.target_id == target.id,
                )
            )
        ).one_or_none()
        if after is not None:
            stmt = stmt.where(tuple_(CommentThread.created_at, CommentThread.id) < tuple_(*after))
    rows = list(
        await session.scalars(
            stmt.order_by(CommentThread.created_at.desc(), CommentThread.id.desc()).limit(limit + 1)
        )
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, rows[-1].id if more else None


async def list_comments(
    session: AsyncSession,
    principal: Principal,
    thread: CommentThread,
    *,
    after: uuid.UUID | None,
    limit: int,
) -> tuple[list[Comment], uuid.UUID | None]:
    """Comments of a thread, oldest first, tombstones included."""
    stmt = select(Comment).where(
        Comment.thread_id == thread.id, Comment.thread_id.in_(_visible_threads(principal))
    )
    if after is not None:
        start = (
            await session.execute(
                select(Comment.created_at, Comment.id).where(
                    Comment.id == after,
                    Comment.thread_id == thread.id,
                    Comment.thread_id.in_(_visible_threads(principal)),
                )
            )
        ).one_or_none()
        if start is not None:
            stmt = stmt.where(tuple_(Comment.created_at, Comment.id) > tuple_(*start))
    rows = list(
        await session.scalars(stmt.order_by(Comment.created_at, Comment.id).limit(limit + 1))
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, rows[-1].id if more else None


async def count_threads(
    session: AsyncSession, principal: Principal, target_type: str, target_ids: list[uuid.UUID]
) -> list[CommentCount]:
    """Open and resolved threads of each target the caller can read; the others are left out."""
    if targets.get_type(target_type) is None:
        return []
    found = await targets.find(session, principal, target_type, target_ids)
    if not found:
        return []
    rows = await session.execute(
        select(
            CommentThread.target_id,
            func.count().filter(CommentThread.resolved_at.is_(None)),
            func.count().filter(CommentThread.resolved_at.is_not(None)),
        )
        .where(
            _visible_target(principal),
            CommentThread.target_type == target_type,
            CommentThread.target_id.in_(found),
        )
        .group_by(CommentThread.target_id)
    )
    counts = {row[0]: (row[1], row[2]) for row in rows}
    return [
        CommentCount(
            target_type=target_type,
            target_id=target_id,
            open=counts.get(target_id, (0, 0))[0],
            resolved=counts.get(target_id, (0, 0))[1],
        )
        for target_id in _unique(target_ids)
        if target_id in found
    ]


def _visible_target(principal: Principal):
    scope = permissions.access_scope_cte(principal)
    pages = (
        select(Page.id)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(Page.trashed_at.is_(None))
    )
    items = (
        select(MemoryItem.id)
        .join(scope, access.readable(principal, scope))
        .where(MemoryItem.kind != MemoryKind.PAGE)
    )
    return or_(
        and_(CommentThread.target_type == "page", CommentThread.target_id.in_(pages)),
        and_(CommentThread.target_type == "memory_item", CommentThread.target_id.in_(items)),
    )


def _visible_threads(principal: Principal):
    return select(CommentThread.id).where(_visible_target(principal))


def _my_candidates(principal: Principal, workspace_id: uuid.UUID | None, status_: Status) -> Select:
    """The threads the caller opened, replied to or was mentioned in, newest activity first."""
    me = principal.user_id
    live = Comment.deleted_at.is_(None)
    took_part = exists().where(Comment.thread_id == CommentThread.id, Comment.author_id == me, live)
    mentioned = exists().where(
        Comment.thread_id == CommentThread.id, Comment.mentioned_user_ids.contains([me]), live
    )
    stmt = (
        select(CommentThread, mentioned.label("mentioned"))
        .where(
            or_(CommentThread.created_by_id == me, took_part, mentioned),
            _visible_target(principal),
        )
        .order_by(CommentThread.last_activity_at.desc(), CommentThread.id.desc())
    )
    stmt = _status_filter(stmt, status_)
    if workspace_id is not None:
        stmt = stmt.where(CommentThread.workspace_id == workspace_id)
    return stmt


async def _readable_targets(
    session: AsyncSession, principal: Principal, threads: Iterable[CommentThread]
) -> dict[tuple[str, uuid.UUID], Target]:
    """The targets of these threads the caller can read now."""
    wanted: dict[str, list[uuid.UUID]] = {}
    for thread in threads:
        wanted.setdefault(thread.target_type, []).append(thread.target_id)
    found: dict[tuple[str, uuid.UUID], Target] = {}
    for target_type, ids in wanted.items():
        for target_id, target in (await targets.find(session, principal, target_type, ids)).items():
            found[(target_type, target_id)] = target
    return found


async def _unread_counts(
    session: AsyncSession, principal: Principal, thread_ids: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, datetime]]:
    """Comments of other people the caller has not read, and when they read each thread."""
    me = principal.user_id
    if not thread_ids:
        return {}, {}
    marks = dict(
        (
            await session.execute(
                select(CommentThreadRead.thread_id, CommentThreadRead.last_read_at).where(
                    CommentThreadRead.user_id == me, CommentThreadRead.thread_id.in_(thread_ids)
                )
            )
        ).all()
    )
    mark = aliased(CommentThreadRead)
    counts = dict(
        (
            await session.execute(
                select(Comment.thread_id, func.count())
                .outerjoin(mark, and_(mark.thread_id == Comment.thread_id, mark.user_id == me))
                .where(
                    Comment.thread_id.in_(thread_ids),
                    Comment.thread_id.in_(_visible_threads(principal)),
                    Comment.deleted_at.is_(None),
                    Comment.author_id.is_distinct_from(me),
                    or_(mark.id.is_(None), Comment.created_at > mark.last_read_at),
                )
                .group_by(Comment.thread_id)
            )
        ).all()
    )
    return counts, marks


async def my_threads(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None,
    status_: Status,
    cursor: uuid.UUID | None,
    limit: int,
) -> MyCommentThreadPage:
    """The threads the caller opened, replied to or was mentioned in, latest activity first,
    with what they are on and what the caller has not read.

    Only visible threads participate in cursor validation and pagination.
    """
    base = _my_candidates(principal, workspace_id, status_)
    stmt = base
    if cursor is not None:
        after = (
            await session.execute(
                base.with_only_columns(CommentThread.last_activity_at, CommentThread.id).where(
                    CommentThread.id == cursor
                )
            )
        ).one_or_none()
        if after is None:
            raise _not_found("comment_thread")
        stmt = base.where(tuple_(CommentThread.last_activity_at, CommentThread.id) < tuple_(*after))
    rows = (await session.execute(stmt.limit(limit + 1))).all()
    readable = await _readable_targets(session, principal, [thread for thread, _ in rows])
    picked = [
        (thread, mentioned, target)
        for thread, mentioned in rows
        if (target := readable.get((thread.target_type, thread.target_id))) is not None
    ]
    page = picked[:limit]
    next_cursor = page[-1][0].id if len(picked) > limit else None
    thread_ids = [thread.id for thread, _, _ in page]
    unread, marks = await _unread_counts(session, principal, thread_ids)
    counts = dict(
        (
            await session.execute(
                select(Comment.thread_id, func.count())
                .where(
                    Comment.thread_id.in_(thread_ids),
                    Comment.thread_id.in_(_visible_threads(principal)),
                    Comment.deleted_at.is_(None),
                )
                .group_by(Comment.thread_id)
            )
        ).all()
    )
    last: dict[uuid.UUID, Comment] = {}
    if thread_ids:
        for comment in await session.scalars(
            select(Comment)
            .ext(distinct_on(Comment.thread_id))
            .where(
                Comment.thread_id.in_(thread_ids),
                Comment.thread_id.in_(_visible_threads(principal)),
                Comment.deleted_at.is_(None),
            )
            .order_by(Comment.thread_id, Comment.created_at.desc(), Comment.id.desc())
        ):
            last[comment.thread_id] = comment
    items: list[MyCommentThread] = []
    merged = CommentReferences(users=[], pages=[], items=[])
    for thread, mentioned, target in page:
        comment = last.get(thread.id)
        shown = None
        if comment is not None:
            [shown] = await comments_out(session, principal, target, [comment])
            found = await references(session, principal, target, [comment])
            merged = _merge(merged, found)
        items.append(
            MyCommentThread(
                id=thread.id,
                target_type=thread.target_type,
                target_id=thread.target_id,
                workspace_id=thread.workspace_id,
                title=target.title,
                target_kind=target.kind,
                status="resolved" if thread.resolved_at else "open",
                anchored=thread.anchored,
                quote=thread.quote,
                mentioned=mentioned,
                comment_count=counts.get(thread.id, 0),
                last_comment=shown,
                last_activity_at=thread.last_activity_at,
                last_read_at=marks.get(thread.id),
                unread_count=unread.get(thread.id, 0),
            )
        )
    return MyCommentThreadPage(
        items=items,
        next_cursor=next_cursor,
        unread_count=await _unread_threads(session, principal, workspace_id, status_),
        references=merged,
    )


def _merge(left: CommentReferences, right: CommentReferences) -> CommentReferences:
    """Both sets of references, each person, page and item once."""
    users = {user.id: user for user in [*left.users, *right.users]}
    pages = {mention.page_id: mention for mention in [*left.pages, *right.pages]}
    items = {cited.item_id: cited for cited in [*left.items, *right.items]}
    return CommentReferences(
        users=list(users.values()), pages=list(pages.values()), items=list(items.values())
    )


async def _unread_threads(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None, status_: Status
) -> int:
    """How many of the caller's most recently active threads have comments they have not read."""
    rows = (
        await session.scalars(
            _my_candidates(principal, workspace_id, status_)
            .with_only_columns(CommentThread)
            .limit(MY_THREADS_WINDOW)
        )
    ).all()
    readable = await _readable_targets(session, principal, rows)
    unread, _ = await _unread_counts(
        session, principal, [t.id for t in rows if (t.target_type, t.target_id) in readable]
    )
    return len(unread)


async def mark_read(session: AsyncSession, principal: Principal, thread: CommentThread) -> None:
    """The caller has read the thread up to now."""
    await _mark_read(session, thread.id, principal.user_id, datetime.now(UTC))


async def _mark_read(
    session: AsyncSession, thread_id: uuid.UUID, user_id: uuid.UUID, at: datetime
) -> None:
    await session.execute(
        insert(CommentThreadRead)
        .values(thread_id=thread_id, user_id=user_id, last_read_at=at)
        .on_conflict_do_update(
            index_elements=[CommentThreadRead.thread_id, CommentThreadRead.user_id],
            set_={"last_read_at": at},
        )
    )


# --- Notifications ----------------------------------------------------------


async def _participants(session: AsyncSession, thread: CommentThread) -> set[uuid.UUID]:
    authors = await session.scalars(
        select(Comment.author_id).where(
            Comment.thread_id == thread.id,
            Comment.deleted_at.is_(None),
            Comment.author_id.is_not(None),
        )
    )
    participants = set(authors)
    if thread.created_by_id is not None:
        participants.add(thread.created_by_id)
    return participants


async def _notify(
    session: AsyncSession,
    action: str,
    target: Target,
    thread: CommentThread,
    *,
    comment_id: uuid.UUID | None,
    recipients: Collection[uuid.UUID],
) -> None:
    """Announce a change to the thread. Ids only: the payload never carries text or titles."""
    actor = events.request_context().user_id
    await events.emit(
        session,
        action,
        workspace_id=target.workspace_id,
        target_type="comment" if action.startswith("comment.") else "comment_thread",
        target_id=comment_id if action.startswith("comment.") else thread.id,
        metadata={"target_type": target.type, "target_id": target.id, "thread_id": thread.id},
        payload={
            "thread_id": str(thread.id),
            "comment_id": str(comment_id) if comment_id else None,
            "target_type": target.type,
            "target_id": str(target.id),
            "project_id": str(target.project_id),
            "actor_id": str(actor) if actor else None,
            "recipient_ids": sorted(str(user_id) for user_id in recipients),
        },
        audit=False,
    )


async def _announce(
    session: AsyncSession,
    action: str,
    principal: Principal,
    target: Target,
    thread: CommentThread,
    comment: Comment,
    *,
    others: set[uuid.UUID],
    new_mentions: set[uuid.UUID],
) -> list[CommentUser]:
    """Notify the readers among ``others`` and ``new_mentions``; returns the mentioned
    people of the comment who cannot read the target, for the author."""
    me = principal.user_id
    mentioned = set(comment.mentioned_user_ids)
    can_read = await targets.readers(session, target, (others | mentioned) - {me})
    mention_recipients = (new_mentions & can_read) - {me}
    if action:
        recipients = (others & can_read) - mention_recipients - {me}
        await _notify(session, action, target, thread, comment_id=comment.id, recipients=recipients)
    if mention_recipients:
        await _notify(
            session,
            "comment.mention",
            target,
            thread,
            comment_id=comment.id,
            recipients=mention_recipients,
        )
    hidden = mentioned - can_read - {me}
    # What an agent reads is checked when it runs.
    hidden -= await _agents(session, target.workspace_id, hidden)
    users = await _users(session, principal, hidden)
    return sorted((users[user_id] for user_id in hidden if user_id in users), key=lambda u: u.name)


async def _publish(
    session: AsyncSession,
    type: str,
    target: Target,
    thread_id: uuid.UUID,
    comment_id: uuid.UUID | None,
) -> None:
    """Tell the readers of the target that a thread changed, so that they load it again.

    Ids and the version of the target only, never text or titles. The last step of a
    change: nothing is written after it.
    """
    await realtime.publish(
        session,
        type,
        {
            "target_type": target.type,
            "target_id": target.id,
            "target_version": target.version,
            "thread_id": thread_id,
            "comment_id": comment_id,
        },
        targets.recipients(target),
    )


# --- Writing ----------------------------------------------------------------


def _writer(session: AsyncSession) -> dict[str, Any]:
    """Who wrote the text for its author: an agent through MCP or a token, the assistant
    after the person confirmed it, or nobody (their own hand)."""
    agent = session.info.get(AgentRevision)
    if agent is None or agent.agent is None:
        return {"agent": None, "agent_client": None}
    channel = CommentAgent.TOKEN if agent.through_api else CommentAgent(agent.agent.value)
    return {"agent": channel, "agent_client": agent.client_name}


def _new_comment(
    session: AsyncSession,
    principal: Principal,
    thread_id: uuid.UUID,
    body: list[dict[str, Any]],
    mentioned: set,
) -> Comment:
    return Comment(
        thread_id=thread_id,
        author_id=principal.user_id,
        body=body,
        mentioned_user_ids=sorted(mentioned),
        # Not the transaction time: comments keep the order in which they were written.
        created_at=datetime.now(UTC),
        **_writer(session),
    )


async def create_thread(
    session: AsyncSession,
    principal: Principal,
    target: Target,
    *,
    body: list[dict[str, Any]],
    quote: str | None,
    thread_id: uuid.UUID | None = None,
    block_id: str | None = None,
) -> tuple[CommentThread, list[CommentUser]]:
    """Open a thread with its first comment. Anyone who can read the target may."""
    if block_id is not None and target.type != "page":
        raise _conflict("comment_thread.anchor_unsupported", "Only page blocks can be anchored")
    anchored = quote is not None or block_id is not None
    body, mentioned = await _check_mentions(session, principal, target, body)
    now = datetime.now(UTC)
    thread = CommentThread(
        workspace_id=target.workspace_id,
        target_type=target.type,
        target_id=target.id,
        anchored=anchored,
        quote=quote,
        block_id=block_id,
        anchor_version=target.version if anchored else None,
        created_by_id=principal.user_id,
        last_activity_at=now,
        created_at=now,
    )
    if thread_id is not None:
        thread.id = thread_id
    session.add(thread)
    taken = {
        "pk_comment_threads": lambda: ApiError(
            status.HTTP_409_CONFLICT, "comment_thread.id_taken", "This thread id is already used"
        )
    }
    with raise_on_unique(taken):
        await session.flush()
    comment = _new_comment(session, principal, thread.id, body, mentioned)
    session.add(comment)
    await session.flush()
    await _mark_read(session, thread.id, principal.user_id, comment.created_at)
    owner = {target.owner_id} if target.owner_id else set()
    hidden = await _announce(
        session,
        "comment_thread.create",
        principal,
        target,
        thread,
        comment,
        others=owner,
        new_mentions=mentioned,
    )
    await _publish(session, "comment_thread.created", target, thread.id, comment.id)
    return thread, hidden


async def anchor_thread(
    session: AsyncSession,
    principal: Principal,
    thread: CommentThread,
    target: Target,
    *,
    block_id: str,
    start: int,
    end: int,
) -> None:
    """Mark the passage of a thread in its page, for the person who opened it.

    A viewer may comment but their edits of the document are dropped, so the server
    writes the anchor mark for them through the path of every server-side write
    (``rooms.write``), and changes nothing else. Asking again changes nothing.
    """
    if thread.created_by_id != principal.user_id:
        raise _forbidden(
            "comment_thread.not_creator", "Only who opened the thread can anchor it to a passage"
        )
    if not thread.anchored or thread.quote is None:
        raise _conflict("comment_thread.not_anchored", "This thread is on the whole page")
    if target.type != "page":
        raise _conflict(
            "comment_thread.anchor_unsupported", "Only passages of pages are marked in the page"
        )
    # No level change, move or trash runs between this check and the write.
    await session.execute(
        select(Project.id).where(Project.id == target.project_id).with_for_update(read=True)
    )
    if thread.target_id not in await targets.find(session, principal, target.type, [target.id]):
        raise _not_found("comment_thread")
    quote = thread.quote

    def mark(doc: Doc) -> bool:
        return document.anchor_passage(doc, str(thread.id), block_id, start, end, quote)

    try:
        await rooms.write(target.id, mark)
    except document.AnchorError as error:
        raise _conflict("comment_thread.anchor_mismatch", str(error)) from None
    except DocumentTooLarge as too_large:
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "page.too_large",
            f"The page would be too large: {too_large}",
        ) from too_large
    except PageGone:
        raise _not_found("comment_thread") from None


async def reply(
    session: AsyncSession,
    principal: Principal,
    thread: CommentThread,
    target: Target,
    body: list[dict[str, Any]],
) -> tuple[Comment, list[CommentUser]]:
    """Add a comment to a thread; a resolved thread opens again."""
    body, mentioned = await _check_mentions(session, principal, target, body)
    participants = await _participants(session, thread)
    comment = _new_comment(session, principal, thread.id, body, mentioned)
    session.add(comment)
    thread.last_activity_at = comment.created_at
    thread.resolved_at = None
    thread.resolved_by_id = None
    await session.flush()
    # Writing in a thread is reading it.
    await _mark_read(session, thread.id, principal.user_id, comment.created_at)
    hidden = await _announce(
        session,
        "comment.reply",
        principal,
        target,
        thread,
        comment,
        others=participants,
        new_mentions=mentioned,
    )
    await _publish(session, "comment.created", target, thread.id, comment.id)
    return comment, hidden


async def edit(
    session: AsyncSession,
    principal: Principal,
    comment: Comment,
    thread: CommentThread,
    target: Target,
    body: list[dict[str, Any]],
) -> list[CommentUser]:
    """Change the text of one's own comment; people newly mentioned are notified."""
    if comment.author_id != principal.user_id:
        raise _forbidden("comment.not_author", "Only the author can edit a comment")
    body, mentioned = await _check_mentions(session, principal, target, body)
    new_mentions = mentioned - set(comment.mentioned_user_ids)
    comment.body = body
    comment.mentioned_user_ids = sorted(mentioned)
    comment.edited_at = datetime.now(UTC)
    for key, value in _writer(session).items():
        setattr(comment, key, value)
    await session.flush()
    await _notify(session, "comment.edit", target, thread, comment_id=comment.id, recipients=())
    hidden = await _announce(
        session, "", principal, target, thread, comment, others=set(), new_mentions=new_mentions
    )
    await _publish(session, "comment.updated", target, thread.id, comment.id)
    return hidden


async def delete_comment(
    session: AsyncSession,
    principal: Principal,
    comment: Comment,
    thread: CommentThread,
    target: Target,
) -> None:
    """Delete one's own comment, or any comment as an admin of the target's project.

    The first comment of a thread that has replies stays as a tombstone; a
    thread without any comment left goes.
    """
    if not can_delete(principal, comment, target):
        raise _forbidden(
            "comment.not_author", "Only the author or an admin of the project can delete it"
        )
    await hold.ensure_not_held(session, thread.workspace_id)
    await _remove(session, comment, thread, target, own=comment.author_id == principal.user_id)


async def withdraw(session: AsyncSession, comment_id: uuid.UUID) -> None:
    """Delete a comment whose text comes from something fewer people read now, for all."""
    comment = await session.get(Comment, comment_id, with_for_update=True, populate_existing=True)
    if comment is None or comment.deleted_at is not None:
        return
    thread = await session.get_one(CommentThread, comment.thread_id)
    kind = targets.get_type(thread.target_type)
    target = await kind.current(session, thread.target_id) if kind is not None else None
    await copies.keep(
        session,
        thread.workspace_id,
        (Comment, Comment.id == comment.id),
        (CommentThread, CommentThread.id == thread.id),
    )
    await _remove(session, comment, thread, target, own=False)


async def _remove(
    session: AsyncSession,
    comment: Comment,
    thread: CommentThread,
    target: Target | None,
    *,
    own: bool,
) -> None:
    """``target`` None: what the comment is on is in the trash, nobody reads it now."""
    first = await session.scalar(
        select(Comment.id)
        .where(Comment.thread_id == thread.id)
        .order_by(Comment.created_at, Comment.id)
        .limit(1)
    )
    others = await session.scalar(
        select(func.count()).where(
            Comment.thread_id == thread.id, Comment.id != comment.id, Comment.deleted_at.is_(None)
        )
    )
    if comment.id == first and others:
        comment.body = None
        comment.mentioned_user_ids = []
        comment.deleted_at = datetime.now(UTC)
        await session.execute(
            delete(CommentReaction).where(CommentReaction.comment_id == comment.id)
        )
    else:
        await session.delete(comment)
    thread_deleted = not others
    if thread_deleted:
        await session.delete(thread)
    await session.flush()
    await events.emit(
        session,
        "comment.delete",
        workspace_id=thread.workspace_id,
        target_type="comment",
        target_id=comment.id,
        metadata={
            "thread_id": thread.id,
            "target_type": thread.target_type,
            "target_id": thread.target_id,
            "own": own,
            "thread_deleted": thread_deleted,
        },
    )
    if target is not None:
        await _publish(
            session,
            "comment_thread.deleted" if thread_deleted else "comment.deleted",
            target,
            thread.id,
            comment.id,
        )


async def set_resolved(
    session: AsyncSession,
    principal: Principal,
    thread: CommentThread,
    target: Target,
    resolved: bool,
) -> None:
    """Resolve or reopen: the author of the thread, or an editor of the target."""
    require_can_resolve(principal, thread, target)
    if (thread.resolved_at is not None) == resolved:
        return
    now = datetime.now(UTC)
    thread.resolved_at = now if resolved else None
    thread.resolved_by_id = principal.user_id if resolved else None
    thread.last_activity_at = now
    await session.flush()
    participants = await _participants(session, thread)
    can_read = await targets.readers(session, target, participants - {principal.user_id})
    await _notify(
        session,
        "comment_thread.resolve" if resolved else "comment_thread.reopen",
        target,
        thread,
        comment_id=None,
        recipients=can_read,
    )
    await _publish(
        session,
        "comment_thread.resolved" if resolved else "comment_thread.reopened",
        target,
        thread.id,
        None,
    )


async def react(
    session: AsyncSession, principal: Principal, comment: Comment, emoji: str, *, add: bool
) -> None:
    if add:
        await session.execute(
            insert(CommentReaction)
            .values(comment_id=comment.id, user_id=principal.user_id, emoji=emoji)
            .on_conflict_do_nothing()
        )
    else:
        await session.execute(
            delete(CommentReaction).where(
                CommentReaction.comment_id == comment.id,
                CommentReaction.user_id == principal.user_id,
                CommentReaction.emoji == emoji,
            )
        )


# --- Lifecycle --------------------------------------------------------------


async def forget(session: AsyncSession, target_type: str, target_ids: Iterable[Any]) -> None:
    """Delete the threads of targets that were purged."""
    ids = {uuid.UUID(str(target_id)) for target_id in target_ids}
    if ids:
        await session.execute(
            delete(CommentThread).where(
                CommentThread.target_type == target_type, matches_ids(CommentThread.target_id, ids)
            )
        )


async def _on_page_purge(session: AsyncSession, event: events.Event) -> None:
    await forget(session, "page", event.payload.get("page_ids") or [event.target_id])


async def _on_memory_item_purge(session: AsyncSession, event: events.Event) -> None:
    await forget(session, "memory_item", [event.target_id])


events.subscribe(_on_page_purge, actions=["page.purge"])
events.subscribe(_on_memory_item_purge, actions=["memory_item.purge"])
