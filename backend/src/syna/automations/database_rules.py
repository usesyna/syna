"""Resolve preset rules against current database rows with the rule owner's access."""

import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.automations import actions, engine
from syna.automations.models import AutomationMeetingTask, AutomationOnboardingProject
from syna.automations.schemas import RuleDefinition, RuleRowScope, RuleTrigger
from syna.databases import rows
from syna.databases.access import DatabaseAccess, get_database
from syna.databases.invited import invited_among
from syna.databases.models import DatabaseRow
from syna.databases.properties import PropertyType, Schema
from syna.errors import ApiError
from syna.memory.access import as_read, readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.notifications import registry
from syna.pages import document
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, Role
from syna.workspaces import service as workspaces
from syna.workspaces.models import FactReviewMode, ProjectVisibility
from syna.workspaces.settings import get_settings


async def validate(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    definition: RuleDefinition,
) -> DatabaseAccess:
    action = definition.action
    bound = action.rows if action.type == "digest" else action
    database = await get_database(session, principal, bound.database_id, Role.EDITOR)
    schema = Schema(database.database.properties)
    valid = database.page.workspace_id == workspace_id and database.page.project_id == project_id
    if action.type == "digest":
        valid &= action.target == "page" and not action.per_project
    elif action.operation == "notify":
        prop = schema.get(action.recipient_property)
        valid &= prop is not None and prop.type is PropertyType.PERSON
    if action.type == "database_action" and action.date_property:
        prop = schema.get(action.date_property)
        valid &= prop is not None and prop.type is PropertyType.DATE
    if action.type == "database_action" and action.template_id is not None:
        await rows.get_template(session, database, action.template_id)
    if action.type == "database_action" and action.values:
        await rows.check_references(
            session,
            principal,
            workspace_id,
            schema,
            rows.clean_input(schema, action.values)[0],
            project_id=database.page.project_id,
        )
    if action.type == "database_action" and action.operation == "steps":
        from syna.automations.row_steps import validate_steps

        await validate_steps(session, principal, database, definition)
    elif definition.trigger.type == "property_changed":
        prop = schema.get(definition.trigger.property)
        valid &= prop is not None and prop.type in (PropertyType.STATUS, PropertyType.SELECT)
    for condition in bound.filters:
        prop = schema.get(condition.property)
        valid &= prop is not None and prop.type in (PropertyType.STATUS, PropertyType.SELECT)
    if not valid:
        raise ApiError(
            422, "automation_rule.database_scope", "The database or its properties changed."
        )
    return database


def matching_rows(
    principal: Principal,
    project_id: uuid.UUID,
    bound: RuleRowScope,
    *,
    trigger: RuleTrigger | None = None,
) -> Select:
    scope = permissions.access_scope(principal, project_id=project_id).subquery()
    query = (
        select(Page, DatabaseRow.values)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(
            Page.parent_id == bound.database_id,
            Page.kind == PageKind.ROW,
            Page.trashed_at.is_(None),
        )
    )
    for condition in bound.filters:
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        query = query.where(DatabaseRow.values[condition.property].astext.in_(values))
    if trigger and trigger.type == "property_changed" and trigger.to is not None:
        query = query.where(DatabaseRow.values[trigger.property].astext == trigger.to)
    return query


async def execute(ctx: actions.RunContext, row_id: uuid.UUID | None) -> None:
    action = ctx.definition.action
    assert action.type == "database_action"
    if action.operation == "steps":
        from syna.automations.row_steps import execute_steps

        await execute_steps(ctx, row_id)
        return
    if action.operation == "create_row":
        await _create_row(ctx)
        return
    # Row changes take this same lock before changing a property or the page tree.
    await pages.lock_tree(ctx.session, ctx.rule.project_id)
    database = await validate(
        ctx.session, ctx.principal, ctx.workspace.id, ctx.rule.project_id, ctx.definition
    )
    query = matching_rows(
        ctx.principal, ctx.rule.project_id, action, trigger=ctx.definition.trigger
    )
    if row_id is not None:
        query = query.where(Page.id == row_id)
    if ctx.caller:
        query = query.where(Page.id.in_(pages.visible_pages(ctx.caller).with_only_columns(Page.id)))
    zone = ZoneInfo(get_settings(ctx.workspace).time_zone)
    today = datetime.now(UTC).astimezone(zone).date()
    for page, values in await ctx.session.execute(query):
        if action.date_property:
            start = (values.get(action.date_property) or {}).get("start")
            if not start:
                continue
            day = (
                date.fromisoformat(start)
                if len(start) == 10
                else datetime.fromisoformat(start).astimezone(zone).date()
            )
            cutoff = today - timedelta(days=action.offset_days)
            if day > cutoff or (day < cutoff and action.operation != "create_tasks_from_actions"):
                continue
        item = await ctx.session.scalar(
            readable_items(ctx.principal, workspace_id=ctx.workspace.id).where(
                MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(page.id)
            )
        )
        if item is not None:
            await as_read(ctx.session, ctx.principal, [item])
        if item is None or not engine.matches(ctx.rule, ctx.definition.conditions, item):
            continue
        ctx.inputs.add(item.id)
        if action.operation == "notify":
            recipients = values.get(action.recipient_property) or []
            if recipients:
                await _notify(ctx, page, item, recipients)
        elif action.operation == "create_tasks_from_actions":
            await _create_tasks(ctx, database, page)
        elif action.operation == "create_onboarding_project":
            await _create_project(ctx, page)


async def _create_row(ctx: actions.RunContext) -> None:
    """The recurring row of a schedule, with today in the date property chosen."""
    action = ctx.definition.action
    assert action.type == "database_action"
    try:
        database = await validate(
            ctx.session, ctx.principal, ctx.workspace.id, ctx.rule.project_id, ctx.definition
        )
        ctx.read += 1
        if not ctx.dry_run:
            zone = ZoneInfo(get_settings(ctx.workspace).time_zone)
            today = datetime.now(UTC).astimezone(zone).date().isoformat()
            await rows.create_row(
                ctx.session,
                ctx.principal,
                database,
                title=action.title or "",
                values={
                    **action.values,
                    **({action.date_property: {"start": today}} if action.date_property else {}),
                },
                template_id=action.template_id,
            )
    except ApiError as error:
        raise actions.ActionFailed(
            "The database, its template or its date property is unavailable."
        ) from error
    ctx.written += 1


async def _notify(
    ctx: actions.RunContext,
    page: Page,
    item: MemoryItem,
    recipients: list[str | uuid.UUID],
    *,
    channel_id: uuid.UUID | None = None,
) -> None:
    people = [uuid.UUID(str(id)) for id in recipients]
    # Nobody to tell yet: who is invited reads nothing before they join.
    waiting = await invited_among(ctx.session, people)
    people = [person for person in people if person not in waiting]
    if not people and channel_id is None:
        return
    readers = await actions.notify(ctx, item, row=(page.id, people), row_channel=channel_id)
    if not ctx.dry_run and readers:
        notice = registry.Notice(
            kind="database_reminder",
            workspace_id=ctx.workspace.id,
            user_ids=readers,
            source=registry.Ref("page", page.id),
            target=registry.Ref("row_reminder", uuid.uuid5(ctx.run_id, str(page.id))),
        )
        await registry.publish(ctx.session, await registry.create(ctx.session, notice))


async def _create_tasks(ctx: actions.RunContext, database: DatabaseAccess, page: Page) -> None:
    ctx.read += 1
    source = document.load(await ctx.session.scalar(select(Page.state).where(Page.id == page.id)))
    document.blank_living_blocks(source)
    mapped = set(
        await ctx.session.scalars(
            select(AutomationMeetingTask.action_block_id).where(
                AutomationMeetingTask.meeting_row_id == page.id
            )
        )
    )
    for container in document.nodes(document.to_json(source)):
        if container["type"] != "blockContainer" or not container.get("content"):
            continue
        node = container["content"][0]
        if node["type"] != "checkListItem" or node.get("attrs", {}).get("checked"):
            continue
        block_id = container.get("attrs", {}).get("id")
        if not isinstance(block_id, str) or not block_id or block_id in mapped:
            continue
        inline = node.get("content", [])
        if not any(child["type"] == document.USER_MENTION for child in inline):
            continue
        title = "".join(child.get("text", "") for child in inline).strip()
        if not title:
            continue
        if not ctx.dry_run:
            task = await pages.create_page(
                ctx.session,
                ctx.principal,
                database.access,
                title=title[:200],
                kind=PageKind.DOC,
                icon=None,
                parent_id=page.id,
                level_rank=page.level_rank,
            )
            body = document.from_text(title)
            body["content"][0]["content"][0]["content"] = [node]
            doc = document.load(None)
            document.replace_content(doc, body)
            text, snapshot = document.derive(doc)
            await pages.store_content(
                ctx.session,
                task.id,
                state=doc.get_update(),
                text=text,
                snapshot=snapshot,
                editor_id=ctx.principal.user_id,
            )
            ctx.session.add(
                AutomationMeetingTask(
                    meeting_row_id=page.id, action_block_id=block_id, task_id=task.id
                )
            )
        mapped.add(block_id)
        ctx.written += 1


async def _create_project(ctx: actions.RunContext, page: Page) -> None:
    ctx.read += 1
    access = await permissions.get_workspace_access(ctx.session, ctx.principal, ctx.workspace.id)
    if access is None or not await permissions.is_allowed(
        ctx.session, access, permissions.Action.CREATE_PROJECTS
    ):
        ctx.skip("no_access")
        return
    if await ctx.session.scalar(
        select(AutomationOnboardingProject.id).where(
            AutomationOnboardingProject.deal_row_id == page.id
        )
    ):
        return
    if not ctx.dry_run:
        project = await workspaces.create_project(
            ctx.session,
            access,
            name="Onboarding",
            slug=None,
            visibility=ProjectVisibility.PRIVATE,
            default_level_rank=page.level_rank,
            fact_review_mode=FactReviewMode.QUEUE,
        )
        ctx.session.add(AutomationOnboardingProject(deal_row_id=page.id, project_id=project.id))
    ctx.written += 1
