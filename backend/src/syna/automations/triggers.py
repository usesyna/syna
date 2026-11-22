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

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, jobs, permissions
from syna.automations.defaults import ensure_defaults
from syna.automations.engine import RUN_TASK, deferred_key_prefix, definition_of, job_key
from syna.automations.models import AutomationDeferredItem, AutomationRule
from syna.automations.origin import imported_echo, written_by_rule
from syna.automations.schedule import next_run_at
from syna.automations.schemas import RuleMemoryTrigger, RulePageTrigger
from syna.memory.models import MemoryItem
from syna.memory.service import AUTOMATION_SOURCE_TYPE
from syna.messaging import mirror as conversations
from syna.pages.models import Page
from syna.workspaces.models import Project, Workspace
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
    project_id = await session.scalar(
        select(Page.project_id).where(Page.id == page_id, Page.audience_id.is_(None))
    )
    if project_id is None:
        return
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


async def on_row_update(session: AsyncSession, event: events.Event) -> None:
    if written_by_rule() or not event.workspace_id or not event.target_id:
        return
    values = event.payload["values"]
    rules = await _rules(session, event.workspace_id, "property_changed")
    for rule in rules:
        if rule.action.get("database_id") != str(event.payload["database_id"]):
            continue
        if (
            rule.trigger["property"] not in values
            or values[rule.trigger["property"]] != rule.trigger["to"]
        ):
            continue
        for row_id in event.payload.get("row_ids", [event.target_id]):
            if (
                event.action == "database_row.bulk_update"
                and rule.trigger["property"] not in event.payload["changed_properties"][str(row_id)]
            ):
                continue
            row_id = uuid.UUID(str(row_id))
            key = str(event.payload.get("version", event.occurred_at.timestamp()))
            await jobs.enqueue(
                session,
                RUN_TASK,
                idempotency_key=job_key(rule, "property_changed", page_id=row_id, key=key),
                rule_id=rule.id,
                trigger="property_changed",
                page_id=row_id,
                key=key,
            )


async def on_workspace_create(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is not None:
        await ensure_defaults(session, event.workspace_id, owner_id=event.actor_user_id)


events.subscribe(on_memory_event, actions=MEMORY_ACTIONS)
events.subscribe(on_page_event, actions=["page.change_content"])
events.subscribe(
    on_row_update,
    actions=["database_row.create", "database_row.update", "database_row.bulk_update"],
)
events.subscribe(on_workspace_create, actions=["workspace.create"])


# --- Schedule -------------------------------------------------------------------


async def enqueue_due(
    session: AsyncSession, now: datetime | None = None, *, workspace_id: uuid.UUID | None = None
) -> int:
    """Enqueue the scheduled rules that are due and move them to their next time."""
    now = now or datetime.now(UTC)
    stmt = select(AutomationRule).where(
        AutomationRule.enabled,
        AutomationRule.paused_at.is_(None),
        AutomationRule.next_run_at <= now,
        permissions.active_tenancy(AutomationRule.workspace_id, AutomationRule.project_id),
    )
    if workspace_id is not None:
        stmt = stmt.where(AutomationRule.workspace_id == workspace_id)
    due = list(
        await session.scalars(
            stmt.order_by(AutomationRule.next_run_at)
            .limit(SCHEDULE_BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    for rule in due:
        definition = definition_of(rule)
        if definition.trigger.type != "schedule":
            rule.next_run_at = None
            continue
        slot = rule.next_run_at.isoformat() if rule.next_run_at else now.isoformat()
        await jobs.enqueue(
            session,
            RUN_TASK,
            idempotency_key=job_key(rule, "schedule", key=slot),
            rule_id=rule.id,
            trigger="schedule",
            key=slot,
        )
        workspace = await session.get(Workspace, rule.workspace_id)
        assert workspace is not None
        rule.next_run_at = next_run_at(definition.trigger, get_settings(workspace).time_zone, now)
    await session.flush()
    return len(due)


async def _resume_schedule(session: AsyncSession, event: events.Event) -> None:
    workspace_id = event.workspace_id
    if workspace_id is None:
        return
    if event.action == "project.restore":
        project_ids = [event.target_id]
    else:
        project_ids = [
            None,
            *await session.scalars(
                select(Project.id).where(
                    Project.workspace_id == workspace_id, Project.trashed_at.is_(None)
                )
            ),
        ]
    for project_id in project_ids:
        await jobs.resume_deferred(session, RUN_TASK, deferred_key_prefix(workspace_id, project_id))
    pending = (
        select(AutomationDeferredItem.rule_id)
        .join(MemoryItem, AutomationDeferredItem.item_id == MemoryItem.id)
        .where(
            MemoryItem.workspace_id == workspace_id,
            derived.active_item(MemoryItem.id),
            permissions.active_project(MemoryItem.project_id),
        )
    )
    if event.action == "project.restore":
        deps = derived.item_inputs
        pending = pending.where(
            or_(
                MemoryItem.project_id == event.target_id,
                MemoryItem.id.in_(
                    select(deps.c.item_id).where(deps.c.project_id == event.target_id)
                ),
            )
        )
    for rule_id in await session.scalars(pending.distinct()):
        await jobs.enqueue(
            session,
            RUN_TASK,
            idempotency_key=f"automation:{rule_id}:restore",
            rule_id=rule_id,
            trigger="manual",
            key=str(uuid.uuid4()),
        )
    await enqueue_due(session, workspace_id=workspace_id)


events.subscribe(_resume_schedule, actions=("workspace.restore", "project.restore"))


async def ensure_missing_defaults(session: AsyncSession) -> int:
    """Default rules for workspaces created before automations existed."""
    has_defaults = exists().where(
        AutomationRule.workspace_id == Workspace.id, AutomationRule.default_key.is_not(None)
    )
    workspace_ids = list(
        await session.scalars(
            select(Workspace.id)
            .where(~has_defaults, Workspace.trashed_at.is_(None))
            .limit(DEFAULTS_BATCH)
        )
    )
    for workspace_id in workspace_ids:
        await ensure_defaults(session, workspace_id)
    return len(workspace_ids)
