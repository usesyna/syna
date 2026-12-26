"""Create and preview the same built-in database definitions."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.audit import router as audit
from syna.audit.models import AuditEvent
from syna.automations.models import AutomationRule
from syna.automations.schemas import RuleDefinition
from syna.databases import rows, service, views
from syna.databases.access import DatabaseAccess
from syna.databases.models import DatabaseViewLayout
from syna.databases.preset_catalog import PRESETS, DatabasePreset, Filter, Preset, Suggestion
from syna.databases.properties import TITLE_ID, Property
from syna.databases.properties import PropertyType as T
from syna.pages.models import Page
from syna.pages.template_catalog import BUILT_INS, Language
from syna.permissions import Principal, ProjectAccess
from syna.workspaces.models import Project, Role


async def _legacy_rule_audit(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    _include_deleted: bool = False,
):
    # Earlier preset creation events named only the project. The immutable entry
    # can be shown when its rule still identifies a database the reader can open.
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    readable = select(cast(Page.id, Text)).join(
        scope,
        permissions.content_visible(
            principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
        ),
    )
    database_id = func.coalesce(
        AutomationRule.action["database_id"].astext,
        AutomationRule.action["rows"]["database_id"].astext,
    )
    return or_(
        AuditEvent.action != "automation_rule.create",
        AuditEvent.details.has_key("database_id"),
        AuditEvent.details.has_key("action"),
        AuditEvent.target_id.in_(
            select(cast(AutomationRule.id, Text)).where(
                AutomationRule.workspace_id == workspace_id, database_id.in_(readable)
            )
        ),
    )


audit.restrict_to_readers("automation_rule", _legacy_rule_audit)


class CreateFromDatabasePreset(BaseModel):
    preset: DatabasePreset
    language: Language = "en"
    parent_id: uuid.UUID | None = None
    example_rows: bool = False


class PresetPropertyOut(BaseModel):
    key: str
    name: str
    type: T
    options: list[str]


class PresetViewOut(BaseModel):
    name: str
    layout: DatabaseViewLayout
    group: str | None
    date: str | None


class PresetExampleOut(BaseModel):
    title: str
    values: dict[str, str | int | float | list[str]]


class DatabasePresetOut(BaseModel):
    id: DatabasePreset
    name: str
    summary: str
    description: str
    properties: list[PresetPropertyOut]
    views: list[PresetViewOut]
    examples: list[PresetExampleOut]
    suggestions: list[str]


def _examples(preset: Preset, lang: int) -> list[PresetExampleOut]:
    today = datetime.now(UTC).date()
    columns = {column.key: column for column in preset.columns}
    examples = []
    for example in preset.examples:
        values: dict[str, Any] = {}
        for key, value in example.values.items():
            column = columns[key]
            if column.type is T.DATE:
                value = (today + timedelta(days=value)).isoformat()
            elif column.type is T.MULTI_SELECT:
                value = [column.options[index][lang] for index in value]
            elif column.options:
                value = column.options[value][lang]
            values[key] = value
        examples.append(PresetExampleOut(title=example.title[lang], values=values))
    return examples


def catalog(language: Language) -> list[DatabasePresetOut]:
    lang = int(language == "it")
    return [
        DatabasePresetOut(
            id=key,
            name=preset.name[lang],
            summary=preset.summary[lang],
            description=preset.description[lang],
            properties=[
                PresetPropertyOut(key="title", name=preset.title[lang], type=T.TITLE, options=[]),
                *(
                    PresetPropertyOut(
                        key=column.key,
                        name=column.name[lang],
                        type=column.type,
                        options=[option[lang] for option in column.options],
                    )
                    for column in preset.columns
                ),
            ],
            views=[
                PresetViewOut(
                    name=view.name[lang],
                    layout=view.layout,
                    group=view.group,
                    date=view.date,
                )
                for view in preset.views
            ],
            examples=_examples(preset, lang),
            suggestions=[suggestion.name[lang] for suggestion in preset.suggestions],
        )
        for key, preset in PRESETS.items()
    ]


def _filter(spec: Filter, properties: dict[str, Property]) -> dict[str, Any]:
    key, operator, value = spec
    prop = properties[key]
    if isinstance(value, list):
        value = [prop.options[option]["id"] for option in value]
    elif isinstance(value, int):
        value = prop.options[value]["id"]
    return {"property": prop.id, "operator": operator, "value": value}


def _automation(
    suggestion: Suggestion,
    lang: int,
    properties: dict[str, Property],
    found: DatabaseAccess,
) -> AutomationRule:
    trigger = suggestion.trigger.copy()
    if "property" in trigger:
        prop = properties[trigger["property"]]
        trigger["property"] = prop.id
        if "to" in trigger:
            trigger["to"] = prop.options[trigger["to"]]["id"]
    action = suggestion.action.copy()
    if "recipient_property" in action:
        action["recipient_property"] = properties[action["recipient_property"]].id
    action.update(
        type="database_action",
        database_id=str(found.id),
        operation=suggestion.action["type"],
        filters=[_filter(spec, properties) for spec in suggestion.filters],
    )
    if trigger["type"] == "date_reached":
        action.update(date_property=trigger["property"], offset_days=trigger["offset_days"])
        trigger = {"type": "schedule", "every": "daily"}
    if trigger["type"] == "schedule":
        trigger["time"] = "08:00"
    if action["operation"] == "digest":
        action = {
            "type": "digest",
            "rows": {"database_id": str(found.id), "filters": action["filters"]},
            "title": suggestion.name[lang],
        }
    definition = RuleDefinition.model_validate({"trigger": trigger, "action": action})
    return AutomationRule(
        workspace_id=found.page.workspace_id,
        project_id=found.page.project_id,
        name=suggestion.name[lang],
        enabled=False,
        trigger=definition.trigger.model_dump(
            mode="json", exclude_unset=definition.trigger.type == "property_changed"
        ),
        action=definition.action.model_dump(mode="json"),
        owner_id=found.access.user_id,
    )


async def create_from_database_preset(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    args: CreateFromDatabasePreset,
    *,
    automations: bool = True,
) -> DatabaseAccess:
    permissions.ensure_role(access, Role.EDITOR)
    preset = PRESETS[args.preset]
    lang = int(args.language == "it")
    found = await service.create_database(
        session,
        principal,
        access,
        title=preset.name[lang],
        description=preset.description[lang],
        parent_id=args.parent_id,
    )
    await service.update_property(session, principal, found, TITLE_ID, name=preset.title[lang])
    properties: dict[str, Property] = {}
    for column in preset.columns:
        config = column.config.copy()
        if column.options:
            palette = ("default", "blue", "yellow", "green", "purple")
            config["options"] = [
                {
                    "name": label[lang],
                    "color": palette[index],
                    **({"group": column.groups[index]} if column.groups else {}),
                }
                for index, label in enumerate(column.options)
            ]
        if column.type is T.RELATION:
            config["database_id"] = str(found.id)
        if column.type is T.UNIQUE_ID:
            slug = await session.scalar(select(Project.slug).where(Project.id == access.project_id))
            if slug is not None:
                config["prefix"] = slug.replace("-", "")[:10].upper() or config["prefix"]
        properties[column.key] = await service.add_property(
            session,
            principal,
            found,
            name=column.name[lang],
            type=column.type,
            config=config,
        )

    [default] = await views.list_views(session, found.id)
    for index, view in enumerate(preset.views):
        config = {}
        if view.group:
            config["group_by"] = properties[view.group].id
        if view.date:
            config["date_property"] = properties[view.date].id
        if view.sort:
            config["sorts"] = [{"property": properties[view.sort].id, "direction": "descending"}]
        if view.sum:
            config["calculations"] = {properties[view.sum].id: "sum"}
        if view.filter:
            config["filter"] = _filter(view.filter, properties)
        if index == 0:
            await views.update_view(
                session,
                found,
                default,
                {
                    "name": view.name[lang],
                    "layout": view.layout,
                    "config": config,
                },
            )
        else:
            await views.create_view(
                session,
                found,
                name=view.name[lang],
                layout=view.layout,
                config=config,
            )
    if args.preset == "meeting-notes":
        title, _, body = BUILT_INS["meeting-notes"][args.language]
        await rows.save_template(session, principal, found, None, {"name": title, "body": body})
    if args.example_rows:
        for example in _examples(preset, lang):
            await rows.create_row(
                session,
                principal,
                found,
                title=example.title,
                values={properties[key].id: value for key, value in example.values.items()},
            )
    for suggestion in preset.suggestions if automations else ():
        rule = _automation(suggestion, lang, properties, found)
        session.add(rule)
        await session.flush()
        await events.emit(
            session,
            "automation_rule.create",
            workspace_id=access.workspace_id,
            target_type="automation_rule",
            target_id=rule.id,
            metadata={"project_id": access.project_id, "database_id": found.id},
        )
    await events.emit(
        session,
        "database.create_from_preset",
        workspace_id=access.workspace_id,
        target_type="database",
        target_id=found.id,
        metadata={"preset": args.preset},
    )
    return found
