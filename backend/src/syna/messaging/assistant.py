"""The built-in assistant in conversations: ``@Syna`` answers in the thread, with sources.

Syna is an identity of every workspace, not a bot anyone manages. A person
mentions it with the reference ``[[syna]]`` (a mention node of the composer,
never matched in plain text) in a channel, a thread or a direct conversation,
from a browser session (``access.may_wake_assistant``). Mentions written by
bots, integrations or the assistant itself are ignored, so nothing loops, and
so are those posted with an access token: the assistant would otherwise answer
with the access of the token's person, beyond the token's restrictions.

What happens
------------
In the transaction of the message, a request is recorded and a job enqueued,
within :data:`PER_CONVERSATION` requests per conversation and
:data:`PER_PERSON` per person in :data:`WINDOW_SECONDS` (beyond that the
person alone receives ``assistant.limited`` (ephemeral) ``{"conversation_id",
"message_id", "retry_after"}``). The job:

1. publishes ``assistant.answering`` ``{"conversation_id", "message_id",
   "thread_root_id"}`` to the readers of the conversation;
2. takes the question: the text with the mention removed and people named;
3. computes the principal of **every person who can read the conversation
   now** (``access.readers``, built on ``permissions.readers_of``) and calls the
   responder registered with :func:`register_responder` with all of them, and
   the audience of a private conversation, so the answer uses only memory every
   one of them can access;
4. posts the answer as a reply in the thread of the question, written by the
   assistant (``author_kind`` ``assistant``, no author). Sources are memory
   citations ``[[memory:<id>]]``: the inline markers ``[n]`` of the text and a
   list at the end. They carry ids only, and every reader resolves them with
   their own access (``GET /messages/{id}/references``): someone who joins
   later and cannot read a source sees a restricted placeholder;
5. publishes ``assistant.answered`` ``{"conversation_id", "message_id",
   "reply_id", "outcome"}``.

``outcome`` is ``answered``, ``sources_only``, ``not_covered``, ``no_model``,
``provider_error``, ``over_budget`` (the workspace's assistant already answered
``syna.limits.ASSISTANT_ANSWERS_PER_DAY`` questions today, UTC),
``no_responder``, ``empty`` (nothing was asked) or ``above_ceiling`` (the
conversation's level is above the workspace's external processing ceiling:
nothing is retrieved and no provider is called); every one but ``answered``
gets a fixed plain-language reply, which clients may translate by ``outcome``.

The question carries the level of the conversation (:func:`question_rank`): it
is embedded and sent to a model only within the ceiling, and the answer takes
that level.

The responder
-------------
``async (session, principals, question, *, workspace_id, audience_id, level_rank)
-> result`` (``level_rank`` is the level of the question), where ``result``
has ``outcome`` (``answered``, ``not_covered``, ``sources_only``,
``no_model``, ``provider_error``), ``text`` and ``sources``: numbered
entries with ``number``, ``item_id`` (a memory item), ``title``, ``kind`` and
``excerpt`` (attributes or keys), and optionally
``level_rank``, the highest level of what the answer was written from. Only
``number`` and ``item_id`` of the sources are used: titles and excerpts are
never copied into the message. The engine that answers questions registers its
``answer_shared`` (``syna.ask.mentions``).

Only the question is passed. Answering with the context of the thread would
need the responder to accept the recent messages (author kind and text, the
text of bots and integrations marked as untrusted) as a ``history`` argument.

Limits
------
The answer is computed from what all its readers could access when it was
written, and checked again for the readers of the moment right before it is
posted. Every item it was written from is recorded: a reader who cannot read
all of them now (a reader who joined later, a source raised or trashed) gets
it withheld (``syna.messaging.messages.withheld``). Answers are never mirrored
into the memory (``syna.messaging.mirror``).
"""

import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, limits, permissions, realtime
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.db import SessionLocal
from syna.messaging import messages
from syna.messaging.access import people, readers_now, to_readers
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import AuthorKind, Conversation, Message
from syna.messaging.references import (
    invited_names,
    mentioned_users,
    parse_mentions,
    with_names,
)
from syna.permissions import Principal
from syna.ratelimit import RateLimiter
from syna.workspaces import people as known_people
from syna.workspaces.models import Project, Workspace
from syna.workspaces.settings import get_settings

logger = logging.getLogger("syna.messaging.assistant")

ANSWER_TASK = "messaging.answer_mention"
PER_CONVERSATION = 10
PER_PERSON = 5
WINDOW_SECONDS = 600
# A request still open after this long is closed by the sweeper.
STALE_AFTER = timedelta(minutes=15)

conversation_limiter = RateLimiter(limit=PER_CONVERSATION, window=WINDOW_SECONDS)
person_limiter = RateLimiter(limit=PER_PERSON, window=WINDOW_SECONDS)

# (session, principals, question, *, workspace_id, audience_id, level_rank) -> result
Responder = Callable[..., Awaitable[Any]]

_responder: Responder | None = None

REPLIES = {
    "not_covered": (
        "I could not find anything about this in what everyone in this conversation can "
        "access, so I would rather not guess."
    ),
    "sources_only": "I could not write an answer, but these sources look relevant:",
    "no_model": (
        "I cannot answer yet: no language model is set up for this workspace. An admin can "
        "add one in the workspace settings, under Models."
    ),
    "provider_error": (
        "I could not reach the language model just now. Please ask again in a moment."
    ),
    "over_budget": (
        "I have answered as many questions as this workspace allows for today. Please ask "
        "again tomorrow."
    ),
    "no_responder": "Answers are not available on this server yet.",
    "empty": "What would you like to know? Mention me together with your question.",
    "above_ceiling": (
        "I cannot answer in this conversation: its confidentiality level is above what this "
        "workspace allows to be sent to a language model."
    ),
    "sources_changed": (
        "I cannot answer in this conversation: who reads it, or what they can access, "
        "changed while I was answering. Please ask again."
    ),
}

_REFERENCE = re.compile(r"\[\[[^\]\n]*\]\]")
_MARKER = re.compile(r"\[(\d{1,3})\]")


def register_responder(responder: Responder | None) -> Responder | None:
    """Set the function that answers questions (None removes it); returns the previous one."""
    global _responder
    previous, _responder = _responder, responder
    return previous


# --- Asking -----------------------------------------------------------------


def asks_assistant(message: Message) -> bool:
    """A person mentioned the assistant: a real mention node, never text that looks like one."""
    return message.author_kind is AuthorKind.PERSON and any(
        mention.get("type") == "syna" for mention in message.mentions
    )


async def _on_message(session: AsyncSession, event: events.Event) -> None:
    if not event.payload.get("wakes_assistant"):
        # Posted with an access token, by a bot, a webhook, a rule or the conversation.
        return
    message = await session.get(Message, uuid.UUID(str(event.target_id)))
    if message is None or not asks_assistant(message) or message.author_id is None:
        return
    conversation = await session.get_one(Conversation, message.conversation_id)
    wait = person_limiter.hit(str(message.author_id)) or conversation_limiter.hit(
        str(conversation.id)
    )
    if wait is not None:
        await realtime.publish_ephemeral(
            session,
            "assistant.limited",
            {
                "conversation_id": str(conversation.id),
                "message_id": str(message.id),
                "retry_after": wait,
            },
            to_readers(conversation, [message.author_id]),
        )
        return
    request = AssistantRequest(
        conversation_id=conversation.id,
        message_id=message.id,
        user_id=message.author_id,
        thread_root_id=message.thread_root_id or message.id,
        status="pending",
    )
    session.add(request)
    await session.flush()
    await jobs.enqueue(
        session, ANSWER_TASK, idempotency_key=f"assistant:{request.id}", request_id=request.id
    )


events.subscribe(_on_message, actions=("message.create",))


# --- Answering --------------------------------------------------------------


async def question_rank(session: AsyncSession, conversation: Conversation) -> int | None:
    """The level of what is said in a conversation: a channel's own; for a direct one, the
    level its memory mirror gets (the default level of the workspace's default project)."""
    if conversation.level_rank is not None:
        return conversation.level_rank
    return await session.scalar(
        select(Project.default_level_rank).where(
            Project.workspace_id == conversation.workspace_id, Project.is_default
        )
    )


async def _above_ceiling(session: AsyncSession, conversation: Conversation) -> bool:
    workspace = await session.get_one(Workspace, conversation.workspace_id)
    ceiling = get_settings(workspace).external_processing_max_rank
    if ceiling is None:
        return False
    rank = await question_rank(session, conversation)
    return rank is None or rank > ceiling


async def reader_principals(session: AsyncSession, conversation: Conversation) -> list[Principal]:
    """Every person who can read the conversation at this moment, as principals: what all of
    them read is what may be said there (``search.retrieve_shared`` and
    ``search.readable_now_shared``, for an answer of the assistant and for what a rule posts).
    """
    reader_ids = await readers_now(session, conversation)
    return [await principal_of_user(session, user_id) for user_id in sorted(reader_ids)]


async def _question(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    reader_ids: set[uuid.UUID],
    body: str,
    mentions: list[dict[str, Any]],
) -> str:
    """The text of the question: the mention removed, and named the people whom everybody who
    will read the answer may know of."""
    people = mentioned_users(parse_mentions(body))
    names = dict(
        (await session.execute(select(User.id, User.name).where(User.id.in_(people)))).all()
    )
    for user_id in list(names):
        if await known_people.who_know(session, workspace_id, user_id, reader_ids) != reader_ids:
            del names[user_id]
    text = with_names(body.replace("[[syna]]", " "), names | invited_names(mentions))
    return " ".join(text.split())


def _field(source: Any, name: str) -> Any:
    return source.get(name) if isinstance(source, Mapping) else getattr(source, name, None)


def _citations(sources: Sequence[Any]) -> dict[int, uuid.UUID]:
    cited: dict[int, uuid.UUID] = {}
    for position, source in enumerate(sources or (), start=1):
        try:
            item_id = uuid.UUID(str(_field(source, "item_id")))
        except ValueError:
            continue
        number = _field(source, "number")
        cited[int(number) if isinstance(number, int) else position] = item_id
    return cited


def compose(outcome: str, text: str = "", sources: Sequence[Any] = ()) -> str:
    """The reply: memory citations by id only, never a title or an excerpt."""
    cited = _citations(sources)
    listing = "\n".join(f"{number}. [[memory:{item_id}]]" for number, item_id in cited.items())
    if outcome == "answered" and text.strip():
        # References the model wrote are not trusted: only the citations below are kept.
        answer = _REFERENCE.sub("", text).strip()
        answer = _MARKER.sub(
            lambda m: (
                f"[[memory:{cited[int(m.group(1))]}]]" if int(m.group(1)) in cited else m.group(0)
            ),
            answer,
        )
        return f"{answer}\n\nSources:\n{listing}" if listing else answer
    if outcome == "sources_only" and listing:
        return f"{REPLIES['sources_only']}\n\n{listing}"
    return REPLIES.get(outcome, REPLIES["provider_error"])


# Outcomes after which the model may have been called: they count against the daily budget.
_SPENT = ("answered", "not_covered", "sources_only", "no_model", "provider_error")


async def over_budget(
    session: AsyncSession, request_id: uuid.UUID, workspace_id: uuid.UUID
) -> bool:
    """Whether the workspace's assistant already took its questions for today (UTC)."""
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    taken = await session.scalar(
        select(func.count())
        .select_from(AssistantRequest)
        .join(Conversation, Conversation.id == AssistantRequest.conversation_id)
        .where(
            Conversation.workspace_id == workspace_id,
            AssistantRequest.id != request_id,
            AssistantRequest.created_at >= today,
            (AssistantRequest.status == "answering") | AssistantRequest.outcome.in_(_SPENT),
        )
    )
    return (taken or 0) >= limits.ASSISTANT_ANSWERS_PER_DAY


async def _ask(
    session: AsyncSession,
    principals: list[Principal],
    question: str,
    conversation: Conversation,
    request_id: uuid.UUID,
) -> tuple[str, str, int | None, list[uuid.UUID]]:
    """``(outcome, reply, level of what the answer was written from, every item it was
    written from)`` from the responder."""
    if not question:
        return "empty", REPLIES["empty"], None, []
    if _responder is None:
        return "no_responder", REPLIES["no_responder"], None, []
    if await _above_ceiling(session, conversation):
        # Before any retrieval: not even the question may reach a provider.
        return "above_ceiling", REPLIES["above_ceiling"], None, []
    if await over_budget(session, request_id, conversation.workspace_id):
        return "over_budget", REPLIES["over_budget"], None, []
    try:
        result = await _responder(
            session,
            principals,
            question,
            workspace_id=conversation.workspace_id,
            audience_id=conversation.limited_to,
            level_rank=await question_rank(session, conversation),
        )
        outcome = str(_field(result, "outcome"))
        if outcome not in ("answered", "not_covered", "sources_only", "no_model"):
            outcome = "provider_error"
        level_rank = _field(result, "level_rank")
        sources = _field(result, "sources") or ()
        inputs = _field(result, "item_ids")
        if inputs is None:
            inputs = _citations(sources).values()
        return (
            outcome,
            compose(outcome, _field(result, "text") or "", sources),
            level_rank if isinstance(level_rank, int) and outcome == "answered" else None,
            list(dict.fromkeys(uuid.UUID(str(item)) for item in inputs))
            if outcome == "answered"
            else [],
        )
    except Exception:
        logger.exception("The assistant could not answer a question")
        await session.rollback()
        return "provider_error", REPLIES["provider_error"], None, []


async def _start(request_id: uuid.UUID) -> bool:
    """Mark the request as being answered and tell the readers."""
    async with SessionLocal() as session:
        request = await session.scalar(
            select(AssistantRequest)
            .where(AssistantRequest.id == request_id, AssistantRequest.status == "pending")
            .with_for_update(skip_locked=True)
        )
        if request is None:
            return False
        conversation = await session.get_one(Conversation, request.conversation_id)
        request.status = "answering"
        await session.flush()
        await realtime.publish(
            session,
            "assistant.answering",
            {
                "conversation_id": conversation.id,
                "message_id": request.message_id,
                "thread_root_id": request.thread_root_id,
            },
            people(conversation),
        )
        await session.commit()
    return True


async def _finish(
    session: AsyncSession,
    request: AssistantRequest,
    conversation: Conversation,
    outcome: str | None,
    reply: Message | None,
) -> None:
    request.status = "done"
    request.outcome = outcome
    request.reply_id = reply.id if reply is not None else None
    request.finished_at = datetime.now(UTC)
    await session.flush()
    await realtime.publish(
        session,
        "assistant.answered",
        {
            "conversation_id": conversation.id,
            "message_id": request.message_id,
            "reply_id": request.reply_id,
            "outcome": outcome,
        },
        people(conversation),
    )


async def answer(request_id: uuid.UUID) -> None:
    # Keep trash ordered with the claim, provider call and reply across their commits.
    async with SessionLocal() as tenancy:
        place = (
            await tenancy.execute(
                select(Conversation.workspace_id, Conversation.project_id)
                .join(AssistantRequest, AssistantRequest.conversation_id == Conversation.id)
                .where(AssistantRequest.id == request_id)
            )
        ).one_or_none()
        if place is not None and await permissions.lock_active_tenancy(tenancy, *place):
            await _answer_active(request_id)


async def _answer_active(request_id: uuid.UUID) -> None:
    """Answer a request once. Safe to run twice: only a pending request is answered."""
    if not await _start(request_id):
        return
    async with SessionLocal() as session:
        request = await session.get_one(AssistantRequest, request_id)
        conversation = await session.get_one(Conversation, request.conversation_id)
        message = await session.get(Message, request.message_id)
        if message is None or message.deleted_at is not None or conversation.archived_at:
            # Nothing left to answer, or nowhere to answer it.
            await _finish(session, request, conversation, None, None)
            await session.commit()
            return
        conversation_id, thread_root_id = conversation.id, request.thread_root_id
        principals = await reader_principals(session, conversation)
        reader_ids = {principal.user_id for principal in principals}
        question = await _question(
            session, conversation.workspace_id, reader_ids, message.body, message.mentions
        )
        outcome, body, answer_rank, item_ids = await _ask(
            session, principals, question, conversation, request_id
        )
        # What the responder wrote (the usage ledger) is kept; its locks are released.
        await session.commit()
        conversation = await session.get_one(Conversation, conversation_id)
        if outcome == "answered":
            from syna.memory.models import MemoryItem
            from syna.workspaces.models import Project

            projects = select(MemoryItem.project_id).where(MemoryItem.id.in_(item_ids))
            await session.execute(
                select(Project.id)
                .where(Project.id.in_(projects))
                .order_by(Project.id)
                .with_for_update(read=True)
            )
            await session.execute(
                select(MemoryItem.id)
                .where(MemoryItem.id.in_(item_ids))
                .order_by(MemoryItem.id)
                .with_for_update(read=True)
            )
        # Right before posting, under a lock that adding a member waits for: the readers
        # of now must all read every item the answer was written from. The message comes
        # after the conversation (``messages.share_conversation``).
        await session.refresh(conversation, with_for_update=True)
        if outcome == "answered":
            await session.refresh(message, with_for_update=True)
        reader_ids = await readers_now(session, conversation)
        if outcome == "answered" and (
            message.deleted_at is not None
            or not set(item_ids)
            <= await messages.readable_by_everyone(session, conversation, item_ids, reader_ids)
        ):
            outcome, body, answer_rank, item_ids = (
                "sources_changed",
                REPLIES["sources_changed"],
                None,
                [],
            )
        request = await session.get_one(AssistantRequest, request_id)
        request.item_ids = item_ids
        request.reader_ids = sorted(reader_ids)
        request.project_id = conversation.project_id
        # The highest level of what the answer was written from.
        request.level_rank = conversation.level_rank
        if answer_rank is not None and conversation.level_rank is not None:
            request.level_rank = max(conversation.level_rank, answer_rank)
        request.is_private = conversation.is_private
        reply = await messages.create_message(
            session,
            conversation,
            None,
            body=body,
            thread_root_id=thread_root_id,
            author_kind=AuthorKind.ASSISTANT,
            readers=reader_ids,
        )
        if outcome == "answered":
            from syna.pages import dependencies

            await dependencies.record(
                session, conversation.workspace_id, "message", reply.id, [message.id, *item_ids]
            )
        await _finish(session, request, conversation, outcome, reply)
        await session.commit()


@jobs.task(ANSWER_TASK, retries=0)
async def answer_mention(*, request_id: str) -> None:
    await answer(uuid.UUID(request_id))


def _active_conversations():
    return select(Conversation.id).where(
        permissions.active_tenancy(Conversation.workspace_id, Conversation.project_id)
    )


async def _resume_requests(session: AsyncSession, event: events.Event) -> None:
    conversations = _active_conversations().where(Conversation.workspace_id == event.workspace_id)
    if event.action == "project.restore":
        conversations = conversations.where(Conversation.project_id == event.target_id)
    waiting = select(AssistantRequest.id).where(
        AssistantRequest.conversation_id.in_(conversations), AssistantRequest.status == "pending"
    )
    for request_id in await session.scalars(waiting):
        await jobs.enqueue(
            session, ANSWER_TASK, idempotency_key=f"assistant:{request_id}", request_id=request_id
        )


events.subscribe(_resume_requests, actions=("workspace.restore", "project.restore"))


@jobs.sweeper("messaging.sweep_assistant_requests", cron="* * * * *")
async def sweep_assistant_requests(session: AsyncSession) -> int:
    """Enqueue again the questions still waiting; close those stuck while being answered."""
    stale = func.now() - STALE_AFTER
    await session.execute(
        update(AssistantRequest)
        .where(
            AssistantRequest.status == "answering",
            AssistantRequest.created_at < stale,
            AssistantRequest.conversation_id.in_(_active_conversations()),
        )
        .values(status="done", outcome="provider_error", finished_at=func.now())
    )
    waiting = list(
        await session.scalars(
            select(AssistantRequest.id).where(
                AssistantRequest.status == "pending",
                AssistantRequest.created_at < func.now() - timedelta(minutes=1),
                AssistantRequest.conversation_id.in_(_active_conversations()),
            )
        )
    )
    for request_id in waiting:
        await jobs.enqueue(
            session, ANSWER_TASK, idempotency_key=f"assistant:{request_id}", request_id=request_id
        )
    return len(waiting)
