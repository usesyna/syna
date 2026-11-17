"""Saved conversations: private to the asker, checked again every time they are read.

Nobody but the asker reaches a conversation: no role, not workspace owners,
not instance admins. A token sees only the conversations within its limits
(its workspace, its projects).

Showing a turn re-resolves every item it relied on with the asker's current
access (``syna.memory.access.resolve_references``):

* a source that is still readable is shown with its current title, link and
  level, and the excerpt that was used;
* the others collapse into one placeholder per state, with nothing about them;
* the answer text is shown only while every item it depended on (the sources
  given to the model and those of the earlier answers a follow-up was built
  on) is readable. Otherwise it is withheld: the question stays, with a notice.

So a raised level, a trash, a project or workspace membership that ends, all
apply at once to what was saved. A conversation asked in a workspace that
requires two-step verification is out of reach of a credential that does not
satisfy it (``syna.permissions``): left out of the list, 403
``workspace.two_step_required`` when opened.

When an item is purged for good, the excerpts saved from it and the answers
that depended on it are blanked in storage (:func:`forget_item`).
"""

import itertools
import uuid
from collections.abc import Sequence
from typing import Any

from fastapi import status
from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.ask.models import AskConversation, AskTurn
from syna.ask.schemas import AskSourceOut, AskTurnOut
from syna.ask.service import MAX_HISTORY_TURNS, AskResult, HistoryTurn, Mode
from syna.errors import ApiError
from syna.memory import access
from syna.memory.access import ReferenceState
from syna.memory.models import MemoryItem, MemoryKind
from syna.permissions import Principal
from syna.search.text import fold

TITLE_LENGTH = 120


def conversation_not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND, "ask.conversation_not_found", "Conversation not found"
    )


def _own(principal: Principal) -> list[ColumnElement[bool]]:
    conditions = [AskConversation.user_id == principal.user_id]
    if principal.workspace_id is not None:
        conditions.append(AskConversation.workspace_id == principal.workspace_id)
    if principal.project_ids is not None:
        conditions.append(AskConversation.project_id.in_(principal.project_ids))
    return conditions


async def _visible(session: AsyncSession, principal: Principal) -> list[ColumnElement[bool]]:
    conditions = _own(principal)
    held = await permissions.workspaces_requiring_two_step(session, principal)
    if held:
        conditions.append(
            or_(AskConversation.workspace_id.is_(None), AskConversation.workspace_id.not_in(held))
        )
    return conditions


async def get_conversation(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID, *, lock: bool = False
) -> AskConversation:
    stmt = select(AskConversation).where(
        AskConversation.id == conversation_id, *await _visible(session, principal)
    )
    if lock:
        stmt = stmt.with_for_update()
    conversation = await session.scalar(stmt)
    if conversation is None:
        held = await session.scalar(
            select(AskConversation.workspace_id).where(
                AskConversation.id == conversation_id, *_own(principal)
            )
        )
        if held is not None:
            # Raises 403 workspace.two_step_required for a workspace held by two-step.
            await permissions.require_workspace_access(session, principal, held)
        raise conversation_not_found()
    return conversation


async def list_conversations(
    session: AsyncSession,
    principal: Principal,
    *,
    limit: int,
    offset: int,
    workspace_id: uuid.UUID | None = None,
    q: str | None = None,
) -> tuple[list[AskConversation], int]:
    """The caller's conversations, of one workspace and with a title containing ``q`` if given.

    ``q`` is compared without case or accents.
    """
    conditions = await _visible(session, principal)
    if workspace_id is not None:
        conditions.append(AskConversation.workspace_id == workspace_id)
    if q and q.strip():
        title = func.lower(func.unaccent(AskConversation.title))
        conditions.append(title.contains(fold(" ".join(q.split())), autoescape=True))
    total = await session.scalar(
        select(func.count()).select_from(AskConversation).where(*conditions)
    )
    rows = await session.scalars(
        select(AskConversation)
        .where(*conditions)
        .order_by(AskConversation.updated_at.desc(), AskConversation.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total or 0


async def rename(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID, title: str
) -> AskConversation:
    conversation = await get_conversation(session, principal, conversation_id, lock=True)
    conversation.title = title
    await session.flush()
    return conversation


async def delete_conversation(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID
) -> None:
    """Immediate and complete: the turns go with it."""
    conversation = await get_conversation(session, principal, conversation_id, lock=True)
    await session.execute(delete(AskConversation).where(AskConversation.id == conversation.id))


async def record(
    session: AsyncSession,
    principal: Principal,
    *,
    conversation_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    mode: Mode,
    result: AskResult,
) -> tuple[AskConversation, AskTurn]:
    """Save a turn, in a new conversation or at the end of the given one."""
    if conversation_id is None:
        conversation = AskConversation(
            user_id=principal.user_id,
            title=result.question[:TITLE_LENGTH],
            workspace_id=workspace_id,
            project_id=project_id,
        )
        session.add(conversation)
        await session.flush()
    else:
        conversation = await get_conversation(session, principal, conversation_id, lock=True)
        conversation.updated_at = func.now()
    turn = AskTurn(
        conversation_id=conversation.id,
        question=result.question,
        mode=mode,
        outcome=result.outcome,
        answer=result.answer,
        sources=[
            {
                "number": source.number,
                "item_id": str(source.passage.item_id),
                "chunk_id": str(source.passage.chunk_id),
                "excerpt": source.passage.text,
            }
            for source in result.sources
        ],
        item_ids=list(result.item_ids),
        workspace_id=result.workspace_id,
        level_rank=result.level_rank,
        ceiling_limited=result.ceiling_limited,
        workspaces_left_out=result.workspaces_left_out,
        retryable=result.retryable,
        model=result.model,
        query=result.query,
        stopped=result.stopped,
    )
    session.add(turn)
    await session.flush()
    await session.refresh(conversation)
    return conversation, turn


async def turns_of(session: AsyncSession, conversation: AskConversation) -> list[AskTurn]:
    return list(
        await session.scalars(
            select(AskTurn)
            .where(AskTurn.conversation_id == conversation.id)
            .order_by(AskTurn.created_at, AskTurn.id)
        )
    )


def _item_ids(turn: AskTurn) -> set[uuid.UUID]:
    return {*turn.item_ids, *(uuid.UUID(source["item_id"]) for source in turn.sources)}


def page_id_of(item: MemoryItem) -> uuid.UUID | None:
    if item.kind is not MemoryKind.PAGE or item.external_id is None:
        return None
    try:
        return uuid.UUID(item.external_id)
    except ValueError:
        return None


def _sources(
    stored: list[dict[str, Any]], references: dict[uuid.UUID, access.Reference]
) -> list[AskSourceOut]:
    shown: list[AskSourceOut] = []
    hidden: set[ReferenceState] = set()
    for source in stored:
        reference = references[uuid.UUID(source["item_id"])]
        if reference.state is not ReferenceState.AVAILABLE:
            hidden.add(reference.state)
            continue
        shown.append(
            AskSourceOut.of_item(
                reference.item,
                number=source["number"],
                chunk_id=uuid.UUID(source["chunk_id"]),
                excerpt=source["excerpt"],
                page_id=page_id_of(reference.item),
            )
        )
    for state in (ReferenceState.RESTRICTED, ReferenceState.REMOVED):
        if state in hidden:
            shown.append(AskSourceOut(state=state.value))
    return shown


def _readable(turn: AskTurn, references: dict[uuid.UUID, access.Reference]) -> bool:
    return all(references[item_id].state is ReferenceState.AVAILABLE for item_id in _item_ids(turn))


async def turns_out(
    session: AsyncSession, principal: Principal, turns: Sequence[AskTurn]
) -> list[AskTurnOut]:
    """The turns as the asker may see them now."""
    references = await access.resolve_references(
        session, principal, {item_id for turn in turns for item_id in _item_ids(turn)}
    )
    shown = []
    for turn in turns:
        withheld = turn.outcome == "answered" and not _readable(turn, references)
        shown.append(
            AskTurnOut(
                id=turn.id,
                conversation_id=turn.conversation_id,
                question=turn.question,
                mode=turn.mode,
                outcome=turn.outcome,
                answer=None if withheld else turn.answer,
                withheld=withheld,
                sources=_sources(turn.sources, references),
                ceiling_limited=turn.ceiling_limited,
                workspaces_left_out=turn.workspaces_left_out,
                retryable=turn.retryable,
                model=turn.model,
                feedback=turn.feedback,
                created_at=turn.created_at,
                query=turn.query,
                logged_unanswered=turn.logged_unanswered,
                stopped=turn.stopped,
            )
        )
    return shown


async def history(
    session: AsyncSession, principal: Principal, conversation: AskConversation
) -> list[HistoryTurn]:
    """The latest turns for rewriting a follow-up; withheld answers are left out."""
    turns = (await turns_of(session, conversation))[-MAX_HISTORY_TURNS:]
    references = await access.resolve_references(
        session, principal, {item_id for turn in turns for item_id in _item_ids(turn)}
    )
    return [
        HistoryTurn(
            question=turn.question,
            answer=turn.answer
            if turn.outcome == "answered" and _readable(turn, references)
            else None,
            level_rank=turn.level_rank or 0,
            workspace_id=turn.workspace_id,
            item_ids=tuple(turn.item_ids),
        )
        for turn in turns
    ]


async def get_turn(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID, turn_id: uuid.UUID
) -> tuple[AskConversation, AskTurn]:
    conversation = await get_conversation(session, principal, conversation_id)
    turn = await session.scalar(
        select(AskTurn)
        .where(AskTurn.id == turn_id, AskTurn.conversation_id == conversation.id)
        .with_for_update()
    )
    if turn is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "ask.turn_not_found", "Answer not found")
    return conversation, turn


# --- Purged items -------------------------------------------------------------------


async def forget_item(session: AsyncSession, item_id: uuid.UUID) -> None:
    """Blank what saved turns kept of a purged item: its excerpts and the answers built on it.

    The turn stays, with the question; showing it gives a "restricted" placeholder.
    """
    await forget_items(session, [item_id])


async def forget_items(session: AsyncSession, item_ids: Sequence[uuid.UUID]) -> None:
    """:func:`forget_item` for several items at once."""
    gone = {str(item_id) for item_id in item_ids}
    for batch in itertools.batched(sorted(gone), 200):
        turns = await session.scalars(
            select(AskTurn)
            .where(
                or_(
                    AskTurn.item_ids.overlap([uuid.UUID(item_id) for item_id in batch]),
                    *(AskTurn.sources.contains([{"item_id": item_id}]) for item_id in batch),
                )
            )
            .with_for_update()
        )
        for turn in turns:
            if any(str(item_id) in gone for item_id in turn.item_ids):
                turn.answer = None
            turn.sources = [
                {**source, "excerpt": ""} if source["item_id"] in gone else source
                for source in turn.sources
            ]
    await session.flush()


async def forget_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Before a workspace is deleted with its items, which emits no purge for each of them."""
    await forget_items(
        session,
        list(
            await session.scalars(
                select(MemoryItem.id).where(MemoryItem.workspace_id == workspace_id)
            )
        ),
    )


async def _on_memory_item_purge(session: AsyncSession, event: events.Event) -> None:
    await forget_item(session, uuid.UUID(str(event.target_id)))


events.subscribe(_on_memory_item_purge, actions=["memory_item.purge"])
