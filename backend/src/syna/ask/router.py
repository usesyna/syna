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

In agent mode (``syna.ask.agent``; ``start`` says ``mode: "agent"`` and has no
sources), these come between ``start`` and ``result``, in the order they happen:

* ``tool``: :class:`AskToolEvent`, a tool starts or ends (name, short label, and
  at the end its outcome); never what it read;
* ``source``: :class:`AskSourceEvent`, content newly given to the model, with the
  numbers the answer cites;
* ``view``: :class:`AskShownRows`, rows to show in the table of the database the question
  is asked from (``database`` of the request);
* ``proposal``: :class:`AskProposalOut`, a write proposed for the person to
  confirm or discard (``/ask/conversations/{id}/proposals/{id}/apply``);
* ``token``: the text of each model round. A round that ends in tool calls is
  followed by ``tool`` events: what was streamed before them is a note of the
  model, and the answer starts again after the last ``tool`` event.

``result`` then carries the turn's ``steps`` and ``proposals``. When the model
refuses tools before anything was given to it, a second ``start`` in answer mode
follows and the turn is answered from retrieved passages (``notice``
``agent_unavailable`` in ``result``). When the instance admin switched agent mode off
(``ask_agent_mode``), the question is answered in answer mode with the ``notice``
``agent_disabled``.

When the client goes away after ``start`` and before ``result`` (the asker
stopped the answer), the turn is saved with ``stopped`` and the text streamed
until then; the proposals of a stopped agent turn are discarded.
"""

import asyncio
import dataclasses
import logging
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from syna import errors, events, permissions
from syna.ask import (
    agent,
    conversations,
    database_chat,
    health,
    proposals,
    provenance,
    service,
    who,
)
from syna.ask.intent import ActionRequest, action_request
from syna.ask.models import AskConversation
from syna.ask.provenance import recheck
from syna.ask.schemas import (
    AskAnswerAction,
    AskAvailability,
    AskConversationDetail,
    AskConversationListItem,
    AskConversationOut,
    AskConversationPage,
    AskConversationUpdate,
    AskFeedbackIn,
    AskFilters,
    AskIntro,
    AskPerson,
    AskPreferences,
    AskProposalApply,
    AskProposalOut,
    AskRequest,
    AskSourceEvent,
    AskSourceOut,
    AskStartEvent,
    AskStreamError,
    AskSuggestionOut,
    AskSuggestions,
    AskTokenEvent,
    AskToolEvent,
    AskTurnOut,
    AskUnansweredOut,
    AskUnansweredPage,
    AskUnansweredUpdate,
    AskVerifiedAnswer,
    Notice,
    TurnMode,
    UnansweredKind,
    UnansweredStatus,
    WhoKnowsChoice,
)
from syna.ask.service import AskResult, AskStart, HistoryTurn
from syna.auth.models import User
from syna.auth.principal import PrincipalDep, SessionPrincipalDep, still_valid
from syna.db import ONLY_READS, SessionDep, SessionLocal
from syna.errors import ApiError
from syna.instance import settings as instance_settings
from syna.permissions import Principal, ProjectAccess, require_project_role
from syna.search import service as search
from syna.search.service import readable_now

router = APIRouter(tags=["ask"])
logger = logging.getLogger(__name__)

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
    database: database_chat.OpenDatabase | None = None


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
    database = None
    if payload.database is not None:
        database = database_chat.OpenDatabase(
            payload.database.id,
            payload.database.view_id,
            tuple(payload.database.row_ids),
            payload.database.unsaved.model_dump(exclude_unset=True)
            if payload.database.unsaved is not None
            else {},
        )
        place = await database_chat.require(session, principal, database)
        if place[0] != workspace_id or project_id not in (None, place[1]):
            raise _scope_mismatch()
    _check_rate(principal)
    return _Ask(
        workspace_id=workspace_id,
        project_id=project_id,
        conversation_id=payload.conversation_id,
        history=history,
        database=database,
    )


async def _action_events(
    question: str, action: ActionRequest
) -> AsyncIterator[AskStart | AskResult]:
    question = question.strip()[: service.MAX_QUESTION_LENGTH]
    yield AskStart(question, [])
    yield AskResult("answered", question, question, action.help, [])


def _events(
    session: AsyncSession, principal: Principal, payload: AskRequest, ask: _Ask
) -> AsyncIterator[AskStart | str | AskResult]:
    if action := action_request(payload.question):
        return _action_events(payload.question, action)
    return service.stream(
        session,
        principal,
        payload.question,
        workspace_ids=[ask.workspace_id] if ask.workspace_id else None,
        project_ids=[ask.project_id] if ask.project_id else None,
        filters=payload.filters.search_filters(),
        history=ask.history,
        mode=payload.answer_mode(),
    )


@dataclass(frozen=True, slots=True)
class _Saved:
    """How a turn is saved: its mode, and for an agent turn its id and the conversation it
    may have created before its first proposal."""

    mode: TurnMode
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None = None
    new_conversation_id: uuid.UUID | None = None


def _saved(
    payload: AskRequest,
    ask: _Ask,
    turn: agent.AgentTurn | None,
    stream_ids: tuple[uuid.UUID, uuid.UUID] | None = None,
) -> _Saved:
    conversation_id, turn_id = stream_ids or (None, None)
    existing = turn.conversation_id if turn and turn.conversation_exists else ask.conversation_id
    mode = "agent" if turn is not None else payload.answer_mode()
    return _Saved(mode, existing, turn_id, None if existing else conversation_id)


async def _save(
    session: AsyncSession,
    principal: Principal,
    ask: _Ask,
    result: AskResult,
    saved: _Saved,
    notice: Notice | None = None,
) -> AskTurnOut:
    """Save the turn, feed knowledge health, emit ``ask.answer``; the caller commits."""
    title = (
        await conversations.title_from_question(
            principal,
            result.question,
            result.workspace_id if result.model else None,
        )
        if saved.conversation_id is None and saved.mode != "sources_only"
        else None
    )
    conversation, turn = await conversations.record(
        session,
        principal,
        conversation_id=saved.conversation_id,
        workspace_id=ask.workspace_id,
        project_id=ask.project_id,
        mode=saved.mode,
        result=result,
        turn_id=saved.turn_id,
        title=title,
        new_conversation_id=saved.new_conversation_id,
    )
    if result.outcome == "not_covered":
        entry_id = await health.log(
            session,
            principal.user_id,
            workspace_id=ask.workspace_id,
            project_id=ask.project_id,
            kind="not_covered",
            question=result.question,
            steps=result.steps,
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
    [shown] = await conversations.turns_out(
        session, principal, [turn], conversation_title=conversation.title
    )
    people = None
    if result.outcome == "people":
        people = [AskPerson.of(person) for person in result.people]
    return shown.model_copy(update={"notice": notice, "people": people})


@router.post("/ask", responses=errors.responses(403, 404, 422, 429))
async def ask_question(
    payload: AskRequest, principal: PrincipalDep, session: SessionDep
) -> AskTurnOut:
    """Ask a question; the answer comes with the sources it cites, and is saved.

    The answer uses only what the caller can read, says plainly when that
    knowledge does not cover the question, and never contains links: render it
    as text and its citations [n] as links to `sources`. Always answer mode.
    """
    ask = await _prepare(session, principal, payload)
    result = await service.last_result(_events(session, principal, payload, ask))
    await session.rollback()
    shown = await _save(session, principal, ask, result, _saved(payload, ask, None))
    await session.commit()
    return shown


async def _save_stopped(
    session: AsyncSession,
    principal: Principal,
    ask: _Ask,
    events: AsyncIterator[object],
    result: AskResult,
    saved: _Saved,
) -> None:
    """Save a stopped answer, shielded from the cancellation that stopped it; what a stopped
    agent turn proposed is discarded."""
    with anyio.CancelScope(shield=True):
        try:
            await events.aclose()
            await session.rollback()
            if saved.mode == "agent" and saved.turn_id is not None:
                await proposals.discard_pending_of_turn(session, principal.user_id, saved.turn_id)
            await _save(session, principal, ask, result, saved)
            await session.commit()
        except Exception:
            logger.exception("Saving a stopped answer failed")


async def _discard_failed(session: AsyncSession, principal: Principal, turn_id: uuid.UUID) -> None:
    """A turn that failed is not saved: what it proposed is discarded."""
    with anyio.CancelScope(shield=True):
        try:
            await session.rollback()
            await proposals.discard_pending_of_turn(session, principal.user_id, turn_id)
            await session.commit()
        except Exception:
            logger.exception("Discarding the proposals of a failed turn failed")


async def _stream_allowed(
    principal: Principal,
    ask: _Ask,
    turn: agent.AgentTurn | None,
    start: AskStart | None,
    previews: Sequence[AskProposalOut] = (),
) -> bool:
    # Each delivery observes committed revocations, including changes made while
    # the provider was producing its next chunk.
    async with SessionLocal() as session:
        if not await still_valid(session, principal):
            return False
        if ask.project_id and not await permissions.get_project_access(
            session, principal, ask.project_id
        ):
            return False
        if ask.workspace_id and not await permissions.get_workspace_access(
            session, principal, ask.workspace_id
        ):
            return False
        if previews:
            current = await proposals.of_turns(session, principal, {p.turn_id for p in previews})
            visible = {
                p.proposal.id for entries in current.values() for p in entries if not p.restricted
            }
            if any(not p.restricted and p.id not in visible for p in previews):
                return False
        if turn is not None:
            return not (await recheck(session, turn.principal, turn.held, in_trash=True)).unreadable
        if start is None:
            return True
        inputs = {
            *start.history_items,
            *start.told_items,
            *(source.passage.item_id for source in start.sources),
        }
        current = await search.readable_now(
            session,
            principal,
            inputs,
            workspace_ids=[ask.workspace_id] if ask.workspace_id else None,
            project_ids=[ask.project_id] if ask.project_id else None,
        )
        return inputs == current.keys()


def _sse(event: str, data: BaseModel) -> bytes:
    return f"event: {event}\ndata: {data.model_dump_json()}\n\n".encode()


class _StreamRevoked(Exception):
    """The asker lost access to content the stream was using."""


@router.post(
    "/ask/stream",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Server-sent events: `start`, `token`..., `result` "
            "(see AskStartEvent, AskTokenEvent, AskTurnOut). The `start` event includes "
            "`conversation_id` and `turn_id` for finding the saved turn after a stop.",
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
    provider fails mid-way. In agent mode (see `mode` of the request) `tool`,
    `source` and `proposal` events come between `start` and `result`
    (AskToolEvent, AskSourceEvent, AskProposalOut).
    """
    ask = await _prepare(session, principal, payload)
    agent_mode = (
        payload.mode in (None, "agent")
        and payload.filters == AskFilters()
        and await agent.available(session, principal, ask.workspace_id)
        # Who to ask is found without a model, whatever the mode.
        and not await service.asks_who(
            session,
            principal,
            payload.question,
            workspace_ids=[ask.workspace_id] if ask.workspace_id else None,
        )
    )
    # Switched off by the instance admin: answered in answer mode, and told so.
    disabled = agent_mode and not (await instance_settings.get_settings(session)).ask_agent_mode
    agent_mode = agent_mode and not disabled
    await session.commit()

    async def body() -> AsyncIterator[bytes]:
        async with SessionLocal() as stream_session:
            conversation_id, turn_id = ask.conversation_id or uuid.uuid4(), uuid.uuid4()
            stream_ids = (conversation_id, turn_id)
            turn: agent.AgentTurn | None = None
            if agent_mode:
                assert ask.workspace_id is not None
                turn = agent.AgentTurn(
                    stream_session,
                    dataclasses.replace(principal, workspace_id=ask.workspace_id),
                    payload.question,
                    workspace_id=ask.workspace_id,
                    project_id=ask.project_id,
                    conversation_id=conversation_id,
                    conversation_exists=ask.conversation_id is not None,
                    history=ask.history,
                    turn_id=turn_id,
                    database=ask.database,
                )
                events: AsyncIterator[object] = turn.run()
            else:
                events = _events(stream_session, principal, payload, ask)
            start, written, result = None, [], None
            notice: Notice | None = "agent_disabled" if disabled else None

            async def readable() -> bool:
                # Read in a fresh transaction, including changes committed while the model wrote.
                try:
                    if not await still_valid(stream_session, principal):
                        return False
                    if (
                        ask.workspace_id is not None
                        and await permissions.get_workspace_access(
                            stream_session, principal, ask.workspace_id
                        )
                        is None
                    ):
                        return False
                    if (
                        ask.project_id is not None
                        and await permissions.get_project_access(
                            stream_session, principal, ask.project_id
                        )
                        is None
                    ):
                        return False
                    if turn is not None:
                        checked = await provenance.recheck(
                            stream_session, turn.principal, turn.held, in_trash=True
                        )
                        return not checked.unreadable
                    assert start is not None
                    ids = {
                        *start.history_items,
                        *start.told_items,
                        *(item for source in start.sources for item in source.input_ids),
                    }
                    return (
                        not ids
                        or (await readable_now(stream_session, principal, ids)).keys() == ids
                    )
                finally:
                    await stream_session.rollback()

            try:
                while result is None:
                    unavailable = False
                    async for event in events:
                        if isinstance(event, AskStart):
                            await stream_session.rollback()
                            start, written = event, []
                        previews = [event.proposal] if isinstance(event, agent.Proposed) else ()
                        if not isinstance(
                            event, (AskResult, agent.Unavailable)
                        ) and not await _stream_allowed(principal, ask, turn, start, previews):
                            start = None
                            await events.aclose()
                            if turn is not None:
                                await _discard_failed(stream_session, principal, turn.turn_id)
                            yield _sse("error", AskStreamError())
                            return
                        match event:
                            case AskStart():
                                if not await readable():
                                    raise _StreamRevoked
                                sources = await conversations.with_summaries(
                                    stream_session,
                                    principal,
                                    [AskSourceOut.of(source) for source in event.sources],
                                )
                                mode = "agent" if turn is not None else payload.answer_mode()
                                yield _sse(
                                    "start",
                                    AskStartEvent(
                                        query=event.query,
                                        conversation_id=conversation_id,
                                        turn_id=turn_id,
                                        sources=sources,
                                        mode=mode,
                                    ),
                                )
                            case str():
                                if not await readable():
                                    raise _StreamRevoked
                                written.append(event)
                                yield _sse("token", AskTokenEvent(text=event))
                            case agent.ToolStep():
                                if event.phase == "start":
                                    written.clear()
                                yield _sse(
                                    "tool",
                                    AskToolEvent(
                                        name=event.name,
                                        phase=event.phase,
                                        label=event.label,
                                        outcome=event.outcome,
                                    ),
                                )
                            case agent.NewSources():
                                if await readable():
                                    sources = await conversations.with_summaries(
                                        stream_session,
                                        principal,
                                        [AskSourceOut.of(source) for source in event.sources],
                                    )
                                    yield _sse("source", AskSourceEvent(sources=sources))
                            case agent.Proposed():
                                if await readable():
                                    yield _sse("proposal", event.proposal)
                            case agent.ShownRows():
                                if await readable():
                                    yield _sse("view", event.view)
                            case agent.Unavailable():
                                unavailable = True
                            case AskResult():
                                if start is not None and event.people:
                                    # Checked before they are told, and saved nowhere.
                                    told = who.item_ids(event.people)
                                    start = dataclasses.replace(start, told_items=told)
                                if turn is None and not await readable():
                                    raise _StreamRevoked
                                result = event
                    if unavailable:
                        # The model refused tools: answered from retrieved passages instead.
                        turn, notice = None, "agent_unavailable"
                        events = _events(stream_session, principal, payload, ask)
                    elif result is None:
                        raise RuntimeError("The answer ended without a result")
                saved = _saved(payload, ask, turn, stream_ids)
                with anyio.CancelScope(shield=True):
                    shown = await _save(stream_session, principal, ask, result, saved, notice)
                    await stream_session.commit()
            except _StreamRevoked:
                await events.aclose()
                if turn is not None:
                    await _discard_failed(stream_session, principal, turn.turn_id)
                yield _sse("error", AskStreamError())
                return
            except Exception:
                logger.exception("Answering a question failed")
                if turn is not None:
                    await _discard_failed(stream_session, principal, turn.turn_id)
                yield _sse("error", AskStreamError())
                return
            except (asyncio.CancelledError, GeneratorExit):
                # The client went away: the asker stopped the answer.
                if start is not None and result is None:
                    text = "".join(written)
                    if turn is not None:
                        stopped = turn.stopped(text)
                    else:
                        stopped = service.stopped(start, payload.question, text)
                    saved = _saved(payload, ask, turn, stream_ids)
                    await _save_stopped(stream_session, principal, ask, events, stopped, saved)
                raise
            # A withheld result contains the original question and fixed tool statuses.
            # Its content-free terminal event still requires a live credential and scope.
            if (
                shown.withheld
                and result.answer is None
                and not shown.sources
                and not shown.proposals
            ):
                turn = start = None
            if not await _stream_allowed(principal, ask, turn, start, shown.proposals):
                yield _sse("error", AskStreamError())
                return
            yield _sse("result", shown)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/workspaces/{workspace_id}/ask/availability", responses=errors.responses(403, 404))
async def get_ask_availability(
    workspace_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> AskAvailability:
    """Whether a question about this workspace can be answered in agent mode: what decides if
    a database offers to be asked. A browser session only (403 `auth.session_required`)."""
    await permissions.require_workspace_access(session, principal, workspace_id)
    enabled = (await instance_settings.get_settings(session)).ask_agent_mode
    return AskAvailability(
        agent=enabled and await agent.available(session, principal, workspace_id)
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
    pending = await proposals.pending_conversations(session, principal, [row.id for row in rows])
    return AskConversationPage(
        items=[
            AskConversationListItem(
                **AskConversationOut.model_validate(row, from_attributes=True).model_dump(),
                has_pending_proposal=row.id in pending,
            )
            for row in rows
        ],
        total=total,
    )


@router.get("/ask/verified-answer", dependencies=ONLY_READS)
async def get_ask_verified_answer(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AskVerifiedAnswer:
    """Whether the caller has an answer in this workspace with a source they can open now."""
    return AskVerifiedAnswer(
        found=await conversations.has_verified_answer(session, principal, workspace_id)
    )


async def _detail(
    session: AsyncSession, principal: Principal, conversation: AskConversation
) -> AskConversationDetail:
    turns = await conversations.turns_of(session, conversation)
    return AskConversationDetail(
        **AskConversationOut.model_validate(conversation, from_attributes=True).model_dump(),
        turns=await conversations.turns_out(
            session, principal, turns, conversation_title=conversation.title
        ),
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
    if (
        voted_down
        and turn.outcome == "answered"
        and not any(step["outcome"] == "proposed" for step in turn.steps)
    ):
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
            steps=turn.steps,
        )
    await session.flush()
    [shown] = await conversations.turns_out(
        session, principal, [turn], conversation_title=conversation.title
    )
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


@router.get("/workspaces/{workspace_id}/who-knows/me", responses=errors.responses(401, 403, 404))
async def get_who_knows_choice(
    workspace_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> WhoKnowsChoice:
    """What the caller chose about being suggested here; nobody else can read whether they left."""
    await permissions.require_workspace_access(session, principal, workspace_id)
    suggested, ask_about = await who.preference(session, workspace_id, principal.user_id)
    return WhoKnowsChoice(suggested=suggested, ask_about=ask_about)


@router.put(
    "/workspaces/{workspace_id}/who-knows/me", responses=errors.responses(401, 403, 404, 422)
)
async def update_who_knows_choice(
    workspace_id: uuid.UUID,
    payload: WhoKnowsChoice,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> WhoKnowsChoice:
    await permissions.require_workspace_access(session, principal, workspace_id)
    await who.set_preference(session, workspace_id, principal.user_id, **payload.model_dump())
    await session.commit()
    return payload


@router.post("/ask/intro")
async def claim_ask_intro(principal: SessionPrincipalDep, session: SessionDep) -> AskIntro:
    show_intro = await health.claim_intro(session, principal.user_id)
    await session.commit()
    return AskIntro(show_intro=show_intro)


# --- Proposals (agent mode) ---------------------------------------------------------


_proposal_out = proposals.out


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
    would read it than the preview showed, or it would stop being shared, as `params.reason`
    says, `readers` or `sharing`: `params.preview` is the new preview, confirm again),
    `ask.proposal_outdated` (what it was made from, its target or the page changed
    since: it can no longer be applied), `ask.proposal_failed` (`params.code` is the
    refusal of the write); 422 `ask.proposal_edit_invalid`, `ask.proposal_edit_refused`.
    """
    edits = payload.edits if payload is not None else None
    proposal = await proposals.apply(session, principal, conversation_id, proposal_id, edits)
    return _proposal_out(await proposals.view(session, principal, proposal))


@router.post(
    "/ask/conversations/{conversation_id}/proposals/{proposal_id}/undo",
    responses=errors.responses(403, 404, 409),
)
async def undo_ask_proposal(
    conversation_id: uuid.UUID,
    proposal_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> AskProposalOut:
    """Put back what an applied change of rows or a new view replaced (`can_undo`), as the
    asker may write now. 409 `ask.proposal_not_undoable`, or `ask.proposal_undo_refused`
    (`params.code`: a row changed since, for example): then nothing is written. A browser
    session only (403 `auth.session_required`)."""
    proposal = await proposals.undo(session, principal, conversation_id, proposal_id)
    return _proposal_out(await proposals.view(session, principal, proposal))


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
    `auth.session_required`). One whose inputs or target the asker no longer reads shows
    only its status (`restricted`), as when it is listed."""
    proposal = await proposals.discard(session, principal, conversation_id, proposal_id)
    return _proposal_out(await proposals.view(session, principal, proposal))


@router.post(
    "/ask/conversations/{conversation_id}/turns/{turn_id}/actions",
    responses=errors.responses(403, 404, 409, 422),
)
async def act_on_ask_answer(
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    payload: AskAnswerAction,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> AskProposalOut:
    """Save an answer as a page, create a task or add it as a fact: a proposal, confirmed
    with `/apply` like those of the assistant. It takes at least the highest level of what
    the answer was written from and never goes where more people would read it. A browser
    session only (403 `auth.session_required`).

    Refusals: 409 `ask.answer_unavailable` (not an answer, or one the asker no longer reads
    entirely), `ask.answer_provenance_unknown` (an answer saved before where its sources were
    read was kept with it, or a follow-up written from one), 422 `ask.action_invalid`
    (`params.field`), `ask.action_refused` (`params.code`: the target cannot be written, or
    would widen who read the sources when the answer was written).
    """
    return await proposals.from_answer(session, principal, conversation_id, turn_id, payload)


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


_STARTERS = {
    "en": (
        ("What changed", "What changed recently?"),
        ("What’s coming up", "What deadlines or milestones should I prepare for this week?"),  # noqa: RUF001
        ("Your activities", "What tasks are assigned to me, and what should I work on next?"),
    ),
    "it": (
        ("Cosa è cambiato", "Cosa è cambiato di recente?"),
        ("Cosa ti aspetta", "Per quali scadenze o traguardi dovrei prepararmi questa settimana?"),
        ("Le tue attività", "Quali attività mi sono state assegnate e da quale dovrei iniziare?"),
    ),
}


@router.get("/projects/{project_id}/ask/suggestions")
async def get_ask_suggestions(
    _: Annotated[ProjectAccess, Depends(require_project_role())],
    principal: PrincipalDep,
    session: SessionDep,
) -> AskSuggestions:
    """Generic starter questions to ask in the project."""
    user = await session.get_one(User, principal.user_id)
    starters = _STARTERS.get(user.language or "en", _STARTERS["en"])
    return AskSuggestions(
        items=[AskSuggestionOut(title=title, question=question) for title, question in starters]
    )
