"""A large import starts its rules a few items at a time.

Every imported file can start a summary, the extraction of facts and labels: the first import
of a folder would call the model thousands of times, spend the budget of the day
(``engine.DAILY_MODEL_CALLS``) and leave the rest without. While a connection brings in many
items (:func:`importing`), the rules that call the model get one job per item as usual, but
spread over the following days. Search and answers do not wait for them.

The jobs have their own keys: an item that changes later is news as always and runs at once,
and its spread job then finds that run done.
"""

import contextlib
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.automations.models import AutomationRule
from syna.automations.schemas import ITEM_ACTIONS, MODEL_ACTIONS

#: Items of one sync, after the first one, whose rules start at once.
AT_ONCE = 50
#: Items of an import each rule works on in a day.
ITEMS_PER_DAY = 100
SPACING = timedelta(days=1) / ITEMS_PER_DAY
#: A rule that rewrites a page once for many items does it at most this often meanwhile.
REFRESH_DELAY = timedelta(hours=1)


@dataclass
class Import:
    """The import going on: when the last job it queued for each rule is due."""

    last: dict[uuid.UUID, datetime] = field(default_factory=dict)


_importing: ContextVar[Import | None] = ContextVar("syna_large_import", default=None)


@contextlib.contextmanager
def importing(current: Import | None) -> Iterator[None]:
    """What is written meanwhile belongs to a large import (None: it does not)."""
    token = _importing.set(current)
    try:
        yield
    finally:
        _importing.reset(token)


def large_import() -> Import | None:
    return _importing.get()


def spreads(rule: AutomationRule) -> bool:
    return rule.action["type"] in MODEL_ACTIONS


async def enqueue(
    session: AsyncSession, rule: AutomationRule, item_id: uuid.UUID, current: Import
) -> None:
    """Have the rule work on an imported item when its turn comes."""
    # Here: the engine imports the actions, which import the connections.
    from syna.automations.engine import RUN_TASK

    now = datetime.now(UTC)
    prefix = f"automation:{rule.id}:later:"
    if rule.action["type"] not in ITEM_ACTIONS:
        due, key = now + REFRESH_DELAY, f"{prefix}refresh"
    else:
        last = current.last.get(rule.id) or await _last_due(session, RUN_TASK, prefix)
        due = max(now, last + SPACING) if last else now
        due = max(due, now + timedelta(seconds=rule.trigger.get("debounce_seconds") or 0))
        key = f"{prefix}{item_id}"
    queued = await jobs.enqueue(
        session,
        RUN_TASK,
        idempotency_key=key,
        delay=due - now,
        rule_id=rule.id,
        trigger="memory_item",
        item_id=item_id,
        # No revision: a rule edited in the meantime works on the items as it is then.
    )
    if queued is not None and rule.action["type"] in ITEM_ACTIONS:
        current.last[rule.id] = due


async def _last_due(session: AsyncSession, task: str, prefix: str) -> datetime | None:
    """When the last job an earlier import left waiting is due."""
    return await session.scalar(
        text(
            "SELECT max(scheduled_at) FROM procrastinate_jobs WHERE task_name = :task "
            "AND status = 'todo' AND starts_with(queueing_lock, :prefix)"
        ),
        {"task": task, "prefix": prefix},
    )
