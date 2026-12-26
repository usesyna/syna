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

import base64
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, jobs, permissions
from syna.automations import gradual
from syna.automations.actions import precondition
from syna.automations.defaults import ensure_defaults
from syna.automations.engine import (
    RUN_TASK,
    deferred_key_prefix,
    definition_of,
    enqueue_run,
    matches,
)
from syna.automations.models import AutomationDeferredItem, AutomationRule
from syna.automations.origin import imported_echo, row_actor, row_chain, written_by_rule
from syna.automations.schedule import next_run_at
from syna.automations.schemas import PAGE_ACTIONS, RuleMemoryTrigger, RulePageTrigger
from syna.databases.properties import is_empty
from syna.memory.models import MemoryItem
from syna.memory.service import AUTOMATION_SOURCE_TYPE
from syna.messaging import mirror as conversations
from syna.pages.models import Page
from syna.workspaces.models import Project, Workspace
from syna.workspaces.settings import get_settings

MEMORY_ACTIONS = ("memory_item.create", "memory_item.update")
SCHEDULE_BATCH = 200
DEFAULTS_BATCH = 50
DATE_INTERVAL = timedelta(minutes=15)
REPLAY_IMPORT_TASK = "automations.replay_imported_row"


async def _rules(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *trigger_types: str,
    database_id: str | None = None,
) -> list[AutomationRule]:
    query = select(AutomationRule).where(
        AutomationRule.workspace_id == workspace_id,
        AutomationRule.enabled,
        AutomationRule.paused_at.is_(None),
        AutomationRule.trigger["type"].astext.in_(trigger_types),
    )
    if database_id is not None:
        query = query.where(AutomationRule.action["database_id"].astext == database_id)
    return list(await session.scalars(query))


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
    # An answer of the assistant, which comes from the memory, and the history brought in from
    # Slack are not news for the rules.
    if conversations.writing_no_news():
        return
    metadata = event.metadata
    # Pages have their own trigger; automation facts and summaries are rules' own output.
    if metadata.get("kind") == "page":
        return
    if metadata.get("kind") == "fact" and metadata.get("source_type") == AUTOMATION_SOURCE_TYPE:
        return
    if metadata.get("incomplete"):
        return  # Its scanned pages are being read: one run, on the whole text.
    changed = set(metadata.get("changed") or ())
    if event.action == "memory_item.update" and changed and changed <= {"summary"}:
        return
    happened = "created" if event.action == "memory_item.create" else "updated"
    item_id = uuid.UUID(event.target_id)
    large_import = gradual.large_import()
    # A scheduled rule finds the items by itself: those of a large import wait for it too, and
    # one that changes later does not.
    rules = await _rules(session, event.workspace_id, "memory_item", "schedule")
    if not rules:
        return
    item = await session.get(MemoryItem, item_id)
    if item is not None and await imported_echo(session, item):
        return
    if large_import is None:
        await gradual.let_go(
            session, item_id, [rule.id for rule in rules if rule.trigger["type"] == "schedule"]
        )
    for rule in rules:
        scheduled = rule.trigger["type"] == "schedule"
        if scheduled and large_import is None:
            continue
        trigger = None if scheduled else RuleMemoryTrigger.model_validate(rule.trigger)
        if trigger is not None and happened not in trigger.events:
            continue
        if not _may_match(rule, metadata):
            continue
        if large_import is not None and gradual.holds(rule):
            definition = definition_of(rule)
            if (
                item is not None
                and matches(rule, definition.conditions, item)
                and precondition(definition, item) is None
            ):
                await gradual.hold(session, rule, item_id)
            continue
        if trigger is None:
            continue
        if rule.action["type"] in PAGE_ACTIONS:
            # One run for all the items that come in: started only by one the rule is for.
            if item is None or not matches(rule, definition_of(rule).conditions, item):
                continue
            if large_import is not None:
                await gradual.refresh_later(session, rule, item_id)
                continue
        await enqueue_run(
            session,
            rule,
            "memory_item",
            delay=timedelta(seconds=trigger.debounce_seconds),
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
        await enqueue_run(
            session,
            rule,
            "page",
            delay=timedelta(seconds=trigger.debounce_seconds),
            page_id=page_id,
        )


def row_rule_signature(rule: AutomationRule) -> str:
    definition = [rule.trigger, rule.action, rule.conditions, str(rule.owner_id)]
    return hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()[:16]


def date_schedule():
    from syna.automations.schemas import RuleScheduleTrigger

    return RuleScheduleTrigger(
        every="interval", interval_minutes=int(DATE_INTERVAL.total_seconds() // 60)
    )


async def on_row_update(session: AsyncSession, event: events.Event) -> None:
    chain = row_chain.get()
    if (written_by_rule() and not chain) or not event.workspace_id or not event.target_id:
        return
    payload = event.payload
    database_id = str(payload["database_id"])
    created = event.action == "database_row.create"
    clicked = event.action == "database_row.click_button"
    types = (
        ("button_clicked",)
        if clicked
        else (("row_created", "property_changed") if created else ("property_changed",))
    )
    actor = row_actor.get() if chain else event.actor_user_id
    replay = []
    for rule in await _rules(session, event.workspace_id, *types, database_id=database_id):
        kind = rule.trigger["type"]
        if rule.id in chain:
            continue
        modern = rule.action.get("operation") == "steps"
        if not modern and chain:
            continue
        trigger = definition_of(rule).trigger
        if clicked and trigger.property != payload["property"]:
            continue
        if created and modern and kind == "property_changed":
            continue
        for row_id in payload.get("row_ids", [event.target_id]):
            row_id = str(row_id)
            if kind == "property_changed":
                after = payload.get("next_values", {}).get(row_id, payload.get("values", {}))
                if "title" in payload:
                    after = after | {"title": payload["title"]}
                before = payload.get("previous_values", {}).get(row_id, payload.get("before", {}))
                prop = trigger.property
                if prop not in after:
                    continue
                if trigger.match_empty_to:
                    if not is_empty(after[prop]):
                        continue
                elif trigger.to is not None and after[prop] != trigger.to:
                    continue
                if trigger.match_empty_from:
                    if not is_empty(before.get(prop)):
                        continue
                elif trigger.from_value is not None and before.get(prop) != trigger.from_value:
                    continue
            row_uuid = uuid.UUID(row_id)
            version = str(payload.get("version", event.occurred_at.timestamp()))
            key = (
                "~".join(
                    (
                        version,
                        row_rule_signature(rule),
                        base64.urlsafe_b64encode(
                            (actor or uuid.UUID(int=0)).bytes
                            + b"".join(entry.bytes for entry in chain)
                        ).decode(),
                    )
                )
                if modern
                else version
            )
            if created and payload.get("defer_mirror"):
                replay.append((rule.id, rule.definition_revision, kind, key))
            else:
                await enqueue_run(session, rule, kind, page_id=row_uuid, key=key)
    if replay:
        await jobs.enqueue(
            session,
            REPLAY_IMPORT_TASK,
            idempotency_key=f"automation:import:{event.target_id}",
            page_id=event.target_id,
            runs=replay,
        )


async def on_workspace_create(session: AsyncSession, event: events.Event) -> None:
    if event.workspace_id is not None:
        await ensure_defaults(session, event.workspace_id, owner_id=event.actor_user_id)


events.subscribe(on_memory_event, actions=MEMORY_ACTIONS)
events.subscribe(on_page_event, actions=["page.change_content"])
events.subscribe(
    on_row_update,
    actions=[
        "database_row.create",
        "database_row.update",
        "database_row.bulk_update",
        "database_row.click_button",
    ],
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
        if definition.trigger.type not in ("schedule", "date_reached"):
            rule.next_run_at = None
            continue
        clock = definition.trigger if definition.trigger.type == "schedule" else date_schedule()
        slot = rule.next_run_at or now
        key = slot.isoformat()
        if definition.trigger.type == "date_reached":
            since = slot - DATE_INTERVAL
            key = f"{now.isoformat()}~{since.isoformat()}~"
        await enqueue_run(
            session,
            rule,
            "schedule",
            key=key,
        )
        workspace = await session.get(Workspace, rule.workspace_id)
        assert workspace is not None
        rule.next_run_at = next_run_at(clock, get_settings(workspace).time_zone, now)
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
        prefix = deferred_key_prefix(workspace_id, project_id)
        await jobs.resume_deferred(session, RUN_TASK, prefix)
        await jobs.resume_deferred(session, REPLAY_IMPORT_TASK, prefix)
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
    for rule in await session.scalars(
        select(AutomationRule).where(AutomationRule.id.in_(pending.distinct()))
    ):
        await enqueue_run(
            session,
            rule,
            "manual",
            idempotency_key=f"automation:{rule.id}:restore",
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
