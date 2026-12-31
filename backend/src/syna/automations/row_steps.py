"""Database-authored automation steps. Mutations use the ordinary row services."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import exists, inspect, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.automations import actions, engine, origin, webhooks
from syna.automations.database_rules import _notify
from syna.automations.models import AutomationRowChange, AutomationRowDeadline, AutomationRule
from syna.automations.schemas import RowValue, RuleDefinition
from syna.databases import formula, query, rows, status_rules
from syna.databases.access import DatabaseAccess, Reader, RowAccess, get_database, get_row
from syna.databases.models import DatabaseRow
from syna.databases.properties import (
    AUTOMATIC,
    REFERENCE_TYPES,
    STORED,
    Property,
    Schema,
    clean_value,
    is_empty,
    parse_text,
    render,
)
from syna.databases.properties import PropertyType as T
from syna.errors import ApiError
from syna.memory.access import as_read, readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import dependencies, document
from syna.pages import service as pages
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.workspaces.models import WorkspaceMember
from syna.workspaces.settings import get_settings

WRITABLE = (STORED - REFERENCE_TYPES) | {T.TITLE}
# What a webhook step may send of a row: plain values, never people or references.
WEBHOOK_PROPERTIES = WRITABLE - {T.PERSON}
MODEL_WRITABLE = WRITABLE - {T.PERSON}
PREVIEW_ROWS = 10
DATE_BATCH = 50


def invalid() -> ApiError:
    return ApiError(
        422, "automation_rule.database_scope", "The database or its properties changed."
    )


def _property(schema: Schema, key: str, types: set[T] | frozenset[T]) -> Property:
    prop = schema.get(key)
    if prop is None or prop.type not in types:
        raise invalid()
    return prop


def _check_values(assignments: list[RowValue], source: Schema, target: Schema) -> None:
    if len({assignment.property for assignment in assignments}) != len(assignments):
        raise invalid()
    for assignment in assignments:
        prop = _property(target, assignment.property, WRITABLE)
        match assignment.source:
            case "value":
                clean_value(prop, assignment.value)
            case "today":
                _property(target, prop.id, {T.DATE})
            case "actor" | "creator":
                _property(target, prop.id, {T.PERSON})
            case "property":
                _property(source, str(assignment.value), WRITABLE)
            case "formula":
                if not isinstance(assignment.value, str) or len(assignment.value) > 1000:
                    raise invalid()
                try:
                    expression = formula.parse(assignment.value)
                except formula.FormulaError:
                    raise invalid() from None
                for name in formula.references(expression):
                    prop = source.by_name(name)
                    if prop is None or prop.type not in WRITABLE:
                        raise invalid()


async def validate_steps(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    definition: RuleDefinition,
) -> None:
    from syna.automations import service

    action, trigger = definition.action, definition.trigger
    assert action.type == "database_action"
    schema = Schema(database.database.properties)
    if trigger.type == "property_changed":
        prop = _property(schema, trigger.property, WRITABLE)
        for value in (trigger.from_value, trigger.to):
            if value is not None and clean_value(prop, value) != value:
                raise invalid()
    elif trigger.type in ("date_reached", "button_clicked"):
        _property(
            schema, trigger.property, {T.DATE if trigger.type == "date_reached" else T.BUTTON}
        )
    if action.filter:
        tree = query.clean_filter(action.filter, schema)
        query.refuse_this_page(tree)
        # Conditions must be evaluable from the row itself, with the same operators as a view.
        for leaf in query._leaves(tree):
            prop = schema.require(leaf["property"])
            if prop.type not in WRITABLE | AUTOMATIC:
                raise invalid()
    for step in action.steps:
        match step.type:
            case "set_properties":
                _check_values(step.values, schema, schema)
            case "create_row":
                target = await get_database(
                    session, principal, step.target_database_id, Role.EDITOR
                )
                target_schema = Schema(target.database.properties)
                relation = _property(target_schema, step.relation_property, {T.RELATION})
                if (
                    target.id == database.id
                    or target.page.workspace_id != database.page.workspace_id
                    or str(relation.config.get("database_id")) != str(database.id)
                    or relation.config.get("two_way")
                ):
                    raise invalid()
                if not await _placement_fits(
                    session, principal, database.page, target, target.page.level_rank
                ):
                    raise ApiError(
                        422,
                        "automation_rule.destination_audience",
                        "Some destination readers cannot read the source database.",
                    )
                _check_values(step.values, schema, target_schema)
            case "notify":
                if step.recipient_property:
                    _property(schema, step.recipient_property, {T.PERSON})
                if step.conversation_id:
                    await service._check_channel(
                        session,
                        principal,
                        database.page.workspace_id,
                        database.page.project_id,
                        definition.model_copy(update={"action": step}),
                    )
                if step.user_ids:
                    members = await session.scalars(
                        select(WorkspaceMember.user_id).where(
                            WorkspaceMember.workspace_id == database.page.workspace_id,
                            WorkspaceMember.user_id.in_(step.user_ids),
                        )
                    )
                    if set(members) != set(step.user_ids):
                        raise invalid()
            case "fill_property":
                _property(schema, step.property, MODEL_WRITABLE)
            case "connection_action":
                await service._check_connection(
                    session,
                    principal,
                    database.page.workspace_id,
                    database.page.project_id,
                    definition.model_copy(update={"action": step}),
                )
                for key in step.property_inputs.values():
                    _property(schema, key, WRITABLE - {T.PERSON})
            case "webhook":
                await webhooks.check_rule(
                    session,
                    principal,
                    database.page.workspace_id,
                    {database.page.project_id},
                    step,
                    min_level_rank=definition.conditions.min_level_rank,
                )
                for key in step.properties:
                    _property(schema, key, WEBHOOK_PROPERTIES)


def calendar_day(start: str, zone: ZoneInfo) -> date:
    if len(start) == 10:
        return date.fromisoformat(start)
    return datetime.fromisoformat(start).astimezone(zone).date()


def _date_matches(trigger, start: str, now: datetime, since: datetime | None = None) -> bool:
    from syna.automations.triggers import DATE_INTERVAL

    zone = now.tzinfo
    shift = timedelta(days=trigger.offset_days)
    due_day = calendar_day(start, zone) + shift
    moment = now.astimezone(UTC)
    if trigger.overdue:
        overdue_at = datetime.combine(due_day + timedelta(days=1), time.min, zone)
        return moment >= overdue_at.astimezone(UTC)
    if len(start) == 10:
        due = datetime.combine(due_day, time.min, zone)
    else:
        local = datetime.fromisoformat(start).astimezone(zone)
        due = local.replace(year=due_day.year, month=due_day.month, day=due_day.day)
    due = due.astimezone(UTC)
    first = (since or moment - DATE_INTERVAL).astimezone(UTC)
    return due <= moment and (now.date() == due_day or due >= first)


def _evaluate(
    assignments: list[RowValue],
    ctx: actions.RunContext,
    row: RowAccess,
    source: Schema,
    target: Schema,
    now: datetime,
    current: dict[str, Any],
) -> dict[str, Any]:
    result = {}
    for assignment in assignments:
        prop = target.require(assignment.property)
        value = assignment.value
        match assignment.source:
            case "today":
                value = {"start": now.date().isoformat()}
            case "actor" | "creator":
                person = ctx.row_actor if assignment.source == "actor" else row.page.created_by_id
                if person is None:
                    ctx.skip("no_access")
                    continue
                value = [str(person)]
            case "property":
                value = current.get(str(value))
            case "formula":
                expression = formula.parse(value)
                inputs = {
                    key: current.get(source.by_name(key).id)
                    for key in formula.references(expression)
                }
                value = formula.evaluate(expression, inputs, now=now)
                if isinstance(value, datetime):
                    value = {"start": value.isoformat()}
        result[prop.id] = clean_value(prop, value)
    return result


async def _record(
    ctx: actions.RunContext,
    row: RowAccess,
    database: DatabaseAccess,
    *,
    previous: dict[str, Any],
    proposed: dict[str, Any],
    state: str,
    source_id: uuid.UUID | None = None,
) -> None:
    assert row.row is not None
    await ctx.session.refresh(row.page, ["updated_at"])
    ctx.session.add(
        AutomationRowChange(
            row_id=row.id,
            rule_id=ctx.rule.id,
            owner_id=ctx.principal.user_id,
            source_id=source_id,
            row_version=row.row.version,
            page_updated_at=row.page.updated_at,
            schema_version=database.database.schema_version,
            previous=previous,
            proposed=proposed,
            created_row=source_id is not None,
            state=state,
        )
    )
    await events.emit(
        ctx.session,
        "database_row.automate",
        workspace_id=ctx.workspace.id,
        target_type="database_row",
        target_id=row.id,
        actor_user_id=ctx.principal.user_id,
        metadata={"run_id": ctx.run_id},
    )


async def _placement_fits(
    session: AsyncSession, principal: Principal, source: Page, target: DatabaseAccess, level: int
) -> bool:
    from syna.ask.provenance import Place, Provenance, check_target

    placement = Place(target.page.workspace_id, target.page.project_id, level)
    provenance = Provenance()
    provenance.add(source)
    if await check_target(session, principal, provenance, placement):
        return False
    try:
        await dependencies.check(session, principal, [source.id], placement)
    except ApiError:
        return False
    return True


async def _copy_fits(
    ctx: actions.RunContext, source: Page, target: DatabaseAccess, level: int
) -> bool:
    from syna.automations.row_history import published

    return await _placement_fits(
        ctx.session, ctx.principal, source, target, level
    ) and not await published(ctx.session, target.page)


async def _fill(
    ctx: actions.RunContext,
    row: RowAccess,
    item: MemoryItem,
    prop: Property,
    instruction: str,
    schema: Schema,
    current: dict[str, Any],
) -> tuple[Any, bool]:
    if not ctx.within_ceiling(item.level_rank):
        ctx.skip("confidentiality")
        return None, False
    allowed = [option["name"] for option in prop.options]
    state = await ctx.session.scalar(select(Page.state).where(Page.id == row.id))
    doc = document.load(state)
    document.blank_living_blocks(doc)
    body, _ = document.derive(doc)
    cells = [
        f"{cell.name}: {render(cell, current[cell.id])}"
        for cell in schema.active
        if cell.type in MODEL_WRITABLE - {T.TITLE}
        and cell.id in current
        and not is_empty(current[cell.id])
    ]
    result = await actions.ask(
        ctx,
        feature="automation.fill_property",
        task=(
            f"Fill the property {prop.name!r} ({prop.type.value}). {instruction}\n"
            f"Allowed options, if any: {allowed!r}. Return a single value as text. "
            "For multiple options, give their names separated by commas."
        ),
        sources=[
            actions.Source(
                item.id, current["title"], "\n".join([*cells, body]), row.page.level_rank
            )
        ],
        schema=actions._object({"value": {"type": "string"}}),
    )
    data = result.get("value") if result else None
    if not isinstance(data, str) or not data.strip():
        ctx.skip("rejected_output")
        return None, False
    value, valid = parse_text(prop, data)
    if not valid:
        ctx.skip("rejected_output")
    return value, valid


async def _apply(
    ctx: actions.RunContext,
    database: DatabaseAccess,
    row: RowAccess,
    item: MemoryItem,
    now: datetime,
    preview: dict[str, Any],
) -> None:
    from syna.automations.row_history import published

    action = ctx.definition.action
    schema = Schema(database.database.properties)
    session = ctx.session
    assert row.row is not None
    current = row.row.values | {"title": row.page.title}
    pending = []
    for index, step in enumerate(action.steps):
        owner, _, _ = await engine.owner_access(session, ctx.rule)
        if owner is None:
            ctx.skip("no_access")
            return
        ctx.principal = owner
        try:
            row = await get_row(session, owner, row.id, Role.EDITOR)
        except ApiError:
            ctx.skip("no_access")
            return
        if row.row is None or row.database_id != database.id:
            ctx.skip("no_access")
            return
        written_before = ctx.written
        try:
            if step.type == "set_properties":
                if await published(session, row.page):
                    ctx.skip("confidentiality")
                    continue
                new = _evaluate(step.values, ctx, row, schema, schema, now, current)
                changes = {
                    key: value
                    for key, value in new.items()
                    if current.get(key) != value
                    and not (is_empty(current.get(key)) and is_empty(value))
                }
                if not changes:
                    ctx.skip("unchanged")
                    continue
                if ctx.dry_run:
                    await rows.check_references(
                        session,
                        ctx.principal,
                        ctx.workspace.id,
                        schema,
                        changes,
                        project_id=database.page.project_id,
                    )
                    await rows.check_moves(session, ctx.principal, row, schema, current | changes)
                    preview["values"].update(changes)
                else:
                    before = dict(row.row.values)
                    await rows.update_row(
                        session,
                        ctx.principal,
                        row,
                        values=changes,
                        base_version=row.row.version,
                        base_schema_version=database.database.schema_version,
                    )
                    # What the rules of a status wrote with it goes back with it too: and not
                    # what this run changed here since ``current`` was read, as with a copy.
                    after = row.row.values
                    written = {
                        key: after.get(key)
                        for key in (before.keys() | after.keys()) - changes.keys()
                        if after.get(key) != before.get(key)
                    }
                    await _record(
                        ctx,
                        row,
                        database,
                        previous={key: current.get(key) for key in changes}
                        | {key: before.get(key) for key in written},
                        proposed=changes | written,
                        state="applied",
                    )
                    changes |= written
                current.update(changes)
                ctx.written += 1
            elif step.type in ("duplicate_row", "create_row"):
                destination = (
                    database.id if step.type == "duplicate_row" else step.target_database_id
                )
                target = await get_database(session, ctx.principal, destination, Role.EDITOR)
                level = (
                    row.page.level_rank if step.type == "duplicate_row" else target.page.level_rank
                )
                if not await _copy_fits(ctx, row.page, target, level):
                    ctx.skip("confidentiality")
                    continue
                values = {}
                if step.type == "create_row":
                    target_schema = Schema(target.database.properties)
                    values = _evaluate(step.values, ctx, row, schema, target_schema, now, current)
                    await rows.check_references(
                        session,
                        ctx.principal,
                        ctx.workspace.id,
                        target_schema,
                        values,
                        project_id=target.page.project_id,
                    )
                    values[step.relation_property] = [str(row.id)]
                if not ctx.dry_run:
                    if step.type == "duplicate_row":
                        created = await rows.duplicate_row(session, ctx.principal, row, target)
                    else:
                        created = await rows.create_row(
                            session,
                            ctx.principal,
                            target,
                            title=values.pop("title", current["title"]),
                            values=values,
                            level_rank=level,
                        )
                        await dependencies.inherit(session, row.page, created)
                    added = await get_row(session, ctx.principal, created, Role.EDITOR)
                    await _record(
                        ctx,
                        added,
                        target,
                        previous={},
                        proposed={},
                        state="applied",
                        source_id=row.id,
                    )
                ctx.written += 1
            elif step.type == "notify":
                recipients = set(step.user_ids)
                if step.recipient_property:
                    recipients.update(
                        uuid.UUID(key) for key in (current.get(step.recipient_property) or [])
                    )
                if not recipients and step.conversation_id is None:
                    ctx.skip("no_access")
                    continue
                await _notify(
                    ctx, row.page, item, sorted(recipients), channel_id=step.conversation_id
                )
            elif step.type == "fill_property":
                if not ctx.model_ready:
                    ctx.skip("waiting_for_model")
                    continue
                if await published(session, row.page):
                    ctx.skip("confidentiality")
                    continue
                original_version = row.row.version
                original_timestamp = row.page.updated_at
                value, valid = await _fill(
                    ctx, row, item, schema.require(step.property), step.instruction, schema, current
                )
                if not valid:
                    continue
                prior_value = current.get(step.property)
                if value == prior_value:
                    ctx.skip("unchanged")
                    continue
                if ctx.dry_run:
                    preview["values"][step.property] = value
                else:
                    # A candidate is staged until an editor confirms it.
                    if await actions.current_levels(ctx, [item.id]) is None:
                        ctx.skip("no_access")
                        continue
                    await rows.lock_row_snapshot(session, row.id)
                    row = await get_row(session, ctx.principal, row.id, Role.EDITOR)
                    if (
                        row.row.version != original_version
                        or row.page.updated_at != original_timestamp
                    ):
                        raise actions.SourcesChanged()
                    pending.append((step.property, value))
                    continue
                ctx.written += 1
            elif step.type == "webhook":
                await webhooks.send_for(
                    ctx,
                    item,
                    step=step,
                    index=index,
                    row=_webhook_row(database, row, schema, current, step.properties),
                    # The page's own text: its mirror also holds every value of the row.
                    body=await session.scalar(select(Page.content_text).where(Page.id == row.id))
                    or "",
                    preview=preview,
                )
            else:
                property_inputs = {
                    key: render(
                        schema.require(prop),
                        current.get(prop),
                    )
                    for key, prop in step.property_inputs.items()
                }
                await actions.connection_action(
                    ctx,
                    item,
                    row_action=step,
                    row_inputs=property_inputs,
                    step=index,
                )
        except (ApiError, formula.FormulaError) as exc:
            # The transaction rolls back if a write or its validation fails.
            reason = "A row action could not be applied."
            if getattr(exc, "code", None) in status_rules.REFUSALS:
                # Who reads the runs may not read the row: not where it stands or what it lacks.
                reason = f"The rules of {exc.params['property']} do not allow this change."
            raise actions.ActionFailed(reason) from exc
        if ctx.dry_run and ctx.written > written_before:
            preview["actions"].append(step.type)
    for prop, value in pending:
        await _record(
            ctx,
            row,
            database,
            previous={prop: current.get(prop)},
            proposed={prop: value},
            state="pending",
        )
    if pending:
        ctx.written += len(pending)
        await rows.announce_automation_change(session, row.id)


async def webhook_row_now(
    session: AsyncSession, owner: Principal, row_id: uuid.UUID, properties: list[str]
) -> tuple[dict[str, Any], str, Page] | None:
    """The row's part of a webhook request, its own text and its page, as they are now and
    read with the owner's access; None when the row or a chosen property is gone or out of
    their reach."""
    try:
        row = await get_row(session, owner, row_id)
        database = await get_database(session, owner, row.database_id)
        if row.row is None:
            return None
        current = row.row.values | {"title": row.page.title}
        part = _webhook_row(
            database, row, Schema(database.database.properties), current, properties
        )
    except (ApiError, HTTPException):
        return None
    body = await session.scalar(select(Page.content_text).where(Page.id == row.id))
    return part, body or "", row.page


def _webhook_row(
    database: DatabaseAccess,
    row: RowAccess,
    schema: Schema,
    current: dict[str, Any],
    properties: list[str],
) -> dict[str, Any]:
    """The row's ids and the chosen properties as plain text."""
    chosen = []
    for key in properties:
        prop = schema.get(key)
        if prop is None or prop.type not in WEBHOOK_PROPERTIES:
            raise invalid()
        value = row.page.title if prop.type is T.TITLE else current.get(prop.id)
        chosen.append(
            {
                "id": prop.id,
                "name": prop.name,
                "type": prop.type.value,
                "value": render(prop, value),
            }
        )
    return {"id": str(row.id), "database_id": str(database.id), "properties": chosen}


@dataclass
class StepRow:
    row: RowAccess
    item: MemoryItem
    deadline: str | None
    outbound_deadline: str | None


@dataclass
class PreparedSteps:
    database: DatabaseAccess
    now: datetime
    rows: list[StepRow]


async def prepare_steps(ctx: actions.RunContext, row_id: uuid.UUID | None) -> PreparedSteps | None:
    from syna.automations import triggers
    from syna.automations.database_rules import validate

    action, trigger = ctx.definition.action, ctx.definition.trigger
    assert action.type == "database_action"
    session = ctx.session
    if (
        trigger.type == "button_clicked"
        and not ctx.dry_run
        and (row_id is None or not ctx.row_event)
    ):
        ctx.skip("no_access")
        return None
    projects = {ctx.rule.project_id}
    target_ids = {step.target_database_id for step in action.steps if step.type == "create_row"}
    for key in target_ids:
        found = await pages.find_page(session, ctx.principal, key)
        if found is not None and found.page.workspace_id == ctx.workspace.id:
            projects.add(found.page.project_id)
    await pages.lock_tree(session, *projects)
    if not ctx.dry_run:
        # Keep the definition stable while allowing a connection receipt to
        # reference the rule from its separate transaction.
        revision = ctx.rule.definition_revision
        locked = await session.get(
            AutomationRule,
            ctx.rule.id,
            with_for_update={"key_share": True},
            populate_existing=True,
        )
        if (
            locked is None
            or not locked.enabled
            or locked.paused_at is not None
            or locked.definition_revision != revision
        ):
            ctx.skip("no_access")
            return None
        owner, code, reason = await engine.owner_access(session, locked)
        if owner is None:
            await engine.pause(session, locked, code, reason)
            ctx.skip("no_access")
            return None
        ctx.principal = owner
    try:
        database = await get_database(session, ctx.principal, action.database_id, Role.EDITOR)
    except ApiError:
        if not ctx.dry_run:
            await engine.pause(
                session,
                ctx.rule,
                engine.PAUSE_OWNER,
                "The owner of this rule can no longer edit its database.",
                database_id=str(action.database_id),
            )
        ctx.skip("no_access")
        return None
    try:
        await validate(
            session, ctx.principal, ctx.workspace.id, ctx.rule.project_id, ctx.definition
        )
    except ApiError:
        raise actions.ActionFailed(
            "A database, property or action used by the rule is unavailable."
        ) from None
    zone = ZoneInfo(get_settings(ctx.workspace).time_zone)
    now = (ctx.row_window or datetime.now(UTC)).astimezone(zone)
    spec = query.QuerySpec(filter=action.filter)
    plan = await query.plan(session, ctx.principal, database, spec, now=now)
    ids = plan.matching.with_only_columns(Page.id)
    if row_id is not None:
        ids = ids.where(Page.id == row_id)
    if ctx.caller:
        for key in (database.id, *target_ids):
            if (
                found := await pages.find_page(session, ctx.caller, key)
            ) is None or found.page.trashed_at:
                ctx.skip("no_access")
                return None
        caller = await query.plan(session, ctx.caller, database, query.QuerySpec(), now=now)
        ids = ids.where(Page.id.in_(caller.matching.with_only_columns(Page.id)))
    date_batch = trigger.type == "date_reached" and not ctx.dry_run
    if date_batch:
        # Only rows the owner can read may use a place in the scan.
        reader = Reader(ctx.principal)
        candidates = (
            select(Page.id)
            .where(
                Page.project_id == database.page.project_id,
                Page.parent_id == database.id,
                text("kind = 'row' AND trashed_at IS NULL"),
                reader.page_visible(Page.id, Page.project_id, Page.level_rank, Page.audience_id),
            )
            .order_by(Page.id)
            .limit(DATE_BATCH + 1)
        )
        if ctx.row_cursor is not None:
            candidates = candidates.where(Page.id > ctx.row_cursor)
        keys = list(await session.scalars(candidates))
        if len(keys) > DATE_BATCH:
            keys.pop()
            ctx.next_row_cursor = keys[-1]
        ids = ids.where(
            Page.id.in_(keys),
            Page.created_at <= now,
            DatabaseRow.values[trigger.property]["start"].astext.is_not(None),
        ).order_by(Page.id)
    else:
        ids = ids.order_by(Page.updated_at.desc(), Page.id)
        if ctx.dry_run:
            ids = ids.limit(PREVIEW_ROWS)
    if row_id and len(ctx.row_chain) >= origin.MAX_ROW_CHAIN:
        if await session.scalar(ids) is not None:
            ctx.skip("chain_limit")
        return None
    found_rows = list(await session.scalars(ids))
    selected = []
    for key in found_rows:
        try:
            row = await get_row(session, ctx.principal, key, Role.EDITOR)
        except ApiError:
            if not date_batch:
                ctx.skip("no_access")
            continue
        if row.row is None or row.database_id != database.id:
            continue
        if trigger.type == "property_changed" and not ctx.row_event:
            value = (
                row.page.title
                if trigger.property == "title"
                else row.row.values.get(trigger.property)
            )
            if trigger.match_empty_to:
                if not is_empty(value):
                    continue
            elif trigger.to is not None and value != trigger.to:
                continue
        deadline = outbound_deadline = None
        if trigger.type == "date_reached":
            raw = row.row.values.get(trigger.property)
            start = raw.get("start") if isinstance(raw, dict) else None
            if not start or not _date_matches(trigger, start, now, ctx.row_window_start):
                continue
            deadline = f"{triggers.row_rule_signature(ctx.rule)}:{start}"
            outbound_deadline = (
                f"{trigger.property}:{trigger.offset_days}:{trigger.overdue}:{start}"
            )
        item = await session.scalar(
            readable_items(ctx.principal, workspace_id=ctx.workspace.id).where(
                MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(row.id)
            )
        )
        if item is not None:
            await as_read(ctx.session, ctx.principal, [item])
        if item is None or not engine.matches(ctx.rule, ctx.definition.conditions, item):
            continue
        if (
            ctx.caller
            and await session.scalar(
                readable_items(ctx.caller, workspace_id=ctx.workspace.id)
                .where(MemoryItem.id == item.id)
                .with_only_columns(MemoryItem.id)
            )
            is None
        ):
            continue
        if deadline and not ctx.dry_run:
            receipt = {"rule_id": ctx.rule.id, "row_id": row.id, "occurrence": deadline}
            if await session.scalar(
                select(
                    exists().where(
                        AutomationRowDeadline.rule_id == receipt["rule_id"],
                        AutomationRowDeadline.row_id == receipt["row_id"],
                        AutomationRowDeadline.occurrence == receipt["occurrence"],
                    )
                )
            ):
                continue
        selected.append(StepRow(row, item, deadline, outbound_deadline))
    return PreparedSteps(database, now, selected)


async def execute_steps(ctx: actions.RunContext, row_id: uuid.UUID | None) -> None:
    prepared = await prepare_steps(ctx, row_id)
    if prepared is not None:
        await apply_steps(ctx, prepared)


async def apply_steps(ctx: actions.RunContext, prepared: PreparedSteps) -> None:
    session = ctx.session
    database, now = prepared.database, prepared.now
    chain = (*ctx.row_chain, ctx.rule.id)
    for selected in prepared.rows:
        row, item = selected.row, selected.item
        ctx.inputs.add(item.id)
        read_before = ctx.read
        preview = {"row_id": row.id, "title": row.page.title, "values": {}, "actions": []}
        with origin.row_writes(chain, ctx.row_actor):
            before = ctx.written
            if selected.deadline and not ctx.dry_run:
                # Roll back partial row writes on a skip. A completed external call
                # keeps its own receipt and will be recognized on the next attempt.
                receipt = {
                    "rule_id": ctx.rule.id,
                    "row_id": row.id,
                    "occurrence": selected.deadline,
                }
                skips_before = ctx.skipped - ctx.nonblocking_skips
                ctx.row_deadline = selected.outbound_deadline
                try:
                    async with session.begin_nested() as work:
                        await _apply(ctx, database, row, item, now, preview)
                        complete = not (
                            (ctx.skipped - ctx.nonblocking_skips - skips_before).keys()
                            - {"unchanged", "duplicate"}
                        )
                        if complete:
                            await session.execute(insert(AutomationRowDeadline).values(**receipt))
                        else:
                            await work.rollback()
                except actions.BudgetExhausted:
                    ctx.written = before
                    raise
                finally:
                    ctx.row_deadline = None
                if not complete:
                    ctx.written = before
                    # A rolled-back duplicate can expire the database's row number counter.
                    if inspect(database.database).expired:
                        await session.refresh(database.database)
            else:
                await _apply(ctx, database, row, item, now, preview)
            ctx.read = read_before + 1
            if ctx.dry_run and ctx.written > before:
                ctx.preview.setdefault("rows", []).append(preview)
