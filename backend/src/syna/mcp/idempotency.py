"""Idempotency keys of the tools that create something.

An agent whose call timed out cannot tell whether the write happened, so it calls again.
With the same ``idempotency_key`` from the same token within :data:`WINDOW`, the second call
writes nothing and answers with the ids of the first result.

The key is claimed in the call's own transaction, before the tool runs: a second call with
the key waits on the unique constraint until the first one ends. When the first commits, the
second reads its result; when it is rolled back (a refusal, an error), its claim goes with
it and the second runs the tool. The result is recorded in the transaction of the write, so
a committed claim always carries one. Expired keys of a token are deleted as it claims one.
"""

import contextlib
import json
from collections.abc import Mapping
from datetime import timedelta
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints
from pydantic_core import to_json
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from syna.mcp.models import McpIdempotencyKey
from syna.mcp.tools import IDEMPOTENCY_KEY, TOOLS, Call, Outcome, ReplayIds, ToolError

WINDOW = timedelta(hours=24)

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


async def claim(call: Call, key: str) -> Outcome | None:
    """Claim ``key`` for the call: None when no call of the token used it within the window,
    the first result otherwise."""
    session, token_id = call.session, call.principal.token_id
    expired = (
        select(_KEYS.c.id)
        .where(_KEYS.c.token_id == token_id, _KEYS.c.created_at < func.now() - WINDOW)
        .with_for_update(skip_locked=True)
    )
    await session.execute(_KEYS.delete().where(_KEYS.c.id.in_(expired.scalar_subquery())))
    claimed = await session.scalar(
        insert(_KEYS)
        .values(token_id=token_id, key=key, tool=call.tool)
        .on_conflict_do_nothing(index_elements=[_KEYS.c.token_id, _KEYS.c.key])
        .returning(_KEYS.c.id)
    )
    if claimed is not None:
        return None
    first = (
        await session.execute(
            select(_KEYS.c.tool, _KEYS.c.result).where(
                _KEYS.c.token_id == token_id, _KEYS.c.key == key
            )
        )
    ).one_or_none()
    if first is None or first.result is None:
        raise ToolError(
            "server.busy",
            "Another call with this idempotency_key ran at the same time: make the call again.",
        )
    if first.tool != call.tool:
        raise ToolError(
            "request.invalid",
            f"This idempotency_key was already used with {first.tool}: give a new key to "
            "each write.",
        )
    return Outcome(
        {**first.result, "replayed": True},
        f"Nothing was written: an earlier {first.tool} call with this idempotency_key "
        f"already did it. Its ids: {json.dumps(first.result)}",
    )


async def record(call: Call, key: str, outcome: Outcome) -> None:
    """Keep the ids of ``outcome`` as the result of ``key``, in the transaction of the write.
    A token deleted meanwhile has nothing left to retry with: its key is not kept."""
    replay = TOOLS[call.tool].replay
    assert replay is not None
    result = _ids(replay, json.loads(to_json(outcome.data))) or {}
    stmt = insert(_KEYS).values(
        token_id=call.principal.token_id, key=key, tool=call.tool, result=result
    )
    with contextlib.suppress(IntegrityError):
        async with call.session.begin_nested():
            await call.session.execute(
                stmt.on_conflict_do_update(
                    index_elements=[_KEYS.c.token_id, _KEYS.c.key],
                    set_={"result": stmt.excluded.result},
                )
            )


def _ids(replay: ReplayIds | list[Any] | str, value: Any) -> Any:
    """The ids of ``value`` that ``replay`` names (``syna.mcp.tools.ReplayIds``), where it
    holds them and as it holds them: what they name is read again with the tools that read
    it. None when it holds none of them."""
    if isinstance(replay, str):
        return value if isinstance(value, str) and value else None
    if isinstance(replay, list):
        if not isinstance(value, list):
            return None
        return [kept for item in value if (kept := _ids(replay[0], item)) is not None] or None
    if not isinstance(value, dict):
        return None
    kept = {
        name: found
        for name, inner in replay.items()
        if (found := _ids(inner, value.get(name))) is not None
    }
    return kept or None
