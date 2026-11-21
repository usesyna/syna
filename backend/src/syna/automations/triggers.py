"""What starts a run: memory and page events, the schedule, new workspaces.

The subscribers run inside the transaction of the change (``syna.events``) and
only enqueue: a job per rule and target, delayed by the rule's debounce, with an
idempotency key so that a burst of events (an import, someone typing) becomes
one job. The run itself re-reads everything (``engine``).

Loops are cut twice. What a rule writes is emitted inside
``origin.rule_writes`` and ignored here; automation facts and summaries are
recognised by their event too. What reaches a subscriber later from another
process (a room storing a page after an automation's block was merged) is
caught by the run's key: a page run is keyed by what people wrote, without the
living blocks, so a change of a living block alone finds its run done.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs
from syna.automations.defaults import ensure_defaults
from syna.automations.engine import RUN_TASK, definition_of, job_key
from syna.automations.models import AutomationRule
from syna.automations.origin import imported_echo, written_by_rule
from syna.automations.schedule import matches_slot, next_run_at
from syna.automations.schemas import RuleMemoryTrigger, RulePageTrigger, RuleScheduleTrigger
from syna.memory.models import MemoryItem
from syna.memory.service import AUTOMATION_SOURCE_TYPE
from syna.messaging import mirror as conversations
from syna.pages.models import Page
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings

MEMORY_ACTIONS = ("memory_item.create", "memory_item.update")
SCHEDULE_BATCH = 200
DEFAULTS_BATCH = 50


async def _rules(
    session: AsyncSession, workspace_id: uuid.UUID, trigger: str
) -> list[AutomationRule]:
    return list(
        await session.scalars(
            select(AutomationRule).where(
                AutomationRule.workspace_id == workspace_id,
                AutomationRule.enabled,
                AutomationRule.paused_at.is_(None),
                AutomationRule.trigger["type"].astext == trigger,
            )
        )
    )


def _may_match(rule: AutomationRule, metadata: dict) -> bool:
    """The conditions that the event alone can decide; the run checks all of them."""
    conditions = definition_of(rule).conditions
    project_id = str(metadata.get("project_id"))
    if rule.project_id is not None and project_id != str(rule.project_id):
        return False
    if conditions.project_ids and project_id not in {str(p) for p in conditions.project_ids}:
        return False
    if conditions.kinds and metadata.get("kind") not in conditions.kinds:
        return False
    source_type = metadata.get("source_type")
    if conditions.source_types and source_type not in conditions.source_types:
        return False
    return source_type not in conditions.exclude_source_types


async def on_memory_event(session: AsyncSession, event: events.Event) -> None:
    if written_by_rule() or event.workspace_id is None or event.target_id is None:
        return
    # An answer of the assistant comes from the memory: it is not news for the rules.
    if conversations.writing_answers_alone():
        return
    metadata = event.metadata
    # Pages have their own trigger; automation facts and summaries are rules' own output.
    if metadata.get("kind") == "page":
        return
    if metadata.get("kind") == "fact" and metadata.get("source_type") == AUTOMATION_SOURCE_TYPE:
        return
    changed = set(metadata.get("changed") or ())
    if event.action == "memory_item.update" and changed and changed <= {"summary"}:
        return
    happened = "created" if event.action == "memory_item.create" else "updated"
    item_id = uuid.UUID(event.target_id)
    rules = await _rules(session, event.workspace_id, "memory_item")
    if not rules:
        return
    item = await session.get(MemoryItem, item_id)
    if item is not None and await imported_echo(session, item):
        return
    for rule in rules:
        trigger = RuleMemoryTrigger.model_validate(rule.trigger)
        if happened not in trigger.events or not _may_match(rule, metadata):
            continue
        await jobs.enqueue(
            session,
            RUN_TASK,
            idempotency_key=job_key(rule, "memory_item", item_id=item_id),
            delay=timedelta(seconds=trigger.debounce_seconds),
            rule_id=rule.id,
            trigger="memory_item",
            item_id=item_id,
        )


async def on_page_event(session: AsyncSession, event: events.Event) -> None:
    if written_by_rule() or event.workspace_id is None or event.target_id is None:
        return
    if not event.payload.get("text_changed", True):
        return
    rules = await _rules(session, event.workspace_id, "page")
    if not rules:
        return
    page_id = uuid.UUID(event.target_id)
    project_id = await session.scalar(select(Page.project_id).where(Page.id == page_id))
    for rule in rules:
        trigger = RulePageTrigger.model_validate(rule.trigger)
        if trigger.page_id is not None and trigger.page_id != page_id:
            continue
        if rule.project_id is not None and rule.project_id != project_id:
            continue
        await jobs.enqueue(
            session,
            RUN_TASK,
            idempotency_key=job_key(rule, "page", page_id=page_id),
            delay=timedelta(seconds=trigger.debounce_seconds),
            rule_id=rule.id,
            trigger="page",
            page_id=page_id,
        )


async def on_workspace_create(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is not None:
        await ensure_defaults(session, event.workspace_id, owner_id=event.actor_user_id)


async def on_workspace_settings_change(session: AsyncSession, event: events.Event) -> None:
    change = event.metadata.get("changes", {}).get("time_zone")
    if event.workspace_id is None or change is None:
        return
    rules = await session.scalars(
        select(AutomationRule)
        .where(
            AutomationRule.workspace_id == event.workspace_id,
            AutomationRule.enabled,
            AutomationRule.action["type"].astext == "living_block",
            AutomationRule.trigger["type"].astext == "schedule",
            AutomationRule.trigger["every"].astext.in_(("daily", "weekly")),
        )
        .order_by(AutomationRule.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    now = datetime.now(UTC)
    for rule in rules:
        trigger = RuleScheduleTrigger.model_validate(rule.trigger)
        rule.next_run_at = next_run_at(trigger, change["to"], now)


events.subscribe(on_memory_event, actions=MEMORY_ACTIONS)
events.subscribe(on_page_event, actions=["page.change_content"])
events.subscribe(on_workspace_create, actions=["workspace.create"])
events.subscribe(on_workspace_settings_change, actions=["workspace.change_settings"])


# --- Schedule -------------------------------------------------------------------


async def enqueue_due(session: AsyncSession, now: datetime | None = None) -> int:
    """Enqueue the scheduled rules that are due and move them to their next time."""
    now = now or datetime.now(UTC)
    due = list(
        await session.scalars(
            select(AutomationRule)
            .where(
                AutomationRule.enabled,
                AutomationRule.paused_at.is_(None),
                AutomationRule.next_run_at <= now,
            )
            .order_by(AutomationRule.next_run_at)
            .limit(SCHEDULE_BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    for rule in due:
        definition = definition_of(rule)
        trigger = definition.trigger
        if trigger.type != "schedule":
            rule.next_run_at = None
            continue
        assert rule.next_run_at is not None
        workspace = await session.get(Workspace, rule.workspace_id)
        assert workspace is not None
        time_zone = get_settings(workspace).time_zone
        scheduled_at = rule.next_run_at
        after = now
        if definition.action.type == "living_block":
            if trigger.every == "interval":
                # Keep the phase of the current interval even when the tick is late.
                interval = next_run_at(trigger, time_zone, scheduled_at) - scheduled_at
                after = now - (now - scheduled_at) % interval
            elif not matches_slot(trigger, time_zone, scheduled_at):
                scheduled_at = next_run_at(trigger, time_zone, scheduled_at)
                if scheduled_at > now:
                    rule.next_run_at = scheduled_at
                    continue
        rule.next_run_at = next_run_at(trigger, time_zone, after)
        slot = scheduled_at.isoformat()
        await jobs.enqueue(
            session,
            RUN_TASK,
            idempotency_key=job_key(rule, "schedule", key=slot),
            rule_id=rule.id,
            trigger="schedule",
            key=slot,
        )
    await session.flush()
    return len(due)


async def ensure_missing_defaults(session: AsyncSession) -> int:
    """Default rules for workspaces created before automations existed."""
    has_defaults = exists().where(
        AutomationRule.workspace_id == Workspace.id, AutomationRule.default_key.is_not(None)
    )
    workspace_ids = list(
        await session.scalars(select(Workspace.id).where(~has_defaults).limit(DEFAULTS_BATCH))
    )
    for workspace_id in workspace_ids:
        await ensure_defaults(session, workspace_id)
    return len(workspace_ids)
