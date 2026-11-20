"""Ask Syna over REST: answers (JSON or a stream), saved conversations, knowledge health.

Streaming protocol (``POST /ask/stream``, ``text/event-stream``)
-----------------------------------------------------------------
Errors found before the answer starts (validation, scope, rate limit) are
ordinary JSON error responses. Then the body is a sequence of server-sent
events, each ``event: <name>`` and one ``data:`` line of JSON:

* ``start``: :class:`AskStartEvent`, the query searched and the numbered
  sources given to the model;
* ``token`` (zero or more): :class:`AskTokenEvent`, the next piece of the
  answer, already cleaned (valid citations only, no links);
* ``result``: :class:`AskTurnOut`, the saved turn. The last event, also
  after a failure of the provider (``outcome`` ``provider_error``): it is
  authoritative, so a client replaces the streamed text with ``answer``;
* ``error`` instead of ``result``, only when Syna itself failed:
  :class:`AskStreamError`. Nothing was saved; the question can be asked again.

When the client goes away after ``start`` and before ``result`` (the asker
stopped the answer), the turn is saved with ``stopped`` and the text streamed
until then.
"""

import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from syna import errors, events, permissions
from syna.ask import conversations, health, proposals, service
from syna.ask.models import AskConversation
from syna.ask.schemas import (
    AskConversationDetail,
    AskConversationOut,
    AskConversationPage,
    AskConversationUpdate,
    AskFeedbackIn,
    AskPreferences,
    AskProposalApply,
    AskProposalOut,
    AskProposalPreview,
    AskRequest,
    AskSourceOut,
    AskStartEvent,
    AskStreamError,
    AskSuggestionOut,
    AskSuggestions,
    AskTokenEvent,
    AskTurnOut,
    AskUnansweredOut,
    AskUnansweredPage,
    AskUnansweredUpdate,
    UnansweredKind,
    UnansweredStatus,
)
from syna.ask.service import AskResult, AskStart, HistoryTurn
from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.db import SessionDep, SessionLocal
from syna.errors import ApiError
from syna.memory import access
from syna.memory.models import MemoryItem, MemoryKind, mirrored
from syna.permissions import Principal, ProjectAccess, require_project_role

router = APIRouter(tags=["ask"])
logger = logging.getLogger(__name__)

SUGGESTIONS = 5


# --- Rate limit -------------------------------------------------------------------


class AskThrottle:
    """Questions per person over a sliding window, in the memory of the API process
    (like the sign-in throttle: one process, cleared by a restart)."""

    max_questions = 30
    window = timedelta(minutes=5)

    def __init__(self) -> None:
        self._asked: dict[uuid.UUID, deque[float]] = {}

    def attempt(self, user_id: uuid.UUID) -> int | None:
        """Count a question, or return the seconds to wait."""
        now = time.monotonic()
        window = self.window.total_seconds()
        asked = self._asked.setdefault(user_id, deque())
        while asked and now - asked[0] >= window:
            asked.popleft()
        if len(asked) >= self.max_questions:
            return max(1, round(asked[0] + window - now))
        asked.append(now)
        return None

    def clear(self) -> None:
        self._asked.clear()


throttle = AskThrottle()


def _check_rate(principal: Principal) -> None:
    wait = throttle.attempt(principal.user_id)
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "ask.rate_limited",
            "Too many questions in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )


# --- Asking -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Ask:
    """A request checked against the caller's access, ready to answer."""

    workspace_id: uuid.UUID | None
    project_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    history: list[HistoryTurn]


def _scope_mismatch() -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "ask.scope_mismatch",
        "A conversation keeps the scope it started with",
    )


async def _prepare(session: AsyncSession, principal: Principal, payload: AskRequest) -> _Ask:
    workspace_id, project_id = payload.workspace_id, payload.project_id
    history: list[HistoryTurn] = []
    if payload.conversation_id is not None:
        conversation = await conversations.get_conversation(
            session, principal, payload.conversation_id
        )
        asked = (workspace_id, project_id)
        if asked != (None, None) and asked not in {
            (conversation.workspace_id, conversation.project_id),
            (None, conversation.project_id),
        }:
            raise _scope_mismatch()
        workspace_id, project_id = conversation.workspace_id, conversation.project_id
        history = await conversations.history(session, principal, conversation)
    if project_id is not None:
        project = await permissions.require_project_access(session, principal, project_id)
        if workspace_id is not None and workspace_id != project.workspace_id:
            raise _scope_mismatch()
        workspace_id = project.workspace_id
    elif workspace_id is not None:
        await permissions.require_workspace_access(session, principal, workspace_id)
    _check_rate(principal)
    return _Ask(
        workspace_id=workspace_id,
        project_id=project_id,
        conversation_id=payload.conversation_id,
        history=history,
    )


def _events(
    session: AsyncSession, principal: Principal, payload: AskRequest, ask: _Ask
) -> AsyncIterator[AskStart | str | AskResult]:
    return service.stream(
        session,
        principal,
        payload.question,
        workspace_ids=[ask.workspace_id] if ask.workspace_id else None,
        project_ids=[ask.project_id] if ask.project_id else None,
        filters=payload.filters.search_filters(),
        history=ask.history,
        mode=payload.mode,
    )


async def _save(
    session: AsyncSession, principal: Principal, payload: AskRequest, ask: _Ask, result: AskResult
) -> AskTurnOut:
    """Save the turn, feed knowledge health, emit ``ask.answer``; the caller commits."""
    conversation, turn = await conversations.record(
        session,
        principal,
        conversation_id=ask.conversation_id,
        workspace_id=ask.workspace_id,
        project_id=ask.project_id,
        mode=payload.mode,
        result=result,
    )
    if result.outcome == "not_covered":
        entry_id = await health.log(
            session,
            principal.user_id,
            workspace_id=ask.workspace_id,
            project_id=ask.project_id,
            kind="not_covered",
            question=result.question,
        )
        turn.logged_unanswered = entry_id is not None
        await session.flush()
    # A read, like a search: a signal for other domains, not written to the audit log
    # (its time and author would tell who asked a question of the health feed).
    await events.emit(
        session,
        "ask.answer",
        workspace_id=result.workspace_id or ask.workspace_id,
        target_type="ask_turn",
        target_id=turn.id,
        metadata={"conversation_id": conversation.id},
        audit=False,
    )
    [shown] = await conversations.turns_out(session, principal, [turn])
    return shown


@router.post("/ask", responses=errors.responses(403, 404, 422, 429))
async def ask_question(
    payload: AskRequest, principal: PrincipalDep, session: SessionDep
) -> AskTurnOut:
    """Ask a question; the answer comes with the sources it cites, and is saved.

    The answer uses only what the caller can read, says plainly when that
    knowledge does not cover the question, and never contains links: render it
    as text and its citations [n] as links to `sources`.
    """
    ask = await _prepare(session, principal, payload)
    result = await service.last_result(_events(session, principal, payload, ask))
    await session.rollback()
    shown = await _save(session, principal, payload, ask, result)
    await session.commit()
    return shown


async def _save_stopped(
    session: AsyncSession,
    principal: Principal,
    payload: AskRequest,
    ask: _Ask,
    events: AsyncIterator[AskStart | str | AskResult],
    result: AskResult,
) -> None:
    """Save a stopped answer, shielded from the cancellation that stopped it."""
    with anyio.CancelScope(shield=True):
        try:
            await events.aclose()
            await session.rollback()
            await _save(session, principal, payload, ask, result)
            await session.commit()
        except Exception:
            logger.exception("Saving a stopped answer failed")


def _sse(event: str, data: BaseModel) -> bytes:
    return f"event: {event}\ndata: {data.model_dump_json()}\n\n".encode()


@router.post(
    "/ask/stream",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Server-sent events: `start`, `token`..., `result` "
            "(see AskStartEvent, AskTokenEvent, AskTurnOut).",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        },
        **errors.responses(403, 404, 422, 429),
    },
)
async def ask_question_stream(
    payload: AskRequest, principal: PrincipalDep, session: SessionDep
) -> StreamingResponse:
    """Ask a question and receive the answer as it is written (server-sent events).

    Events: `start` (the sources given to the model), `token` (pieces of the
    answer), then `result`, the saved turn, which is authoritative: replace
    the streamed text with its `answer`. `result` is also sent when the
    provider fails mid-way.
    """
    ask = await _prepare(session, principal, payload)
    await session.commit()

    async def body() -> AsyncIterator[bytes]:
        async with SessionLocal() as stream_session:
            events = _events(stream_session, principal, payload, ask)
            start, written, result = None, [], None
            try:
                async for event in events:
                    if isinstance(event, AskStart):
                        # Retrieval is over: no transaction stays open while the model writes.
                        await stream_session.rollback()
                        start = event
                        sources = [AskSourceOut.of(source) for source in event.sources]
                        yield _sse("start", AskStartEvent(query=event.query, sources=sources))
                    elif isinstance(event, str):
                        written.append(event)
                        yield _sse("token", AskTokenEvent(text=event))
                    else:
                        result = event
                shown = await _save(stream_session, principal, payload, ask, result)
                await stream_session.commit()
            except Exception:
                logger.exception("Answering a question failed")
                yield _sse("error", AskStreamError())
                return
            except (asyncio.CancelledError, GeneratorExit):
                # The client went away: the asker stopped the answer.
                if start is not None and result is None:
                    stopped = service.stopped(start, payload.question, "".join(written))
                    await _save_stopped(stream_session, principal, payload, ask, events, stopped)
                raise
            yield _sse("result", shown)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- Conversations ------------------------------------------------------------------


@router.get("/ask/conversations")
async def list_ask_conversations(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: Annotated[
        uuid.UUID | None, Query(description="Only conversations asked of this workspace.")
    ] = None,
    q: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Only titles containing this text (case and accents ignored).",
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AskConversationPage:
    """The caller's own conversations, most recent first. Nobody else can see them."""
    rows, total = await conversations.list_conversations(
        session, principal, limit=limit, offset=offset, workspace_id=workspace_id, q=q
    )
    return AskConversationPage(
        items=[AskConversationOut.model_validate(row, from_attributes=True) for row in rows],
        total=total,
    )


async def _detail(
    session: AsyncSession, principal: Principal, conversation: AskConversation
) -> AskConversationDetail:
    turns = await conversations.turns_of(session, conversation)
    return AskConversationDetail(
        **AskConversationOut.model_validate(conversation, from_attributes=True).model_dump(),
        turns=await conversations.turns_out(session, principal, turns),
    )


@router.get("/ask/conversations/{conversation_id}", responses=errors.responses(403, 404))
async def get_ask_conversation(
    conversation_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AskConversationDetail:
    """A conversation, checked again against the caller's current access.

    Sources they can no longer read become placeholders; an answer that relied
    on them is withheld (`withheld`), the question stays.
    """
    conversation = await conversations.get_conversation(session, principal, conversation_id)
    return await _detail(session, principal, conversation)


@router.patch("/ask/conversations/{conversation_id}", responses=errors.responses(403, 404))
async def rename_ask_conversation(
    conversation_id: uuid.UUID,
    payload: AskConversationUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> AskConversationOut:
    conversation = await conversations.rename(session, principal, conversation_id, payload.title)
    await session.commit()
    return AskConversationOut.model_validate(conversation, from_attributes=True)


@router.delete(
    "/ask/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=errors.responses(403, 404),
)
async def delete_ask_conversation(
    conversation_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Delete a conversation at once and completely (there is no trash)."""
    await conversations.delete_conversation(session, principal, conversation_id)
    await session.commit()


@router.put(
    "/ask/conversations/{conversation_id}/turns/{turn_id}/feedback",
    responses=errors.responses(403, 404),
)
async def set_ask_feedback(
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    payload: AskFeedbackIn,
    principal: PrincipalDep,
    session: SessionDep,
) -> AskTurnOut:
    """Thumbs up or down on an answer. A down-vote on an answer of a workspace or a
    project also feeds its knowledge health as "answered badly", anonymously."""
    conversation, turn = await conversations.get_turn(session, principal, conversation_id, turn_id)
    voted_down = payload.vote == "down" and turn.feedback != "down"
    turn.feedback = payload.vote
    turn.feedback_reason = payload.reason if payload.vote == "down" else None
    restrictions = None
    if voted_down and turn.outcome == "answered":
        # Not logged when what the answer relied on cannot be established any more.
        restrictions = await health.restrictions_of(session, turn)
    if restrictions is not None:
        await health.log(
            session,
            principal.user_id,
            workspace_id=conversation.workspace_id,
            project_id=conversation.project_id,
            kind="answered_badly",
            question=turn.question,
            reason=payload.reason or None,
            restrictions=restrictions,
        )
    await session.flush()
    [shown] = await conversations.turns_out(session, principal, [turn])
    await session.commit()
    return shown


@router.get("/ask/preferences")
async def get_ask_preferences(principal: PrincipalDep, session: SessionDep) -> AskPreferences:
    return AskPreferences(log_questions=await health.logs_questions(session, principal.user_id))


@router.put("/ask/preferences")
async def update_ask_preferences(
    payload: AskPreferences, principal: PrincipalDep, session: SessionDep
) -> AskPreferences:
    await health.set_preference(session, principal.user_id, payload.log_questions)
    await session.commit()
    return payload


# --- Proposals (agent mode) ---------------------------------------------------------


def _proposal_out(shown: proposals.Shown) -> AskProposalOut:
    proposal = shown.proposal
    restricted = shown.restricted
    return AskProposalOut(
        id=proposal.id,
        conversation_id=proposal.conversation_id,
        turn_id=proposal.turn_id,
        tool=proposal.tool,
        status=shown.status,
        restricted=restricted,
        arguments=None if restricted else proposal.arguments,
        preview=None if restricted else AskProposalPreview.model_validate(proposal.preview),
        editable=proposals.editable(proposal) if shown.status == "pending" else [],
        level_floor=proposal.level_floor,
        result=None if restricted else proposal.result,
        expires_at=proposal.expires_at,
        decided_at=proposal.decided_at,
        created_at=proposal.created_at,
    )


@router.get("/ask/conversations/{conversation_id}/proposals", responses=errors.responses(403, 404))
async def list_ask_proposals(
    conversation_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> list[AskProposalOut]:
    """The writes the assistant proposed in a conversation, oldest first, each checked again:
    one whose inputs or target the asker no longer reads shows only its status
    (`restricted`). A browser session only (403 `auth.session_required`)."""
    shown = await proposals.list_proposals(session, principal, conversation_id)
    return [_proposal_out(entry) for entry in shown]


@router.post(
    "/ask/conversations/{conversation_id}/proposals/{proposal_id}/apply",
    responses=errors.responses(403, 404, 409, 422),
)
async def apply_ask_proposal(
    conversation_id: uuid.UUID,
    proposal_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
    payload: AskProposalApply | None = None,
) -> AskProposalOut:
    """Confirm a proposal: the write is made as the asker, recorded as written by the
    assistant (`assistant.write` in the audit log). A browser session of the asker only
    (403 `auth.session_required`).

    `edits` may change the project, the level (never below `level_floor`: 422
    `ask.proposal_level_below_floor`) and the title, as `editable` lists. Refusals: 409
    `ask.proposal_not_pending`, `ask.proposal_expired`, `ask.proposal_stale` (more people
    would read it than the preview showed: `params.preview` is the new preview, confirm
    again), `ask.proposal_outdated` (what it was made from, its target or the page changed
    since: it can no longer be applied), `ask.proposal_failed` (`params.code` is the
    refusal of the write); 422 `ask.proposal_edit_invalid`, `ask.proposal_edit_refused`.
    """
    edits = payload.edits if payload is not None else None
    proposal = await proposals.apply(session, principal, conversation_id, proposal_id, edits)
    return _proposal_out(proposals.Shown(proposal, "applied", restricted=False))


@router.post(
    "/ask/conversations/{conversation_id}/proposals/{proposal_id}/discard",
    responses=errors.responses(403, 404, 409),
)
async def discard_ask_proposal(
    conversation_id: uuid.UUID,
    proposal_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> AskProposalOut:
    """Drop a pending proposal; nothing is written. A browser session only (403
    `auth.session_required`)."""
    proposal = await proposals.discard(session, principal, conversation_id, proposal_id)
    return _proposal_out(proposals.Shown(proposal, proposal.status, restricted=False))


# --- Knowledge health ---------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/ask/unanswered", responses=errors.responses(403, 404))
async def list_ask_unanswered(
    workspace_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    project_id: uuid.UUID | None = None,
    status_: Annotated[UnansweredStatus | None, Query(alias="status")] = "open",
    kind: UnansweredKind | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AskUnansweredPage:
    """Questions Ask Syna could not answer, and answers voted down, most asked first.

    For workspace owners and admins (everything) and project editors (their
    projects). Who asked is never recorded.
    """
    rows, total = await health.list_entries(
        session,
        principal,
        workspace_id,
        project_id=project_id,
        status_=status_,
        kind=kind,
        limit=limit,
        offset=offset,
    )
    openable = await health.readable_pages(
        session, principal, {row.page_id for row in rows if row.page_id}
    )
    return AskUnansweredPage(items=[_unanswered_out(row, openable) for row in rows], total=total)


def _unanswered_out(row, openable: set[uuid.UUID]) -> AskUnansweredOut:
    out = AskUnansweredOut.model_validate(row, from_attributes=True)
    return out.model_copy(update={"page_id": row.page_id if row.page_id in openable else None})


@router.patch(
    "/workspaces/{workspace_id}/ask/unanswered/{entry_id}",
    responses=errors.responses(403, 404, 422),
)
async def review_ask_unanswered(
    workspace_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: AskUnansweredUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> AskUnansweredOut:
    """Dismiss a question, mark it as addressed (optionally with the page that now
    answers it) or open it again."""
    entry = await health.review(
        session,
        principal,
        workspace_id,
        entry_id,
        status_=payload.status,
        page_id=payload.page_id if payload.status == "addressed" else None,
    )
    await session.commit()
    return _unanswered_out(entry, {entry.page_id} if entry.page_id else set())


# --- Suggestions ----------------------------------------------------------------------


def suggested_question(title: str) -> str:
    """A question about a page that its own retrieval answers: the words of its title."""
    return f"What is «{' '.join(title.split())}» about?"


@router.get("/projects/{project_id}/ask/suggestions")
async def get_ask_suggestions(
    project_id: uuid.UUID,
    _: Annotated[ProjectAccess, Depends(require_project_role())],
    principal: PrincipalDep,
    session: SessionDep,
) -> AskSuggestions:
    """Recently updated pages of the project the caller can read, as topics to ask about."""
    items = await session.scalars(
        access.readable_items(principal, project_id=project_id)
        .where(MemoryItem.kind == MemoryKind.PAGE, MemoryItem.title.is_not(None))
        .order_by(MemoryItem.updated_at.desc(), MemoryItem.id)
        .limit(SUGGESTIONS)
    )
    return AskSuggestions(
        items=[
            AskSuggestionOut(
                title=item.title,
                question=suggested_question(item.title),
                item_id=item.id,
                page_id=mirrored(item).page_id,
                whiteboard_id=mirrored(item).whiteboard_id,
            )
            for item in items
        ]
    )
