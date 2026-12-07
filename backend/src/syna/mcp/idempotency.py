"""Idempotency keys of the tools that create something.

An agent whose call timed out cannot tell whether the write happened, so it calls again.
With the same ``idempotency_key`` from the same token within :data:`WINDOW`, the second call
writes nothing and answers with the ids of the first result.

The key is claimed in the call's own transaction, before the tool runs, with a lock on the
token and the key (an advisory lock): a second call with the key waits until the first one
ends. It then reads the result the first one kept, if it was kept within the window; a key
past it counts as never used, whether or not it was deleted yet. The result is kept in the
transaction of the write, so a first call rolled back (a refusal, an error) keeps none and
the second runs the tool. A tool that writes through a room (``syna.mcp.tools._room_write``)
keeps it in the room's transaction, which commits before the call ends. Expired keys are
deleted in the background, whatever the token does next (``syna.mcp.tasks``).

A replay shows ids only, and only while the caller still reads everything they name: with
the call's final check, every id of the result is read again with the caller's access as it
is then, and one that is no longer readable refuses the replay like a target that does not
exist.
"""

import contextlib
import json
import uuid
from collections import defaultdict
from collections.abc import Iterator, Mapping
from datetime import timedelta
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints
from pydantic_core import to_json
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.ask.provenance import SourceKind, readable_rows
from syna.comments import service as comments
from syna.errors import ApiError
from syna.mcp.models import McpIdempotencyKey
from syna.mcp.tools import IDEMPOTENCY_KEY, TOOLS, Call, Outcome, ReplayIds, ToolError
from syna.messaging import access as conversation_access
from syna.messaging.messages import VISIBLE_IN_HISTORY
from syna.messaging.models import Conversation, Message, ScheduledMessage

WINDOW = timedelta(hours=24)

# The kinds of ids a replay holds (``syna.mcp.tools.ReplayIds``): content rows, projects,
# workspaces and scheduled messages are read again with the caller's access. A thread root
# is read as a reply reaches it: a deleted one stays while replies hang from it. A part (a
# property, an option, a view, a block) is readable with what the result names it with.
PART = "part"
THREAD = "thread"
KINDS = frozenset(
    {
        *SourceKind,
        "project",
        "workspace",
        "scheduled_message",
        "comment",
        "comment_thread",
        THREAD,
        PART,
    }
)

_KEYS = McpIdempotencyKey.__table__


class _Key(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: Annotated[str, StringConstraints(min_length=1, max_length=255)] | None = None


def take_key(arguments: Mapping[str, Any] | None) -> tuple[str | None, dict[str, Any]]:
    """The key among ``arguments`` and the arguments without it. A key that is not valid
    raises the ``ValidationError`` of the argument."""
    rest = dict(arguments or {})
    given = {IDEMPOTENCY_KEY: rest.pop(IDEMPOTENCY_KEY)} if IDEMPOTENCY_KEY in rest else {}
    return _Key.model_validate(given).idempotency_key, rest


async def claim(call: Call) -> Outcome | None:
    """Claim the call's key: None when no call of the token used it within the window, the
    first result otherwise."""
    session, token_id, key = call.session, call.principal.token_id, call.idempotency_key
    lock = func.hashtextextended(f"mcp.idempotency:{token_id}:{key}", 0)
    await session.execute(select(func.pg_advisory_xact_lock(lock)))
    first = (
        await session.execute(
            select(_KEYS.c.tool, _KEYS.c.result).where(
                _KEYS.c.token_id == token_id,
                _KEYS.c.key == key,
                # When the lock is held, not when the call began: it may have waited long.
                _KEYS.c.created_at >= func.statement_timestamp() - WINDOW,
            )
        )
    ).one_or_none()
    if first is None:
        return None
    if first.tool != call.tool:
        raise ToolError(
            "request.invalid",
            f"This idempotency_key was already used with {first.tool}: give a new key to "
            "each write.",
        )
    replay = TOOLS[call.tool].replay
    assert replay is not None
    # What the tool names now, of a result kept under an earlier shape too: nothing unchecked.
    result = _ids(replay, first.result) or {}

    async def still_readable() -> None:
        if not await _readable(call, replay, result):
            target = TOOLS[call.tool].target
            raise ToolError(
                f"{target}.not_found", f"{target.replace('_', ' ').capitalize()} not found"
            )

    call.authorization.guard(still_readable)
    return Outcome(
        {**result, "replayed": True},
        f"Nothing was written: an earlier {first.tool} call with this idempotency_key "
        f"already did it. Its ids: {json.dumps(result)}",
    )


async def record(session: AsyncSession, call: Call, outcome: Outcome) -> None:
    """Keep the ids of ``outcome`` as the result of the call's key, in ``session``: the
    transaction of the write, the call's own or a room's. A token deleted meanwhile has
    nothing left to retry with: its key is not kept."""
    replay = TOOLS[call.tool].replay
    assert replay is not None
    result = _ids(replay, json.loads(to_json(outcome.data))) or {}
    stmt = insert(_KEYS).values(
        token_id=call.principal.token_id,
        key=call.idempotency_key,
        tool=call.tool,
        result=result,
        # When it is kept, not when the call began: the call may have waited long for the lock.
        created_at=func.statement_timestamp(),
    )
    # The key may still hold an expired result, deleted or not by then: this one replaces it.
    with contextlib.suppress(IntegrityError):
        async with session.begin_nested():
            await session.execute(
                stmt.on_conflict_do_update(
                    index_elements=[_KEYS.c.token_id, _KEYS.c.key],
                    set_={
                        "tool": stmt.excluded.tool,
                        "result": stmt.excluded.result,
                        "created_at": stmt.excluded.created_at,
                    },
                )
            )


async def prune(session: AsyncSession) -> int:
    """Delete the keys past the window, of every token; returns how many."""
    deleted = await session.execute(_KEYS.delete().where(_KEYS.c.created_at < func.now() - WINDOW))
    return deleted.rowcount


def _ids(replay: ReplayIds | list[Any] | str, value: Any) -> Any:
    """The ids of ``value`` that ``replay`` names (``syna.mcp.tools.ReplayIds``), where it
    holds them and as it holds them: what they name is read again with the tools that read
    it. None when it holds none of them."""
    if isinstance(replay, str):
        return value if isinstance(value, str) and value else None
    if isinstance(replay, list):
        # A dict keyed by the caller's names keeps its values only.
        items = list(value.values()) if isinstance(value, dict) else value
        if not isinstance(items, list):
            return None
        return [kept for item in items if (kept := _ids(replay[0], item)) is not None] or None
    if not isinstance(value, dict):
        return None
    kept = {
        name: found
        for name, inner in replay.items()
        if (found := _ids(inner, value.get(name))) is not None
    }
    return kept or None


def _named(replay: ReplayIds | list[Any] | str, value: Any) -> Iterator[tuple[str, Any]]:
    """Each id of a kept result with its kind."""
    if isinstance(replay, str):
        yield replay, value
    elif isinstance(replay, list):
        for item in value if isinstance(value, list) else ():
            yield from _named(replay[0], item)
    elif isinstance(value, dict):
        for name, inner in replay.items():
            if name in value:
                yield from _named(inner, value[name])


async def _readable(call: Call, replay: ReplayIds, result: Any) -> bool:
    """Whether the caller reads, now, everything ``result`` names."""
    wanted: defaultdict[str, set[uuid.UUID]] = defaultdict(set)
    for kind, value in _named(replay, result):
        if kind == PART:
            continue
        try:
            wanted[kind].add(uuid.UUID(value))
        except (TypeError, ValueError):
            return False
    for kind, ids in wanted.items():
        if await _readable_ids(call, kind, ids) != ids:
            return False
    return True


async def _readable_ids(call: Call, kind: str, ids: set[uuid.UUID]) -> set[uuid.UUID]:
    session, principal = call.session, call.principal
    if kind == "project":
        scope = permissions.access_scope(principal).subquery()
        found = select(scope.c.project_id).where(scope.c.project_id.in_(ids))
    elif kind == "workspace":
        scope = permissions.workspace_scope(principal, guests=True).subquery()
        found = select(scope.c.workspace_id).where(scope.c.workspace_id.in_(ids))
    elif kind == "scheduled_message":
        found = select(ScheduledMessage.id).where(
            ScheduledMessage.id.in_(ids), ScheduledMessage.author_id == principal.user_id
        )
    elif kind in {"comment", "comment_thread"}:
        for identity in ids:
            try:
                if kind == "comment":
                    await comments.get_comment(session, principal, identity)
                else:
                    await comments.get_thread(session, principal, identity)
            except ApiError as exc:
                if exc.status_code == 404:
                    return set()
                raise
        return ids
    elif kind == THREAD:
        found = (
            conversation_access.readable_conversations(principal)
            .join(Message, Message.conversation_id == Conversation.id)
            .with_only_columns(Message.id)
            .where(Message.id.in_(ids), VISIBLE_IN_HISTORY)
        )
    else:
        rows = await readable_rows(session, principal, {SourceKind(kind): ids}, in_trash=True)
        return {row.id for row in rows}
    return set(await session.scalars(found))
