"""Mentions of people who are invited and have not joined yet.

A mention in a page, a comment or a message names an invited person with the id of their
invitation, as a person property does (``syna.databases.invited``), and follows its rules: it
gives no access, notifies nobody, and tells who they are only to who sees the invitations.

When the invitation is accepted, comments and messages name the account, in the same
transaction and without counting as edited. The text of a page is a document that people may
be writing: it is never touched, and who reads it asks who the id stands for. The new member
then hears of the places that mention them once, together, and only of those they can open
(``syna.databases.handover``).
"""

import asyncio
import itertools
import re
import time
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import status
from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Row,
    Select,
    Text,
    Uuid,
    and_,
    bindparam,
    cast,
    exists,
    func,
    or_,
    select,
    text,
    true,
    union,
)
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions, weblinks
from syna.comments import targets
from syna.comments.models import Comment, CommentThread
from syna.databases import invited
from syna.db import matches_ids
from syna.errors import ApiError
from syna.memory import access as memory_access
from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging.models import Conversation, Message
from syna.notifications.registry import Place
from syna.pages import document
from syna.pages.models import Page, PageReference, ReferenceTarget
from syna.permissions import Principal
from syna.workspaces.models import Invite, Project, Workspace

# How many of the places are kept, the latest first.
MAX_PLACES = 200
# Of the same discussion or conversation, how many mentions are tried until one can be opened.
_PER_PLACE = 3
# How many places are looked up at a time.
_BATCH = 500
# What was typed before the person joined may be saved in the page a moment later: written this
# long after, it still counts as waiting for them.
_LATE = timedelta(minutes=15)
# How long a text waits while someone joins or an invitation is withdrawn.
_PATIENCE = 2.0

type Ref = dict[str, str]


# --- Writing -----------------------------------------------------------------------------


async def settle(
    session: AsyncSession, workspace_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> tuple[set[uuid.UUID], dict[uuid.UUID, uuid.UUID]]:
    """Of the ids a text mentions that are no member: those of people still invited, who
    stay so until the transaction ends, and the member each invitation
    accepted meanwhile became.

    An acceptance and a withdrawal hold the workspace (``handover.hold_writers``) while they
    change the texts there are, which the caller may hold: so this one holds it too, but never
    waits in line for it."""
    if not ids or not await session.scalar(
        select(Invite.id).where(Invite.id.in_(ids), Invite.workspace_id == workspace_id).limit(1)
    ):
        return set(), {}
    held = (
        select(Workspace.id)
        .where(Workspace.id == workspace_id)
        .with_for_update(read=True, skip_locked=True)
    )
    deadline = time.monotonic() + _PATIENCE
    while await session.scalar(held) is None:
        if time.monotonic() > deadline:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "invite.changing",
                "The invitation of a person you mention is changing: try again",
            )
        await asyncio.sleep(0.05)
    return await invited.settle(session, workspace_id, ids)


def renamed(body: str, joined: Mapping[uuid.UUID, uuid.UUID]) -> str:
    """The text of a message with the account in the place of each invitation."""
    for old, new in joined.items():
        body = re.sub(rf"\[\[user:{old}\]\]", f"[[user:{new}]]", body, flags=re.IGNORECASE)
    return body


# --- Joining -----------------------------------------------------------------------------


# The mentions of who joined, all at once: a text may have waited in thousands of messages. Each
# returns the latest of every destination, which the notice names once.
_IN_MESSAGES = text(
    """
    WITH waiting AS (
        SELECT messages.id
        FROM messages JOIN conversations ON conversations.id = messages.conversation_id
        WHERE conversations.workspace_id = :workspace_id AND messages.deleted_at IS NULL
          -- In the words of ``ix_messages_invited``.
          AND messages.mentions @> '[{"type": "invited"}]'
          AND EXISTS (
              SELECT 1 FROM jsonb_array_elements(messages.mentions) AS mention
              WHERE mention ->> 'type' = 'invited' AND lower(mention ->> 'id') = ANY(:ids)
          )
        ORDER BY messages.id
        FOR NO KEY UPDATE OF messages
    ), named AS (
        UPDATE messages SET
            body = regexp_replace(body, '\\[\\[user:(' || :either || ')\\]\\]',
                                  '[[user:' || :person || ']]', 'gi'),
            mentions = (
                SELECT jsonb_agg(mention ORDER BY place) FROM (
                    SELECT mention, min(place) AS place FROM (
                        SELECT CASE
                            WHEN mention ->> 'type' = 'invited'
                                 AND lower(mention ->> 'id') = ANY(:ids)
                            THEN jsonb_build_object('type', 'user', 'id', CAST(:person AS text))
                            ELSE mention
                        END AS mention, place
                        FROM jsonb_array_elements(messages.mentions)
                             WITH ORDINALITY AS stored(mention, place)
                    ) AS renamed GROUP BY mention
                ) AS once
            )
        FROM waiting WHERE messages.id = waiting.id
        RETURNING messages.id, messages.conversation_id AS place, messages.thread_root_id,
                  messages.created_at
    ), following AS (
        -- As who is mentioned in a reply does.
        INSERT INTO thread_followers (root_id, user_id)
        SELECT DISTINCT thread_root_id, CAST(:person AS uuid) FROM named
        WHERE thread_root_id IS NOT NULL
        ON CONFLICT DO NOTHING
    )
    SELECT id, created_at FROM (
        SELECT *, row_number() OVER (PARTITION BY place ORDER BY created_at DESC, id DESC) AS nth
        FROM named
    ) AS ranked WHERE nth <= :each
    """
).bindparams(bindparam("ids", type_=ARRAY(Text)))
_IN_COMMENTS = text(
    """
    WITH waiting AS (
        SELECT comments.id
        FROM comments JOIN comment_threads ON comment_threads.id = comments.thread_id
        WHERE comment_threads.workspace_id = :workspace_id AND comments.deleted_at IS NULL
          AND comments.mentioned_user_ids && CAST(:ids AS uuid[])
        ORDER BY comments.id
        FOR NO KEY UPDATE OF comments
    ), named AS (
        UPDATE comments SET
            body = CAST(regexp_replace(CAST(body AS text), '"(' || :either || ')"',
                                       '"' || :person || '"', 'gi') AS jsonb),
            mentioned_user_ids = ARRAY(
                SELECT DISTINCT CASE WHEN one = ANY(CAST(:ids AS uuid[]))
                                THEN CAST(:person AS uuid) ELSE one END AS one
                FROM unnest(mentioned_user_ids) AS one ORDER BY one
            )
        FROM waiting WHERE comments.id = waiting.id
        RETURNING comments.id, comments.thread_id AS place, comments.created_at
    )
    SELECT id, created_at FROM (
        SELECT *, row_number() OVER (PARTITION BY place ORDER BY created_at DESC, id DESC) AS nth
        FROM named
    ) AS ranked WHERE nth <= :each
    """
).bindparams(bindparam("ids", type_=ARRAY(Text)))


async def accepted(
    session: AsyncSession, workspace_id: uuid.UUID, ids: Collection[uuid.UUID], user_id: uuid.UUID
) -> list[Ref]:
    """Have comments and messages name the account in the place of these invitations; returns
    the places that mentioned them, the latest first."""
    values = {
        "workspace_id": workspace_id,
        "ids": [str(id_) for id_ in ids],
        "either": "|".join(str(id_) for id_ in ids),
        "person": str(user_id),
        "each": _PER_PLACE,
    }
    found = [
        *(("message", *row) for row in await session.execute(_IN_MESSAGES, values)),
        *(("comment", *row) for row in await session.execute(_IN_COMMENTS, values)),
        *(("page", *row) for row in await _in_pages(session, workspace_id, ids)),
    ]
    found.sort(key=lambda entry: entry[2], reverse=True)
    return [{"type": kind, "id": str(id_)} for kind, id_, _ in found]


async def _in_pages(
    session: AsyncSession, workspace_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> list[Row]:
    """The pages that mention them as they are saved now: what is known of the references of a
    page that waits to be read is older."""
    references = and_(
        PageReference.target_type == ReferenceTarget.INVITE, PageReference.target_id.in_(ids)
    )
    candidates = await session.scalars(
        union(
            select(PageReference.page_id).where(references),
            select(Page.id).where(
                Page.workspace_id == workspace_id, Page.memory_sync_requested_at.is_not(None)
            ),
        )
    )
    either = "|".join(str(id_) for id_ in ids)
    mention = (
        f'$.** ? (@.type == "{document.USER_MENTION}").attrs.{document.USER_ATTRIBUTE}'
        f' ? (@ like_regex "^({either})$" flag "i")'
    )
    since = (
        select(func.max(PageReference.created_at))
        .where(PageReference.page_id == Page.id, references)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(Page.id, func.coalesce(since, Page.updated_at)).where(
            matches_ids(Page.id, candidates.all()),
            Page.workspace_id == workspace_id,
            func.jsonb_path_exists(Page.content_json, cast(mention, JSONPATH)),
        )
    )
    return list(rows)


async def note_written(session: AsyncSession, page_id: uuid.UUID) -> None:
    """Keep since when a page saved now mentions people who are invited or have just joined:
    it may be saved again before it is read."""
    ids = set(
        await session.scalars(
            select(Invite.id)
            .join(Page, Page.workspace_id == Invite.workspace_id)
            .where(
                Page.id == page_id,
                or_(Invite.accepted_at.is_(None), Invite.accepted_at > func.now() - _LATE),
            )
        )
    )
    if not ids:
        return
    snapshot = await session.scalar(select(Page.content_json).where(Page.id == page_id))
    ids.intersection_update(
        document.block_targets(snapshot, document.USER_MENTION, document.USER_ATTRIBUTE)
    )
    if ids:
        await session.execute(
            insert(PageReference)
            .values(
                [
                    {
                        "page_id": page_id,
                        "target_type": ReferenceTarget.INVITE,
                        "target_id": invite_id,
                    }
                    for invite_id in sorted(ids)
                ]
            )
            .on_conflict_do_nothing()
        )


async def in_page(
    session: AsyncSession, page_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The people still invited among those a page mentions. Who joined a moment before the
    page was written hears of it as if it had been read before, however late it is read."""
    page = (
        await session.execute(
            select(Page.workspace_id, Page.memory_sync_requested_at).where(Page.id == page_id)
        )
    ).one()
    waiting, joined = await settle(session, page.workspace_id, ids)
    if joined:
        noted = (
            select(PageReference.created_at)
            .where(
                PageReference.page_id == page_id,
                PageReference.target_type == ReferenceTarget.INVITE,
                PageReference.target_id == Invite.id,
            )
            .scalar_subquery()
        )
        written_at = func.coalesce(noted, page.memory_sync_requested_at, func.now())
        for invite in await session.scalars(
            select(Invite)
            .where(Invite.id.in_(joined), Invite.accepted_at > written_at - _LATE)
            .order_by(Invite.id)
        ):
            await _add_late(session, invite, {"type": "page", "id": str(page_id)})
    return waiting


async def _add_late(session: AsyncSession, closed: Invite, ref: Ref) -> None:
    from syna.databases import handover

    invite = await handover.told_by(session, closed)
    if invite is None or ref in invite.mentioned_in:
        return
    if refs := await readable(session, invite, [ref]):
        invite.mentioned_in = [*refs, *invite.mentioned_in][:MAX_PLACES]
        await handover.tell(session, invite, invite.accepted_by_id)


# --- Telling -----------------------------------------------------------------------------


async def readable(session: AsyncSession, invite: Invite, refs: list[Ref]) -> list[Ref]:
    """Of these places, those who accepted the invitation can open now, each once."""
    principal = Principal(user_id=invite.accepted_by_id, two_step_verified=True)
    found: list[Ref] = []
    met: set[tuple[str, uuid.UUID]] = set()
    for batch in itertools.batched(refs, _BATCH):
        there = await _places(session, principal, invite.workspace_id, batch, met)
        found += [ref for ref, _, _ in there]
        if len(found) >= MAX_PLACES:
            break
    return found[:MAX_PLACES]


async def places(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, refs: list[Ref]
) -> tuple[list[Place], int | None]:
    """How the places the reader can open now read for them, and the highest level of these."""
    found = await _places(session, principal, workspace_id, refs)
    return [place for _, place, _ in found], max((rank for _, _, rank in found), default=None)


def any_open(principal: Principal, invite_id: ColumnElement[uuid.UUID]) -> ColumnElement[bool]:
    """Whether the reader can open now one of the places kept for the invitation: in one
    query, what ``places`` finds."""
    scope = permissions.access_scope_cte(principal)
    ref = func.jsonb_array_elements(Invite.mentioned_in).table_valued("value")
    kind = ref.c.value.cast(JSONB)["type"].astext
    ref_id = ref.c.value.cast(JSONB)["id"].astext.cast(Uuid)

    def page(id_: ColumnElement) -> ColumnElement[bool]:
        return exists().where(
            Page.id == id_,
            Page.workspace_id == Invite.workspace_id,
            Page.trashed_at.is_(None),
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )

    item = exists().where(
        MemoryItem.id == CommentThread.target_id,
        MemoryItem.workspace_id == Invite.workspace_id,
        MemoryItem.kind != MemoryKind.PAGE,
        memory_access.readable(principal, scope),
        memory_access.evidence_readable(principal, scope),
    )
    comment = exists().where(
        Comment.id == ref_id,
        Comment.deleted_at.is_(None),
        CommentThread.id == Comment.thread_id,
        or_(
            and_(CommentThread.target_type == "page", page(CommentThread.target_id)),
            and_(CommentThread.target_type == "memory_item", item),
        ),
    )
    message = exists(_open_messages(principal, Invite.workspace_id).where(Message.id == ref_id))
    return exists(
        select(1)
        .select_from(Invite)
        .join(ref, true())
        .where(
            Invite.id == invite_id,
            or_(
                and_(kind == "page", page(ref_id)),
                and_(kind == "comment", comment),
                and_(kind == "message", message),
            ),
        )
    )


@dataclass(frozen=True, slots=True)
class _Found:
    # Two mentions in the same page, discussion or conversation are one place.
    key: tuple[str, uuid.UUID]
    place: Place
    level_rank: int


async def _places(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    refs: Iterable[Ref],
    met: set[tuple[str, uuid.UUID]] | None = None,
) -> list[tuple[Ref, Place, int]]:
    """``met``: the places found before, which are not found again."""
    refs = list(refs)
    ids: dict[str, set[uuid.UUID]] = {"page": set(), "comment": set(), "message": set()}
    for ref in refs:
        ids[ref["type"]].add(uuid.UUID(ref["id"]))
    slug = await session.scalar(select(Workspace.slug).where(Workspace.id == workspace_id))
    if slug is None or not refs:
        return []
    found = {
        **await _comment_places(session, principal, workspace_id, slug, ids["comment"]),
        **await _message_places(session, principal, workspace_id, slug, ids["message"]),
        **await _page_places(session, principal, workspace_id, slug, ids["page"]),
    }
    met = set() if met is None else met
    result = []
    for ref in refs:
        one = found.get((ref["type"], uuid.UUID(ref["id"])))
        if one is not None and one.key not in met:
            met.add(one.key)
            result.append((ref, one.place, one.level_rank))
    return result


type _FoundBy = dict[tuple[str, uuid.UUID], _Found]


async def _project_slugs(session: AsyncSession, ids: Collection[uuid.UUID]) -> dict:
    rows = await session.execute(select(Project.id, Project.slug).where(Project.id.in_(ids)))
    return dict(rows.tuples().all())


async def _page_places(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    slug: str,
    ids: set[uuid.UUID],
) -> _FoundBy:
    pages = await targets.find(session, principal, "page", ids)
    projects = await _project_slugs(session, {page.project_id for page in pages.values()})
    return {
        ("page", page.id): _Found(
            ("page", page.id),
            Place(
                "page", page.title or None, weblinks.page(slug, projects[page.project_id], page.id)
            ),
            page.level_rank,
        )
        for page in pages.values()
        if page.workspace_id == workspace_id
    }


async def _comment_places(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    slug: str,
    ids: set[uuid.UUID],
) -> _FoundBy:
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(
                Comment.id, Comment.thread_id, CommentThread.target_type, CommentThread.target_id
            )
            .join(CommentThread, CommentThread.id == Comment.thread_id)
            .where(Comment.id.in_(ids), Comment.deleted_at.is_(None))
        )
    ).all()
    on: dict[tuple[str, uuid.UUID], targets.Target] = {}
    for kind in {row.target_type for row in rows}:
        there = {row.target_id for row in rows if row.target_type == kind}
        for id_, target in (await targets.find(session, principal, kind, there)).items():
            on[kind, id_] = target
    projects = await _project_slugs(session, {target.project_id for target in on.values()})
    found: _FoundBy = {}
    for row in rows:
        target = on.get((row.target_type, row.target_id))
        if target is None or target.workspace_id != workspace_id:
            continue
        if target.type == "page":
            path = weblinks.page(
                slug, projects[target.project_id], target.id, comment_thread_id=row.thread_id
            )
        else:
            path = weblinks.memory_item(slug, target.id, comment_thread_id=row.thread_id)
        found["comment", row.id] = _Found(
            ("comment", row.thread_id),
            Place("comment", target.title or None, path),
            target.level_rank,
        )
    return found


def _open_messages(principal: Principal, workspace_id: Any) -> Select:
    from syna.messaging.access import readable_conversations
    from syna.messaging.messages import content_visible

    conversations = readable_conversations(principal).with_only_columns(Conversation.id)
    place = aliased(Conversation)
    return (
        select(
            Message.id,
            Message.thread_root_id,
            place.id.label("conversation_id"),
            place.name,
            place.level_rank,
        )
        .join(place, place.id == Message.conversation_id)
        .where(
            Message.deleted_at.is_(None),
            content_visible(principal),
            place.workspace_id == workspace_id,
            exists(conversations.where(Conversation.id == place.id)),
        )
    )


async def _message_places(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    slug: str,
    ids: set[uuid.UUID],
) -> _FoundBy:
    if not ids:
        return {}
    rows = await session.execute(_open_messages(principal, workspace_id).where(Message.id.in_(ids)))
    return {
        ("message", row.id): _Found(
            ("conversation", row.conversation_id),
            Place(
                "message",
                f"#{row.name}" if row.name else None,
                weblinks.message(slug, row.conversation_id, row.id, row.thread_root_id),
            ),
            row.level_rank or 0,
        )
        for row in rows
    }
