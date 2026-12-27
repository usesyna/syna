"""One run of a rule, from a job: access, limits, idempotency, the action, the history.

A run
-----
1. The rule is read again: disabled or paused rules do nothing.
2. The owner's access is checked now (:func:`owner_access`). An owner removed,
   suspended or without the role the rule needs pauses the rule with a reason;
   so does a workspace that requires two-step verification when the owner has
   not turned it on (``two_step_required``). A rule an agent wrote runs with that
   access narrowed to the limits of the agent's token, while the token still
   authenticates (``envelope``).
3. A rule whose action needs a model waits while none is configured: nothing
   is recorded, the rule shows ``waiting_for_model``.
4. Rate limits (per rule and per workspace) put the job back for later; the
   daily budget of model calls of the workspace makes the run ``skipped``.
5. The run is claimed by its ``dedupe_key`` (``automation_runs``), committed
   on its own: a second delivery of the same event finds it and stops, a retry
   after a failure takes it over.
6. The action reads through the owner's access and writes inside
   ``origin.rule_writes`` so that nothing it writes triggers rules.
7. The run is finished with its counts, cost and one audit event; a failure is
   recorded with a plain reason, provider errors are retried with backoff, and
   :data:`PAUSE_AFTER_FAILURES` failures in a row pause the rule.
"""

import base64
import dataclasses
import logging
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import String, and_, delete, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, jobs, limits, llm, permissions
from syna.auth.principal import principal_of_user
from syna.automations import actions, envelope, gradual, living
from syna.automations.actions import ActionFailed, BlockRemoved, BudgetExhausted, RunContext
from syna.automations.living import human_hash
from syna.automations.models import (
    AutomationBatchCursor,
    AutomationDeferredItem,
    AutomationPageBlock,
    AutomationPreviewCount,
    AutomationRule,
    AutomationRun,
    RunStatus,
)
from syna.automations.origin import imported_echo
from syna.automations.schemas import (
    ITEM_ACTIONS,
    MODEL_ACTIONS,
    ROW_EVENT_TYPES,
    AutomationDryRun,
    AutomationDryRunFact,
    AutomationDryRunStatement,
    RuleConditions,
    RuleDefinition,
)
from syna.automations.webhooks import uses_webhook
from syna.connections.models import Connection
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.llm import settings as llm_settings
from syna.memory.access import (
    as_read,
    emptied,
    get_readable,
    readable_items,
    shown,
    within_conversations_option,
)
from syna.memory.errors import ItemNotFound
from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging.models import Conversation
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.workspaces.models import Project, Workspace
from syna.workspaces.settings import get_settings

logger = logging.getLogger("syna.automations")

RULE_RUNS_PER_HOUR = 120
WORKSPACE_RUNS_PER_MINUTE = 120
DAILY_MODEL_CALLS = 1000


def asked_budget() -> int:
    """The calls of the day after which what someone asked for waits (``gradual``)."""
    return min(gradual.ASKED_PER_DAY, DAILY_MODEL_CALLS)


PAUSE_AFTER_FAILURES = 5
RATE_LIMIT_DELAY = timedelta(minutes=5)
INACTIVE_RETRY_DELAY = timedelta(days=30)
BATCH_LIMIT = 50
# Items looked at in one batch, matching the conditions or not.
BATCH_SCAN = 500
BATCH_WINDOW = timedelta(days=7)
# A run belongs to its worker this long after it last showed progress (``actions.renew_lease``);
# past it, the worker died: a redelivery takes it over, or the sweeper runs it again.
RUN_LEASE = timedelta(minutes=15)
ABANDONED_BATCH = 100
# At most this many chunks per deadline tick, with the usual run limits checked at claim.
DEADLINE_CHUNKS_PER_TICK = 30

RUN_TASK = "automations.run_rule"

PAUSE_OWNER = "owner_lost_access"
PAUSE_FAILURES = "repeated_failures"
PAUSE_BLOCK = "block_removed"
PAUSE_TWO_STEP = "two_step_required"
PAUSE_DATABASE_MOVED = "database_moved"
PAUSE_PROJECT_MERGED = "project_merged"
PAUSE_PROJECT_WORKSPACE_MOVED = "project_workspace_moved"
PAUSE_INVITE_WITHDRAWN = "invite_withdrawn"
PROVIDER_FAILED = "The model provider failed. Details are in the server log."


def definition_of(rule: AutomationRule) -> RuleDefinition:
    return RuleDefinition.model_validate(
        {"trigger": rule.trigger, "conditions": rule.conditions, "action": rule.action}
    )


# --- Owner, model, limits -----------------------------------------------------


async def owner_access(
    session: AsyncSession, rule: AutomationRule
) -> tuple[Principal | None, str, str]:
    """The owner's principal when they may still run the rule, else the pause code and why.

    The run counts as verified for a workspace that requires two-step verification
    only when the owner turned it on or signs in only through single sign-on, like
    their tokens (``principal_of_user``). For a rule an agent wrote, the principal is
    narrowed to the limits of its token (``envelope``), and the role checks below are
    made with it: the rule does nothing its token could not do.
    """
    if rule.owner_id is None:
        return (
            None,
            PAUSE_OWNER,
            "The owner of this rule no longer has an account: an admin can take it over.",
        )
    principal = dataclasses.replace(
        await principal_of_user(session, rule.owner_id), workspace_id=rule.workspace_id
    )
    if rule.envelope is not None:
        principal = envelope.limited(principal, rule.envelope)
    workspace = await permissions.get_workspace_access(session, principal, rule.workspace_id)
    if workspace is None:
        if rule.workspace_id in await permissions.workspaces_requiring_two_step(session, principal):
            return (
                None,
                PAUSE_TWO_STEP,
                (
                    "This workspace requires two-step verification and the owner of this rule has "
                    "not turned it on: the rule runs again once they do and it is resumed, or an "
                    "admin can take it over."
                ),
            )
        return (
            None,
            PAUSE_OWNER,
            (
                "The owner of this rule no longer has access to this workspace: an admin can take "
                "it over."
            ),
        )
    if not workspace.role.at_least(Role.ADMIN) and uses_webhook(rule.action):
        return (
            None,
            PAUSE_OWNER,
            (
                "The owner of this rule, which sends to a webhook, is no longer an admin: an "
                "admin can take it over."
            ),
        )
    if rule.project_id is None:
        if not workspace.role.at_least(Role.ADMIN):
            return (
                None,
                PAUSE_OWNER,
                (
                    "The owner of this workspace-wide rule is no longer an admin: an admin can "
                    "take it over."
                ),
            )
        return principal, "", ""
    project = await permissions.get_project_access(session, principal, rule.project_id)
    if project is None or not project.role.at_least(Role.EDITOR):
        return (
            None,
            PAUSE_OWNER,
            ("The owner of this rule can no longer edit its project: an admin can take it over."),
        )
    return principal, "", ""


async def model_ready(session: AsyncSession, workspace: Workspace) -> bool:
    try:
        await llm_settings.resolve(session, workspace, "fast")
    except llm.NotConfigured:
        return False
    return True


async def pause(
    session: AsyncSession,
    rule: AutomationRule,
    code: str,
    reason: str,
    *,
    database_id: str | None = None,
) -> None:
    rule.paused_at = datetime.now(UTC)
    rule.pause_code = code
    rule.pause_reason = reason
    await session.flush()
    await events.emit(
        session,
        "automation_rule.pause",
        workspace_id=rule.workspace_id,
        target_type="automation_rule",
        target_id=rule.id,
        metadata={"code": code, **({"database_id": database_id} if database_id else {})},
    )


async def _rate_limited(session: AsyncSession, rule: AutomationRule) -> bool:
    # Serialize admission with other runs in the workspace until the claim commits.
    await session.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtextextended(f"automations.rate:{rule.workspace_id}", 0)
            )
        )
    )
    per_rule = await session.scalar(
        select(func.count()).where(
            AutomationRun.rule_id == rule.id,
            AutomationRun.created_at > func.now() - timedelta(hours=1),
        )
    )
    if per_rule >= RULE_RUNS_PER_HOUR:
        return True
    per_workspace = await session.scalar(
        select(func.count()).where(
            AutomationRun.workspace_id == rule.workspace_id,
            AutomationRun.created_at > func.now() - timedelta(minutes=1),
        )
    )
    return per_workspace >= WORKSPACE_RUNS_PER_MINUTE


# --- Conditions ---------------------------------------------------------------


def matches(rule: AutomationRule, conditions: RuleConditions, item: MemoryItem) -> bool:
    """Whether the item passes the rule's scope and typed filters."""
    if rule.project_id is not None and item.project_id != rule.project_id:
        return False
    if conditions.project_ids and item.project_id not in conditions.project_ids:
        return False
    if conditions.kinds and item.kind.value not in conditions.kinds:
        return False
    if conditions.source_types and item.source_type not in conditions.source_types:
        return False
    if item.source_type in conditions.exclude_source_types:
        return False
    if conditions.connection_ids and item.connection_id not in conditions.connection_ids:
        return False
    if conditions.min_level_rank is not None and item.level_rank < conditions.min_level_rank:
        return False
    if conditions.max_level_rank is not None and item.level_rank > conditions.max_level_rank:
        return False
    if conditions.labels and not set(conditions.labels) & set(item.labels):
        return False
    if conditions.text_contains:
        needle = conditions.text_contains.casefold()
        if needle not in f"{item.title or ''}\n{item.body or ''}".casefold():
            return False
    return True


# --- Targets --------------------------------------------------------------------

# The latest items looked at to find examples of what a rule matches.
MATCH_SCAN = 1000


async def recent_matches(
    session: AsyncSession, rule: AutomationRule, caller: Principal, limit: int
) -> list[MemoryItem]:
    """The latest items the rule's trigger and conditions match, newest first.

    Only items the caller can read and the rule's owner can read (it acts with
    their access, so it would not see the others): an example is never
    something the caller is not shown, nor something the rule would not do.
    """
    owner, code, reason = await owner_access(session, rule)
    if owner is None:
        raise ApiError(409, f"automation_rule.{code}", reason)
    definition = definition_of(rule)
    stmt = readable_items(caller, workspace_id=rule.workspace_id, project_id=rule.project_id).where(
        ~emptied()
    )
    trigger = definition.trigger
    if trigger.type == "page":
        stmt = stmt.where(MemoryItem.kind == MemoryKind.PAGE)
        if trigger.page_id is not None:
            stmt = stmt.where(MemoryItem.external_id == str(trigger.page_id))
    if definition.action.type == "database_action" or (
        definition.action.type == "digest" and definition.action.rows
    ):
        from syna.automations.database_rules import matching_rows

        bound = (
            definition.action
            if definition.action.type == "database_action"
            else definition.action.rows
        )
        stmt = stmt.where(MemoryItem.kind == MemoryKind.PAGE)
        for principal in (caller, owner):
            rows = matching_rows(principal, rule.project_id, bound, trigger=trigger)
            stmt = stmt.where(
                MemoryItem.external_id.in_(rows.with_only_columns(Page.id.cast(String)))
            )
    found = await session.scalars(
        stmt.order_by(MemoryItem.updated_at.desc(), MemoryItem.id.desc()).limit(MATCH_SCAN)
    )
    found = await as_read(session, caller, list(found))
    matching = [item for item in found if matches(rule, definition.conditions, item)]
    if not matching:
        return []
    owned = set(
        await session.scalars(
            readable_items(owner, workspace_id=rule.workspace_id, project_id=rule.project_id)
            .where(MemoryItem.id.in_([item.id for item in matching]))
            .with_only_columns(MemoryItem.id)
        )
    )
    return [item for item in matching if item.id in owned][:limit]


async def page_mirror(session: AsyncSession, page_id: uuid.UUID) -> MemoryItem | None:
    return await session.scalar(
        select(MemoryItem).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(page_id)
        )
    )


async def _batch(ctx: RunContext) -> list[MemoryItem]:
    """For a scheduled or manual run of an item rule: the items changed after its cursor.

    Oldest first by ``(updated_at, id)``, so that the cursor moves only past
    what was looked at (:func:`_act`), and the rest waits for the next batch.
    """
    rule = ctx.rule
    if rule.batch_cursor_at is not None and rule.batch_cursor_id is not None:
        at, after_id = rule.batch_cursor_at, rule.batch_cursor_id
    else:
        last = await ctx.session.scalar(
            select(func.max(AutomationRun.created_at)).where(
                AutomationRun.rule_id == rule.id, AutomationRun.status == RunStatus.SUCCEEDED
            )
        )
        at, after_id = last or datetime.now(UTC) - BATCH_WINDOW, uuid.UUID(int=0)
    stmt = readable_items(ctx.principal, workspace_id=ctx.workspace.id, project_id=rule.project_id)
    inputs = derived.item_inputs
    scope = permissions.access_scope_cte(
        ctx.principal, workspace_id=ctx.workspace.id, project_id=rule.project_id
    )
    hidden = (
        select(literal(rule.id), MemoryItem.id)
        .join(
            scope,
            permissions.content_visible(
                ctx.principal,
                scope,
                MemoryItem.project_id,
                MemoryItem.level_rank,
                audience_id=MemoryItem.audience_id,
            ),
        )
        .where(
            shown(),
            within_conversations_option(ctx.principal),
            select(inputs.c.item_id)
            .join(Project, Project.id == inputs.c.project_id)
            .where(inputs.c.item_id == MemoryItem.id, Project.trashed_at.is_not(None))
            .exists(),
        )
    )
    if rule.project_id is None:
        # Keep the initial lower bound for projects first seen after a restore.
        rule.batch_cursor_at, rule.batch_cursor_id = at, after_id
        cursor = AutomationBatchCursor
        cursor_match = and_(cursor.rule_id == rule.id, cursor.project_id == MemoryItem.project_id)
        stmt = stmt.outerjoin(cursor, cursor_match)
        hidden = hidden.outerjoin(cursor, cursor_match)
        lower = tuple_(
            func.coalesce(cursor.cursor_at, at), func.coalesce(cursor.cursor_id, after_id)
        )
    else:
        lower = tuple_(at, after_id)
    ahead = tuple_(MemoryItem.updated_at, MemoryItem.id) > lower
    deferred = AutomationDeferredItem
    # A file still being read may end behind the place this batch reaches: its text is stored
    # by a transaction that began before. Saved at once, so that nobody who changes the file
    # waits for the calls of this run; and first, as this run may write the same rows below.
    reading = stmt.where(gradual.being_read(), ~gradual.set_aside(rule.id))
    async with SessionLocal() as session:
        await session.execute(
            insert(deferred)
            .from_select(
                ["rule_id", "item_id"], reading.with_only_columns(literal(rule.id), MemoryItem.id)
            )
            .on_conflict_do_nothing()
        )
        await session.commit()
    await ctx.session.execute(
        insert(deferred)
        .from_select(["rule_id", "item_id"], hidden.where(ahead))
        .on_conflict_do_nothing()
    )
    pending = select(deferred.item_id).where(deferred.rule_id == rule.id)
    stmt = (
        # The items of a large import wait for someone to ask for them, and a file for its
        # whole text, which puts it ahead again (``gradual``).
        stmt.where(
            or_(ahead, MemoryItem.id.in_(pending)),
            ~emptied(),
            ~gradual.set_aside(rule.id),
            ~gradual.being_read(),
        )
        .order_by(MemoryItem.updated_at, MemoryItem.id)
        .limit(BATCH_SCAN)
    )
    items = list(await ctx.session.scalars(stmt))
    ctx.more = len(items) == BATCH_SCAN
    return items


# --- Running --------------------------------------------------------------------


def job_key(
    rule: AutomationRule,
    trigger: str,
    *,
    item_id: uuid.UUID | None = None,
    page_id: uuid.UUID | None = None,
    key: str | None = None,
) -> str:
    """The idempotency key of a waiting job: one per rule and target."""
    if trigger == "memory_item":
        per_item = rule.action["type"] in ITEM_ACTIONS
        return f"automation:{rule.id}:" + (f"item:{item_id}" if per_item else "refresh")
    if trigger in ROW_EVENT_TYPES:
        return f"automation:{rule.id}:row:{page_id}:{key}"
    if trigger == "page":
        return f"automation:{rule.id}:page:{page_id}:{rule.definition_revision}"
    if trigger == "schedule":
        if rule.trigger["type"] == "date_reached" and rule.action.get("operation") == "steps":
            return f"automation:{rule.id}:deadline:{rule.definition_revision}"
        return f"automation:{rule.id}:schedule:{key}"
    return f"automation:{rule.id}:manual"


def deferred_key_prefix(workspace_id: uuid.UUID, project_id: uuid.UUID | str | None) -> str:
    return f"automation:trash:{workspace_id}:{project_id or 'workspace'}:"


async def enqueue_run(
    session: AsyncSession,
    rule: AutomationRule,
    trigger: str,
    *,
    item_id: uuid.UUID | None = None,
    page_id: uuid.UUID | None = None,
    key: str | None = None,
    idempotency_key: str | None = None,
    delay: timedelta | None = None,
    revision: int | None = None,
) -> int | None:
    return await jobs.enqueue(
        session,
        RUN_TASK,
        idempotency_key=idempotency_key
        or job_key(rule, trigger, item_id=item_id, page_id=page_id, key=key),
        delay=delay,
        rule_id=rule.id,
        trigger=trigger,
        item_id=item_id,
        page_id=page_id,
        key=key,
        revision=revision if revision is not None else rule.definition_revision,
    )


async def _claim(
    session: AsyncSession,
    rule: AutomationRule,
    *,
    trigger: str,
    dedupe_key: str,
    target_type: str | None,
    target_id: uuid.UUID | None,
    input_ids: list[uuid.UUID] | None = None,
) -> AutomationRun | None:
    """The run to carry out, committed as running; None when it already happened."""
    inserted = await session.scalar(
        insert(AutomationRun)
        .values(
            rule_id=rule.id,
            definition_revision=rule.definition_revision,
            workspace_id=rule.workspace_id,
            trigger=trigger,
            dedupe_key=dedupe_key[:200],
            status=RunStatus.RUNNING,
            target_type=target_type,
            target_id=target_id,
            input_ids=input_ids,
            lease_until=func.now() + RUN_LEASE,
        )
        .on_conflict_do_nothing(index_elements=["rule_id", "dedupe_key"])
        .returning(AutomationRun.id)
    )
    if inserted is None:
        existing = await session.scalar(
            select(AutomationRun)
            .where(AutomationRun.rule_id == rule.id, AutomationRun.dedupe_key == dedupe_key[:200])
            .with_for_update()
        )
        if existing is None:
            return None
        held_until = existing.lease_until or existing.created_at + RUN_LEASE
        stale = existing.status is RunStatus.RUNNING and held_until < datetime.now(UTC)
        # Skipped for the budget of its day, and asked for again.
        unpaid = existing.status is RunStatus.SKIPPED and "budget" in existing.skipped
        if existing.status is not RunStatus.FAILED and not stale and not unpaid:
            return None
        existing.status = RunStatus.RUNNING
        existing.definition_revision = rule.definition_revision
        if input_ids is not None:
            existing.input_ids = sorted(set(existing.input_ids or ()) | set(input_ids))
        existing.attempts += 1
        existing.error = None
        existing.lease_until = datetime.now(UTC) + RUN_LEASE
        run_id = existing.id
    else:
        run_id = inserted
    await session.commit()
    return await session.get(AutomationRun, run_id, populate_existing=True)


async def _running(session: AsyncSession, rule_id: uuid.UUID, dedupe_key: str) -> bool:
    status = await session.scalar(
        select(AutomationRun.status).where(
            AutomationRun.rule_id == rule_id, AutomationRun.dedupe_key == dedupe_key[:200]
        )
    )
    return status is RunStatus.RUNNING


def _describe(exc: BaseException) -> tuple[str, bool]:
    """A plain reason for the run history, and whether to try again later."""
    if isinstance(exc, llm.ProviderError):
        return PROVIDER_FAILED, exc.retryable
    if isinstance(exc, llm.CeilingExceeded):
        return "The content is above what may be sent to the model provider.", False
    if isinstance(exc, llm.NotConfigured):
        return "No model is configured for automations.", False
    if isinstance(exc, ActionFailed):
        return str(exc), False
    return "The rule failed unexpectedly; the details are in the server log.", False


async def _finish(
    session: AsyncSession, run: AutomationRun, ctx: RunContext, status: RunStatus, error: str | None
) -> None:
    run.status = status
    run.read_count = ctx.read
    run.written_count = ctx.written
    run.skipped = dict(ctx.skipped)
    run.model_calls = ctx.model_calls
    run.input_tokens = ctx.input_tokens
    run.output_tokens = ctx.output_tokens
    run.cost_usd = ctx.cost
    run.error = error
    run.finished_at = datetime.now(UTC)
    run.input_ids = sorted(ctx.inputs)
    await session.flush()
    await events.emit(
        session,
        "automation_rule.run",
        workspace_id=run.workspace_id,
        target_type="automation_rule",
        target_id=run.rule_id,
        actor_user_id=ctx.principal.user_id,
        outcome="failure" if status is RunStatus.FAILED else "success",
        metadata={
            "run_id": run.id,
            "input_ids": run.input_ids,
            "target_id": run.target_id,
            "trigger": run.trigger,
            "status": status,
            "read": ctx.read,
            "written": ctx.written,
            "skipped": dict(ctx.skipped),
            "model_calls": ctx.model_calls,
        },
    )


class RetryLater(Exception):
    """The run failed for a reason that may pass: the job is retried with backoff."""


async def _context(
    session: AsyncSession,
    rule: AutomationRule,
    principal: Principal,
    workspace: Workspace,
    *,
    ready: bool,
    dry_run: bool,
    limit: int | None = None,
) -> RunContext:
    limit = DAILY_MODEL_CALLS if limit is None else limit
    budget = limit - await actions.model_calls_today(session, workspace.id)
    return RunContext(
        session=session,
        rule=rule,
        definition=definition_of(rule),
        principal=principal,
        workspace=workspace,
        ceiling=get_settings(workspace).external_processing_max_rank,
        model_ready=ready,
        budget_left=max(budget, 0),
        budget_limit=limit,
        dry_run=dry_run,
    )


async def _act(
    ctx: RunContext, items: list[MemoryItem] | None, batch: bool, *, row_id: uuid.UUID | None = None
) -> None:
    """The action on each item (item rules) or on the rule's pages (page rules)."""
    action = ctx.definition.action.type
    if action == "database_action":
        from syna.automations.database_rules import execute

        await execute(ctx, row_id)
        return
    if action not in ITEM_ACTIONS:
        await actions.PAGE_ACTIONS[action](ctx)
        return
    matched = 0
    for item in await as_read(ctx.session, ctx.principal, items or []):
        # A batch moves its checkpoint past each item once it is done with it.
        position = (item.updated_at, item.id)
        if batch:
            if not matches(ctx.rule, ctx.definition.conditions, item):
                ctx.checkpoint(item.project_id, position)
                continue
            if matched >= BATCH_LIMIT:
                ctx.more = True
                return
            matched += 1
        ctx.inputs.add(item.id)
        try:
            await get_readable(ctx.session, ctx.principal, item.id)
        except (ItemNotFound, ApiError):
            ctx.skip("no_access")
            ctx.checkpoint(item.project_id, position)
            continue
        if batch and (reason := actions.precondition(ctx.definition, item)) is not None:
            ctx.skip(reason)
            ctx.checkpoint(item.project_id, position)
            continue
        await actions.ITEM_ACTIONS[action](ctx, item)
        ctx.checkpoint(item.project_id, position)


async def _inactive_project(
    session: AsyncSession,
    rule: AutomationRule,
    item_id: uuid.UUID | None,
    page_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Identify the restore that should wake this invocation."""
    projects = {
        rule.project_id,
        *rule.conditions.get("project_ids", []),
        *rule.action.get("project_ids", []),
    } - {None}
    inputs = derived.block_inputs
    candidates = select(inputs.c.project_id).where(inputs.c.rule_id == rule.id)
    candidates = candidates.union_all(
        select(Page.project_id)
        .join(AutomationPageBlock, AutomationPageBlock.page_id == Page.id)
        .where(AutomationPageBlock.rule_id == rule.id),
        select(MemoryItem.project_id).where(MemoryItem.id == item_id),
        select(derived.item_inputs.c.project_id).where(derived.item_inputs.c.item_id == item_id),
        select(Page.project_id).where(Page.id.in_([page_id, rule.action.get("page_id")])),
        select(Conversation.project_id).where(
            Conversation.id == rule.action.get("conversation_id")
        ),
        select(Connection.project_id).where(Connection.id == rule.action.get("connection_id")),
        select(inputs.c.project_id).where(inputs.c.page_id == page_id),
    )
    return await session.scalar(
        select(Project.id)
        .where(
            Project.workspace_id == rule.workspace_id,
            Project.trashed_at.is_not(None),
            or_(Project.id.in_(projects), Project.id.in_(candidates)),
        )
        .order_by(Project.id)
        .limit(1)
    )


async def item_starts_runs(session: AsyncSession, item: MemoryItem | None) -> bool:
    """Whether the item may start a run of a memory trigger: it is there, out of the trash,
    and not what a rule wrote in its source imported back."""
    return item is not None and item.trashed_at is None and not await imported_echo(session, item)


async def trigger_holds(
    session: AsyncSession, rule: AutomationRule, run: AutomationRun | None
) -> bool:
    """Whether what started ``run`` would start it now, as :func:`_run_chunk` checks it: no
    project it involves is in the trash, and the item or page it was for is still there
    and meets the rule's conditions. For the draft of a run, approved later.

    The item, or the page's project and its mirror, are share-locked until the transaction
    ends: a change of the item (its labels, text, project or trash) or a move, level or
    audience change or the trash of the page waits for the publication that checked it."""
    item_id = page_id = None
    if run is not None and run.target_id is not None:
        if run.target_type == "page":
            page_id = run.target_id
        else:
            item_id = run.target_id
    if await _inactive_project(session, rule, item_id, page_id) is not None:
        return False
    item: MemoryItem | None = None
    if item_id is not None:
        item = await session.get(
            MemoryItem, item_id, populate_existing=True, with_for_update={"read": True}
        )
        if not await item_starts_runs(session, item):
            return False
    elif run is not None and page_id is not None and run.trigger == "page":
        unlocked = await session.get(Page, page_id)
        if unlocked is None or not await permissions.lock_active_tenancy(
            session, unlocked.workspace_id, unlocked.project_id
        ):
            return False
        page = await session.get(Page, page_id, populate_existing=True)
        if (
            page is None
            or page.project_id != unlocked.project_id
            or page.audience_id is not None
            or page.trashed_at is not None
        ):
            return False
        item = await session.scalar(
            select(MemoryItem)
            .where(MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(page_id))
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    return item is None or matches(rule, definition_of(rule).conditions, item)


async def run_rule(
    *,
    rule_id: uuid.UUID,
    trigger: str,
    item_id: uuid.UUID | None = None,
    page_id: uuid.UUID | None = None,
    key: str | None = None,
    revision: int | None = None,
) -> None:
    """Run a rule for an event or scan a bounded number of chunks for a deadline tick."""
    for _ in range(DEADLINE_CHUNKS_PER_TICK):
        more = await _run_chunk(
            rule_id=rule_id,
            trigger=trigger,
            item_id=item_id,
            page_id=page_id,
            key=key,
            revision=revision,
        )
        if not more:
            return


async def _run_chunk(
    *,
    rule_id: uuid.UUID,
    trigger: str,
    item_id: uuid.UUID | None,
    page_id: uuid.UUID | None,
    key: str | None,
    revision: int | None,
) -> bool | None:
    from syna.automations import row_steps

    async with SessionLocal() as guard, SessionLocal() as session:
        rule = await session.get(AutomationRule, rule_id)
        if rule is None:
            return
        # What someone asked for stays held, for another minute, until it is done.
        asked = key == gradual.ASKED and item_id is not None
        if asked and not await gradual.is_asked(session, rule, item_id):
            return  # Stopped meanwhile, or done.
        if not rule.enabled or rule.paused_at is not None:
            return
        current_revision = rule.definition_revision
        if revision is not None and current_revision != revision:
            return
        definition = definition_of(rule)
        kind = definition.trigger.type
        if kind == "button_clicked" and (trigger != kind or page_id is None):
            return
        if definition.action.type == "webhook" and trigger != kind:
            return  # Sends what its event matched only: never a manual or recovered batch.
        modern = getattr(definition.action, "operation", None) == "steps"
        parts = (key or "").split("~")
        row_job = trigger in ROW_EVENT_TYPES or (trigger == "schedule" and len(parts) == 3)
        if revision is None and row_job and current_revision != 1:
            return
        if modern:
            if len(parts) != 3:
                return
            if kind == "date_reached":
                if trigger != "schedule" or page_id is not None:
                    return
            elif trigger != kind or page_id is None:
                return
        deadline = modern and kind == "date_reached"
        # Row steps and outbound runs keep their work in one transaction. Its workspace
        # lock leaves one connection available for independently committed side effects.
        # Legacy document writes commit their work during the run and need a separate lock.
        guard_work = modern or definition.action.type == "connection_action"
        tenancy = session if guard_work else guard
        if deadline:
            acquired = await tenancy.scalar(
                select(
                    func.pg_try_advisory_xact_lock(
                        func.hashtextextended(f"automations.deadline:{rule_id}", 0)
                    )
                )
            )
            if not acquired:
                return
            await session.refresh(rule)
            if (
                rule.definition_revision != current_revision
                or not rule.enabled
                or rule.paused_at is not None
            ):
                return
        active = await permissions.lock_active_tenancy(tenancy, rule.workspace_id, None)
        blocked = None
        if active:
            blocked = await _inactive_project(session, rule, item_id, page_id)
        if not active or blocked is not None:
            if deadline:
                return  # The scheduler will pick it up when the tenancy is active.
            await enqueue_run(
                session,
                rule,
                trigger,
                idempotency_key=deferred_key_prefix(rule.workspace_id, blocked or rule.project_id)
                + job_key(rule, trigger, item_id=item_id, page_id=page_id, key=key),
                # Restore makes it due immediately. A job left after purge sees no rule.
                delay=INACTIVE_RETRY_DELAY,
                item_id=item_id,
                page_id=page_id,
                key=key,
            )
            await session.commit()
            return
        if item_id is not None and await session.scalar(select(gradual.being_read(item_id))):
            await enqueue_run(
                session,
                rule,
                trigger,
                idempotency_key=gradual.reading_key(item_id)
                + job_key(rule, trigger, item_id=item_id, key=key),
                delay=gradual.READING_DELAY,
                item_id=item_id,
                key=key,
            )
            await session.commit()
            return
        principal, code, reason = await owner_access(session, rule)
        if principal is None:
            await pause(session, rule, code, reason)
            await session.commit()
            return
        workspace = await session.get(Workspace, rule.workspace_id)
        assert workspace is not None
        action = definition.action.type
        row_event_parts: list[str] = []
        ready = await model_ready(session, workspace)
        if action in MODEL_ACTIONS and not ready:
            return  # Waiting for a model: shown on the rule, nothing recorded.

        # What the run is about, and the key that makes it happen once.
        item: MemoryItem | None = None
        target_type, target_id = None, None

        async def nothing_to_do() -> None:
            if asked:
                await gradual.let_go(session, item_id, [rule_id])
                await session.commit()

        if trigger == "memory_item" and key == gradual.REFRESH:
            # For all the items that came in: the one that started it may be gone.
            dedupe_key = f"refresh:{uuid.uuid4()}"
        elif trigger == "memory_item":
            assert item_id is not None
            item = await session.get(MemoryItem, item_id)
            if not await item_starts_runs(session, item):
                return await nothing_to_do()
            if gradual.holds(rule) and await gradual.left_alone(session, rule, item_id):
                return
            dedupe_key = f"item:{item.id}:{item.content_hash}"
            target_type, target_id = "memory_item", item.id
        elif trigger in ROW_EVENT_TYPES:
            if page_id is None or definition.trigger.type != trigger:
                return
            if modern:
                row_event_parts = parts
            dedupe_key = f"row:{page_id}:{key}"
            target_type, target_id = "page", page_id
        elif trigger == "page":
            assert page_id is not None
            page = await session.get(Page, page_id)
            if page is None or page.audience_id is not None or page.trashed_at is not None:
                return
            snapshot = await session.scalar(select(Page.content_json).where(Page.id == page_id))
            dedupe_key = f"page:{page_id}:{human_hash(snapshot)}"
            target_type, target_id = "page", page_id
            item = await page_mirror(session, page_id)
            if item is None and action in ITEM_ACTIONS:
                return
        else:
            dedupe_key = f"{trigger}:{key or uuid.uuid4()}"
        if item is not None:
            await as_read(session, principal, [item])
            if not matches(rule, definition.conditions, item):
                return await nothing_to_do()
            if action in ITEM_ACTIONS and actions.precondition(definition, item) is not None:
                return await nothing_to_do()

        if action in ITEM_ACTIONS and item is None:
            # Restore and a manual/scheduled run may both find the same pending
            # item. Serialize their batch reads across the action's internal commits.
            await tenancy.execute(
                select(
                    func.pg_advisory_xact_lock(
                        func.hashtextextended(f"automations.batch:{rule.id}", 0)
                    )
                )
            )

        prepared = None
        if deadline:
            slot, since, _ = parts
            tick_at = datetime.fromisoformat(slot)
            checked_at = rule.deadline_checked_at or datetime.fromisoformat(since)
            if tick_at <= checked_at:
                return
            ctx = await _context(session, rule, principal, workspace, ready=ready, dry_run=False)
            ctx.by_clock = trigger == "schedule"
            ctx.row_window = rule.deadline_window_at or tick_at
            ctx.row_window_start = checked_at
            ctx.row_cursor = rule.deadline_cursor_id
            try:
                prepared = await row_steps.prepare_steps(ctx, None)
            except ActionFailed:
                await _count_failure(session, rule)
                await session.commit()
                return
            if prepared is None:
                await session.commit()
                return
            if not prepared.rows:
                _save_deadline_scan(ctx, advance=True)
                await session.commit()
                return ctx.next_row_cursor is not None
            ctx.inputs.update(selected.item.id for selected in prepared.rows)
            async with SessionLocal() as admission:
                limited = await _rate_limited(admission, rule)
                run = None
                if not limited:
                    run = await _claim(
                        admission,
                        rule,
                        trigger=trigger,
                        dedupe_key=f"schedule:{slot}~{since}~{ctx.row_cursor or ''}",
                        target_type=None,
                        target_id=None,
                        input_ids=sorted(ctx.inputs),
                    )
            if limited:
                _save_deadline_scan(ctx, advance=False)
                await session.commit()
            if run is None:
                return
            ctx.inputs.update(run.input_ids or ())
        else:
            async with SessionLocal() if guard_work else nullcontext(session) as admission:
                if await _rate_limited(admission, rule):
                    await enqueue_run(
                        admission,
                        rule,
                        trigger,
                        delay=RATE_LIMIT_DELAY,
                        item_id=item_id,
                        page_id=page_id,
                        key=key,
                    )
                    await admission.commit()
                    return
                run = await _claim(
                    admission,
                    rule,
                    trigger=trigger,
                    dedupe_key=dedupe_key,
                    target_type=target_type,
                    target_id=target_id,
                )
            if run is None:
                if asked and not await _running(session, rule_id, dedupe_key):
                    await nothing_to_do()
                return
            rule = await session.get(AutomationRule, rule_id, populate_existing=True)
            if rule is None:
                return
            ctx = await _context(
                session,
                rule,
                principal,
                workspace,
                ready=ready,
                dry_run=False,
                limit=asked_budget() if asked else None,
            )
            ctx.by_clock = trigger == "schedule"
        run_id = run.id
        ctx.run_id, ctx.lease = run_id, RUN_LEASE
        if row_event_parts:
            ctx.row_event = True
            raw = base64.urlsafe_b64decode(row_event_parts[2])
            actor = uuid.UUID(bytes=raw[:16])
            ctx.row_actor = actor if actor.int else None
            ctx.row_chain = tuple(
                uuid.UUID(bytes=raw[offset : offset + 16]) for offset in range(16, len(raw), 16)
            )
        workspace_id, project_id = rule.workspace_id, rule.project_id
        batch, exhausted = False, False
        work = await session.begin_nested() if guard_work else None
        try:
            try:
                if run.definition_revision != rule.definition_revision:
                    ctx.skip("no_access")
                elif action in MODEL_ACTIONS and ctx.budget_left <= 0:
                    raise BudgetExhausted()
                if not ctx.skipped:
                    if prepared is not None:
                        await row_steps.apply_steps(ctx, prepared)
                    else:
                        batch = action in ITEM_ACTIONS and item is None
                        items = (
                            await _batch(ctx) if batch else ([item] if item is not None else None)
                        )
                        await _act(ctx, items, batch, row_id=page_id)
            except BudgetExhausted:
                ctx.skip("budget")
                exhausted = True
            if work is not None:
                await work.commit()
        except BlockRemoved:
            await (work or session).rollback()
            if not await permissions.lock_active_tenancy(session, workspace_id, project_id):
                return
            await _failed(
                session, run_id, rule_id, ctx, "The block of this rule was removed from its page."
            )
            rule = await session.get(AutomationRule, rule_id, populate_existing=True)
            assert rule is not None
            await pause(
                session,
                rule,
                PAUSE_BLOCK,
                "The block this rule kept up to date was removed from its page.",
            )
            await session.commit()
            return
        except Exception as exc:
            message, retry = _describe(exc)
            if isinstance(exc, llm.ProviderError):
                logger.warning("Model provider failed for rule %s: %s", rule_id, exc)
            elif not isinstance(exc, ActionFailed | llm.LlmError):
                logger.exception("Rule %s failed", rule_id)
            await (work or session).rollback()
            if not await permissions.lock_active_tenancy(session, workspace_id, project_id):
                return
            paused = await _failed(session, run_id, rule_id, ctx, message)
            if deadline and rule.definition_revision == current_revision:
                _save_deadline_scan(ctx, advance=False)
            await session.commit()
            if retry and not paused:
                raise RetryLater(message) from exc
            if asked and not retry:
                # The run says why: tried again only if someone asks, or it changes.
                await gradual.let_go(session, item_id, [rule_id])
                await session.commit()
            await _mark_blocks_failed(session, rule_id)
            return
        if not await permissions.lock_active_tenancy(session, workspace_id, project_id):
            return
        status = (
            RunStatus.SKIPPED
            if ctx.skipped and not ctx.written and (not ctx.read or modern)
            else RunStatus.SUCCEEDED
        )
        run = await session.get(AutomationRun, run_id, populate_existing=True)
        assert run is not None
        rule.consecutive_failures = 0
        # A run on one item leaves nothing of it to the next batch either.
        alone = item is not None and item.id in ctx.inputs and not exhausted
        if completed := [item.id] if alone else ctx.completed:
            await session.execute(
                delete(AutomationDeferredItem).where(
                    AutomationDeferredItem.rule_id == rule.id,
                    AutomationDeferredItem.item_id.in_(completed),
                )
            )
        if (
            batch
            and rule.project_id is not None
            and rule.project_id in ctx.checkpoints
            and (
                rule.batch_cursor_at is None
                or ctx.checkpoints[rule.project_id] > (rule.batch_cursor_at, rule.batch_cursor_id)
            )
        ):
            rule.batch_cursor_at, rule.batch_cursor_id = ctx.checkpoints[rule.project_id]
        elif batch and rule.project_id is None and ctx.checkpoints:
            for project, (at, item_id) in sorted(ctx.checkpoints.items()):
                cursor = AutomationBatchCursor
                await session.execute(
                    insert(cursor)
                    .values(rule_id=rule.id, project_id=project, cursor_at=at, cursor_id=item_id)
                    .on_conflict_do_update(
                        index_elements=[cursor.rule_id, cursor.project_id],
                        set_={"cursor_at": at, "cursor_id": item_id},
                        where=tuple_(cursor.cursor_at, cursor.cursor_id) < tuple_(at, item_id),
                    )
                )
        if batch and ctx.more and not exhausted:
            # The rest of the items, in a batch of its own.
            follow = f"continue:{uuid.uuid4()}"
            await enqueue_run(
                session,
                rule,
                trigger,
                idempotency_key=job_key(rule, "schedule", key=follow),
                key=follow,
            )
        if deadline:
            _save_deadline_scan(ctx, advance=not exhausted)
        if item is not None and gradual.holds(rule):
            if exhausted:
                # Not lost: it waits, and the rule says so.
                await gradual.hold(session, rule, item.id)
            else:
                await gradual.let_go(session, item.id, [rule.id])
        await _finish(session, run, ctx, status, None)
        await session.commit()
        return deadline and not exhausted and ctx.next_row_cursor is not None


def _save_deadline_scan(ctx: RunContext, *, advance: bool) -> None:
    assert ctx.row_window is not None
    if advance:
        ctx.rule.deadline_cursor_id = ctx.next_row_cursor
    if advance and ctx.next_row_cursor is None:
        ctx.rule.deadline_checked_at = ctx.row_window
        ctx.rule.deadline_window_at = None
    else:
        ctx.rule.deadline_checked_at = ctx.row_window_start
        ctx.rule.deadline_window_at = ctx.row_window


async def _mark_blocks_failed(session: AsyncSession, rule_id: uuid.UUID) -> None:
    """The refresh failed for good: the blocks of the rule say so."""
    page_ids = await session.scalars(
        select(AutomationPageBlock.page_id).where(AutomationPageBlock.rule_id == rule_id)
    )
    for page_id in list(page_ids):
        await living.mark_failed(page_id, rule_id)


async def _failed(
    session: AsyncSession, run_id: uuid.UUID, rule_id: uuid.UUID, ctx: RunContext, message: str
) -> bool:
    """Record a failed run; returns whether the rule got paused for failing too often."""
    run = await session.get(AutomationRun, run_id, populate_existing=True)
    rule = await session.get(AutomationRule, rule_id, populate_existing=True, with_for_update=True)
    assert run is not None
    assert rule is not None
    await _finish(session, run, ctx, RunStatus.FAILED, message)
    if run.definition_revision != rule.definition_revision:
        return False
    return await _count_failure(session, rule)


async def _count_failure(session: AsyncSession, rule: AutomationRule) -> bool:
    rule.consecutive_failures += 1
    if rule.consecutive_failures >= PAUSE_AFTER_FAILURES and rule.paused_at is None:
        await pause(
            session,
            rule,
            PAUSE_FAILURES,
            f"Paused after {rule.consecutive_failures} failed runs in a row.",
        )
        return True
    return False


# --- Abandoned runs ---------------------------------------------------------------

ABANDONED = "The run stopped before it finished (its worker ended): it is run again."


async def recover_abandoned(session: AsyncSession) -> int:
    """Fail the runs whose worker died, and queue each of them again; returns how many.

    The new attempt takes the run over (``_claim``). An outward action it had
    sent without knowing the answer is not sent again (``actions.connection_action``).
    """
    runs = list(
        await session.scalars(
            select(AutomationRun)
            .join(AutomationRule, AutomationRule.id == AutomationRun.rule_id)
            .where(
                AutomationRun.status == RunStatus.RUNNING,
                permissions.active_tenancy(AutomationRule.workspace_id, AutomationRule.project_id),
                func.coalesce(AutomationRun.lease_until, AutomationRun.created_at + RUN_LEASE)
                < func.now(),
            )
            .order_by(AutomationRun.created_at)
            .limit(ABANDONED_BATCH)
            .with_for_update(of=AutomationRun, skip_locked=True)
        )
    )
    recovered = 0
    for run in runs:
        rule = await session.get(AutomationRule, run.rule_id)
        if rule is None:
            continue
        item_id = run.target_id if run.target_type == "memory_item" else None
        page_id = run.target_id if run.target_type == "page" else None
        key = None
        if not await permissions.lock_active_tenancy(
            session, rule.workspace_id, rule.project_id
        ) or await _inactive_project(session, rule, item_id, page_id):
            continue
        recovered += 1
        run.status = RunStatus.FAILED
        run.error = ABANDONED
        run.finished_at = datetime.now(UTC)
        if (
            run.trigger == "schedule"
            and rule.trigger["type"] == "date_reached"
            and rule.action.get("operation") == "steps"
        ):
            continue  # The next tick resumes from the committed cursor.
        if run.trigger in ROW_EVENT_TYPES:
            key = run.dedupe_key.split(":", 2)[-1]
        if run.trigger in ("schedule", "manual"):
            key = run.dedupe_key.split(":", 1)[1]
        if item_id is not None and await gradual.is_asked(session, rule, item_id):
            key = gradual.ASKED
        if run.dedupe_key.startswith("refresh:"):
            key = gradual.REFRESH
        if (
            run.definition_revision is not None
            and run.definition_revision != rule.definition_revision
        ):
            continue
        await enqueue_run(
            session,
            rule,
            run.trigger,
            item_id=item_id,
            page_id=page_id,
            key=key,
        )
    await session.flush()
    return recovered


# --- Dry run --------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


async def _reserve_preview(rule: AutomationRule, caller: Principal, *, saved: bool) -> int | None:
    """Count one dry run against its limits, all of them or none; the seconds to wait when
    one is reached.

    A saved rule counts per rule, an unsaved one per caller (its id is new every time), and
    both per workspace; real runs have their own limits (:func:`_rate_limited`). In a
    transaction of its own, like the daily budget of model calls: concurrent dry runs each
    take their own place.
    """
    now = _now()
    hour, minute = timedelta(hours=1), timedelta(minutes=1)
    first = (
        (f"rule:{rule.id}", hour, limits.AUTOMATION_PREVIEWS_PER_RULE_PER_HOUR)
        if saved
        else (
            f"caller:{rule.workspace_id}:{caller.user_id}",
            hour,
            limits.AUTOMATION_PREVIEWS_PER_CALLER_PER_HOUR,
        )
    )
    workspace = (
        f"workspace:{rule.workspace_id}",
        minute,
        limits.AUTOMATION_PREVIEWS_PER_WORKSPACE_PER_MINUTE,
    )
    async with SessionLocal() as session:
        for key, window, limit in (first, workspace):
            start = datetime.fromtimestamp(
                now.timestamp() // window.total_seconds() * window.total_seconds(), UTC
            )
            counted = insert(AutomationPreviewCount).values(key=key, window_start=start, calls=1)
            reserved = await session.scalar(
                counted.on_conflict_do_update(
                    index_elements=["key", "window_start"],
                    set_={"calls": AutomationPreviewCount.calls + 1},
                    where=AutomationPreviewCount.calls < limit,
                ).returning(AutomationPreviewCount.calls)
            )
            if reserved is None:
                await session.rollback()
                return max(1, round((start + window - now).total_seconds()))
            # The windows before this one are of no use any more.
            await session.execute(
                delete(AutomationPreviewCount).where(
                    AutomationPreviewCount.key == key, AutomationPreviewCount.window_start < start
                )
            )
        await session.commit()
    return None


async def dry_run(
    session: AsyncSession,
    rule: AutomationRule,
    caller: Principal,
    item_id: uuid.UUID | None,
    *,
    saved: bool = True,
) -> AutomationDryRun:
    """What the rule would do now, on an item for item rules; nothing is saved.

    Counts against the limits of dry runs (429 ``automation_rule.rate_limited``).
    """
    principal, code, reason = await owner_access(session, rule)
    if principal is None:
        raise ApiError(409, f"automation_rule.{code}", reason)
    workspace = await session.get(Workspace, rule.workspace_id)
    assert workspace is not None
    definition = definition_of(rule)
    action = definition.action.type
    ready = await model_ready(session, workspace)
    if action in MODEL_ACTIONS and not ready:
        raise ApiError(
            409,
            "automation_rule.waiting_for_model",
            "This rule needs a model and none is configured for automations",
        )
    wait = await _reserve_preview(rule, caller, saved=saved)
    if wait is not None:
        raise ApiError(
            429,
            "automation_rule.rate_limited",
            "Too many dry runs in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    ctx = await _context(session, rule, principal, workspace, ready=ready, dry_run=True)
    ctx.caller = caller
    ctx.row_actor = caller.user_id
    if action in ITEM_ACTIONS:
        if item_id is None:
            raise ApiError(
                422, "automation_rule.item_required", "Choose an item to try the rule on"
            )
        # The caller sees the result: they must be able to read the item themselves.
        try:
            item = await get_readable(session, caller, item_id)
        except ItemNotFound:
            raise ApiError(404, "memory_item.not_found", "Item not found") from None
        if not matches(rule, definition.conditions, item):
            ctx.skip("conditions")
        elif (why := actions.precondition(definition, item)) is not None:
            ctx.skip(why)
        else:
            await _run_dry(ctx, [item])
    else:
        await _run_dry(ctx, None)
    preview: dict[str, Any] = ctx.preview
    status = "would_write" if ctx.written else ("skipped" if ctx.skipped else "nothing_to_do")
    await session.rollback()
    return AutomationDryRun(
        action=action,
        status=status,
        skipped=dict(ctx.skipped),
        summary=preview.get("summary"),
        facts=[
            AutomationDryRunFact(statement=text, evidence_ids=ids)
            for text, ids in preview.get("facts", [])
        ],
        labels=preview.get("labels", []),
        recipient_ids=preview.get("recipient_ids", []),
        unchanged=not ctx.written and ctx.skipped.get("unchanged", 0) > 0,
        connection_inputs=preview.get("connection_inputs"),
        webhook_payload=preview.get("webhook_payload"),
        statements=[
            AutomationDryRunStatement(text=text, source_ids=ids)
            for text, ids in preview.get("statements", [])
        ],
        model_calls=ctx.model_calls,
        rows=preview.get("rows", []),
    )


async def _run_dry(ctx: RunContext, items: list[MemoryItem] | None) -> None:
    try:
        await _act(ctx, items, batch=False)
    except BudgetExhausted:
        ctx.skip("budget")
    except llm.ProviderError as exc:
        logger.warning("Model provider failed for rule %s: %s", ctx.rule.id, exc)
        raise ApiError(502, "automation_rule.provider_error", PROVIDER_FAILED) from None
    except ActionFailed as exc:
        raise ApiError(409, "automation_rule.action_failed", str(exc)) from None
