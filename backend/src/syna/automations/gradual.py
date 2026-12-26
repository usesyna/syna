"""A large import starts no model call by itself: its items wait until someone asks.

Every imported file can start a summary, the extraction of facts and labels: the first import
of a folder would call the model thousands of times, on old things nobody asked about. While a
connection brings in many items (:func:`importing`), the item rules that call the model do not
run on them: each item is *held* for each rule (``AutomationHeldItem``). The rule says how many
wait, and who can change it has it work on them, or on the latest ones only, or lets them go.
Search and answers do not wait for anything.

What was asked is worked on by :func:`release`, an item a minute for each rule, and never with
the whole budget of the day: news come first. An item skipped because the budget was spent is
held too, so nothing is left undone without a word. An item that changes later is news as
always, and stops waiting once a rule has worked on it.
"""

import contextlib
import uuid
from collections.abc import Collection, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, permissions
from syna.automations.models import AutomationHeldItem, AutomationRule
from syna.automations.schemas import ITEM_ACTIONS, MODEL_ACTIONS
from syna.memory.models import MemoryItem
from syna.workspaces.models import Workspace

#: Items of one sync, after the first one, whose rules start at once.
AT_ONCE = 50
#: Model calls a day after which what was asked waits for the next one: the rest of the
#: budget (``engine.DAILY_MODEL_CALLS``) is for what is new.
ASKED_PER_DAY = 800
#: Rules looked at in one minute.
RULES_AT_ONCE = 200
#: A rule that rewrites a page once for many items does it at most this often meanwhile.
REFRESH_DELAY = timedelta(hours=1)
#: The ``key`` of a run someone asked for.
ASKED = "asked"


@dataclass(frozen=True)
class Import:
    """The large import going on."""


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


def holds(rule: AutomationRule) -> bool:
    """Whether the rule calls the model once for each item."""
    return rule.action["type"] in MODEL_ACTIONS and rule.action["type"] in ITEM_ACTIONS


async def refresh_later(session: AsyncSession, rule: AutomationRule, item_id: uuid.UUID) -> None:
    """Have a rule that rewrites a page do it once for the many items coming in."""
    # Here: the engine imports this module.
    from syna.automations.engine import RUN_TASK

    await jobs.enqueue(
        session,
        RUN_TASK,
        idempotency_key=f"automation:{rule.id}:later:refresh",
        delay=REFRESH_DELAY,
        rule_id=rule.id,
        trigger="memory_item",
        item_id=item_id,
        # No revision: a rule edited in the meantime runs as it is then.
    )


async def hold(
    session: AsyncSession, rule: AutomationRule, item_id: uuid.UUID, *, asked: bool = False
) -> None:
    """Have the item wait for the rule: for someone to ask, or for its turn when ``asked``."""
    held = insert(AutomationHeldItem).values(
        rule_id=rule.id, item_id=item_id, asked_at=func.now() if asked else None
    )
    await session.execute(held.on_conflict_do_nothing(index_elements=["rule_id", "item_id"]))


async def let_go(
    session: AsyncSession, item_id: uuid.UUID, rule_ids: Collection[uuid.UUID]
) -> None:
    """The rules work on the item now: it waits no more."""
    held = AutomationHeldItem
    if not rule_ids:
        return
    await session.execute(delete(held).where(held.item_id == item_id, held.rule_id.in_(rule_ids)))


async def waiting(
    session: AsyncSession, rule_ids: Collection[uuid.UUID], readable
) -> dict[uuid.UUID, tuple[int, int]]:
    """For each rule, the items that wait for someone and those asked for and not done yet,
    among the ``readable`` ones (a select of item ids)."""
    held = AutomationHeldItem
    asked = held.asked_at.is_not(None)
    rows = await session.execute(
        select(held.rule_id, func.count().filter(~asked), func.count().filter(asked))
        .where(held.rule_id.in_(rule_ids), held.item_id.in_(readable))
        .group_by(held.rule_id)
    )
    return {rule_id: (still, coming) for rule_id, still, coming in rows}


async def ask(session: AsyncSession, rule: AutomationRule, readable, latest: int | None) -> int:
    """Have the rule work on the ``latest`` waiting items (None: all; 0: none any more)."""
    held = AutomationHeldItem
    chosen = (
        select(held.id)
        .join(MemoryItem, MemoryItem.id == held.item_id)
        .where(held.rule_id == rule.id, held.item_id.in_(readable))
        .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id)
        .limit(latest)
    )
    mine = and_(held.rule_id == rule.id, held.item_id.in_(readable))
    await session.execute(update(held).where(mine, held.id.not_in(chosen)).values(asked_at=None))
    asked = await session.execute(
        update(held)
        .where(held.id.in_(chosen))
        .values(asked_at=func.coalesce(held.asked_at, func.now()))
    )
    return asked.rowcount


async def drop(session: AsyncSession, rule: AutomationRule, readable) -> int:
    """Leave the waiting items alone: the rule works on them only if they change."""
    held = AutomationHeldItem
    dropped = await session.execute(
        delete(held).where(held.rule_id == rule.id, held.item_id.in_(readable))
    )
    return dropped.rowcount


async def release(session: AsyncSession) -> int:
    """Start the next asked item of each rule, within the share of the budget of the day."""
    from syna.automations import actions, engine

    held = AutomationHeldItem
    rules = await session.scalars(
        select(AutomationRule)
        .where(
            AutomationRule.enabled,
            AutomationRule.paused_at.is_(None),
            permissions.active_tenancy(AutomationRule.workspace_id, AutomationRule.project_id),
            select(held.id)
            .where(held.rule_id == AutomationRule.id, held.asked_at.is_not(None))
            .exists(),
        )
        .order_by(func.random())
        .limit(RULES_AT_ONCE)
    )
    left: dict[uuid.UUID, int] = {}
    released = 0
    for rule in list(rules):
        if rule.workspace_id not in left:
            workspace = await session.get_one(Workspace, rule.workspace_id)
            ready = await engine.model_ready(session, workspace)
            used = await actions.model_calls_today(session, rule.workspace_id)
            left[rule.workspace_id] = ASKED_PER_DAY - used if ready else 0
        if left[rule.workspace_id] <= 0:
            continue
        found = (
            await session.execute(
                select(held.id, held.item_id)
                .join(MemoryItem, MemoryItem.id == held.item_id)
                .where(
                    held.rule_id == rule.id,
                    held.asked_at.is_not(None),
                    MemoryItem.trashed_at.is_(None),
                    or_(
                        MemoryItem.project_id.is_(None),
                        permissions.active_project(MemoryItem.project_id),
                    ),
                )
                .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id)
                .limit(1)
                .with_for_update(of=held, skip_locked=True)
            )
        ).one_or_none()
        if found is None:
            continue
        await session.execute(delete(held).where(held.id == found.id))
        await jobs.enqueue(
            session,
            engine.RUN_TASK,
            idempotency_key=engine.job_key(rule, "memory_item", item_id=found.item_id),
            rule_id=rule.id,
            trigger="memory_item",
            item_id=found.item_id,
            key=ASKED,
        )
        left[rule.workspace_id] -= 1
        released += 1
    return released
