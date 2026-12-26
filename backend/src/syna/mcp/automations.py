"""The automation tools of the MCP server: read a rule with its last runs, write rules, run one.

Each tool goes through ``syna.automations.service`` with the token's principal, as the
automations API does for a person: who may see a rule, change it or run it is decided
there. A rule an agent creates or changes here keeps the limits of the token that wrote it
(``syna.automations.envelope``): every run reads and writes only within the token's workspace,
projects and level, also once the token expired or was revoked. A rule a person wrote and an
agent changes here gets the limits of the agent's token too, and becomes the rule of the token's
person, so an agent never leaves a rule running beyond its own reach nor as someone else. Only
the owner removes the limits, in Syna, and only a person resumes a rule paused because the token
it was written with was revoked together with its rules. A run started here counts against the
daily budget of the workspace like a run started in Syna; only the token's person's own rules
run, and only those whose limits are within the token's. The signing secret of a webhook never
comes through here, and a rule that writes back to an external system (a connection action, as
its action or as a step of a database rule) is set up, changed, resumed and run by a person
only: external systems are never modified through MCP.
"""

import uuid
from typing import Any, get_args
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError

from syna.automations import service, webhooks
from syna.automations.models import AutomationRule, AutomationRun
from syna.automations.schemas import (
    AutomationRuleCreate,
    AutomationRuleOut,
    AutomationRuleUpdate,
    BlockShape,
    Name,
)
from syna.databases import rows
from syna.databases.access import get_database
from syna.databases.properties import Schema
from syna.mcp.databases import _row_values
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    ToolError,
    _audit_write,
    tool,
)
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings

RUNS_SHOWN = 10

SHAPES = (
    "Shapes, as in the automations API: trigger.type memory_item {events: [created, "
    "updated]}, page {page_id}, schedule {every: daily|weekly|interval, time 'HH:MM', "
    "weekday, interval_minutes}, manual, and for a database_action property_changed "
    "{property, to}, row_created, date_reached {property, offset_days}, button_clicked "
    "{property}. conditions: project_ids, kinds, source_types, labels, text_contains, "
    "min_level_rank, max_level_rank. action.type summarise, extract_facts, classify "
    "{labels}, notify {user_ids, conversation_id}, webhook {webhook_id, fields} (on a "
    "memory_item or page event only), digest {target: page|channel, page_id, "
    "conversation_id, per_project, rows, approval}, database_action {database_id, "
    "operation: steps, steps: [{type: set_properties, values: [{property, value}]}, ...]}, or "
    "database_action {database_id, operation: create_row, template_id, title, values, "
    "date_property} with a daily or weekly schedule, for a row that comes back (date_property "
    "gets today, values are by property name as in create_rows and win over the template's). "
    "Hours are in the workspace's time zone, daylight saving included. "
    "Example: {trigger: {type: schedule, every: weekly, weekday: monday, time: '08:00'}, "
    "action: {type: digest, target: page, page_id: ...}}. A living block is added to its "
    "page by a person in Syna; update_automation then changes its action, living_block "
    "{instruction, project_ids, max_statements, shape: "
    f"{'|'.join(get_args(BlockShape))}}}, where shape is how the answer is laid out "
    "(auto: each refresh picks what serves the instruction): give only the fields that change, "
    "the others stay as they are. Then run_automation refreshes it."
)
LIMITS = (
    "The rule then runs only within the limits of this token (its workspace, projects, level "
    "and conversations). They outlive the token: when it expires or is revoked the rule goes "
    "on, unless its person stops the rules with it. Its owner can remove the limits in Syna."
)


Shape = dict[str, Any]


def _webhook_note(rule: AutomationRule) -> str:
    if not webhooks.uses_webhook(rule.action):
        return ""
    return (
        "\nIt sends to a webhook: the signing secret is never shown here, a person reveals "
        "or rotates it in Syna (Automations, Webhooks)."
    )


def _limits_line(out: AutomationRuleOut) -> str:
    limits = out.agent_limits
    if limits is None:
        return "Runs with its owner's access."
    projects = "every project" if limits.project_ids is None else f"projects {limits.project_ids}"
    level = "any level" if limits.max_level_rank is None else f"level rank {limits.max_level_rank}"
    return (
        "Written or changed by an agent: runs only within the limits of the token "
        f"“{limits.token_name}” ({projects}, up to {level})."
    )


def _run(run: AutomationRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "trigger": run.trigger,
        "status": run.status.value,
        "read": run.read_count,
        "written": run.written_count,
        "skipped": dict(run.skipped),
        "model_calls": run.model_calls,
        "error": run.error,
        "started_at": run.created_at,
        "finished_at": run.finished_at,
    }


def _run_line(run: AutomationRun, zone: ZoneInfo) -> str:
    skipped = ", ".join(f"{reason} x{count}" for reason, count in run.skipped.items())
    return (
        f"- {run.created_at.astimezone(zone):%Y-%m-%d %H:%M} {run.status.value} ({run.trigger}): "
        f"read {run.read_count}, wrote {run.written_count}"
        + (f", skipped {skipped}" if skipped else "")
        + (f"\n  {run.error}" if run.error else "")
    )


async def _zone_of(call: Call, workspace_id: uuid.UUID) -> ZoneInfo:
    workspace = await call.session.get(Workspace, workspace_id)
    return ZoneInfo(get_settings(workspace).time_zone if workspace else "UTC")


async def _named_values(call: Call, action: Shape | None) -> Shape | None:
    """The action with the values of a new row by property id: an agent may give them by
    name, and people by name, as create_rows takes them."""
    if not action or not isinstance(action.get("values"), dict) or not action["values"]:
        return action
    try:
        database_id = uuid.UUID(str(action.get("database_id")))
    except ValueError:
        return action
    found = await get_database(call.session, call.principal, database_id)
    schema = Schema(found.database.properties)
    [values] = await _row_values(call, schema, found.page.workspace_id, [action["values"]])
    # Options by id too: the rule goes on when one is renamed.
    return {**action, "values": rows.clean_input(schema, values)[0]}


async def _answer(
    call: Call, found: service.RuleAccess, verb: str, *, runs: list[AutomationRun] | None = None
) -> Outcome:
    rule = found.rule
    [out] = await service.rules_out(call.session, call.principal, rule.workspace_id, [found])
    names = await Names.load(
        call.session, [rule.workspace_id], [rule.project_id] if rule.project_id else []
    )
    where = (
        names.place(rule.workspace_id, rule.project_id)
        if rule.project_id
        else f"{names.workspaces.get(rule.workspace_id, '?')} (whole workspace)"
    )
    zone = await _zone_of(call, rule.workspace_id)
    lines = [
        f"{verb}: {out.name} [{out.trigger.type} -> {out.action.type}, {out.state}] id={out.id}",
        f"Where: {where}",
        f"Trigger: {out.trigger.model_dump_json(exclude_defaults=True)}",
        f"Conditions: {out.conditions.model_dump_json(exclude_defaults=True)}",
        f"Action: {out.action.model_dump_json(exclude_defaults=True)}",
        _limits_line(out),
    ]
    if out.waiting:
        lines.append(
            f"Waiting: {out.waiting.held} items of large imports it has not worked on (only a "
            f"person can ask for them, in the app), {out.waiting.asked} asked for and coming."
        )
    if out.pause_reason:
        lines.append(f"Paused ({out.pause_code}): {out.pause_reason}")
    if out.next_run_at:
        lines.append(f"Next run: {out.next_run_at.astimezone(zone):%Y-%m-%d %H:%M} ({zone.key})")
    data: dict[str, Any] = {"automation": out.model_dump(mode="json"), "time_zone": zone.key}
    if runs is not None:
        data["runs"] = [_run(run) for run in runs]
        lines.append(f"Last runs ({zone.key}):" if runs else "No run yet that you may see.")
        lines.extend(_run_line(run, zone) for run in runs)
    elif verb == "Automation":
        data["runs"] = None
        lines.append("Its runs are shown to the people who can change it.")
    return Outcome(data, "\n".join(lines) + _webhook_note(rule))


# --- Reading ------------------------------------------------------------------------


class GetAutomation(Arguments):
    id: Id = Field(description="The id of a rule listed by list_automations.")
    runs: int = Field(default=RUNS_SHOWN, ge=0, le=50, description="How many recent runs.")


@tool(
    "get_automation",
    GetAutomation,
    target="automation_rule",
    description=(
        "Read an automation rule you can see: its trigger, conditions and action as JSON, its "
        "state and pause reason, whether it runs within an agent's token limits, and, when "
        "you can change it, its latest runs (status, counts, skipped reasons, error in plain "
        "language). Skipped reasons: no_access, confidentiality, conditions, unchanged, "
        "duplicate, budget, page_unavailable, channel_unavailable and the like."
    ),
)
async def get_automation(call: Call, args: GetAutomation) -> Outcome:
    found = await service.get_rule(call.session, call.principal, args.id)
    runs = None
    if found.can_edit:
        runs, _ = (
            await service.list_runs(call.session, call.principal, args.id, limit=args.runs)
            if args.runs
            else ([], False)
        )
    return await _answer(call, found, "Automation", runs=runs)


# --- Writing ------------------------------------------------------------------------


class CreateAutomation(Arguments):
    workspace_id: Id
    name: Name
    project_id: Id | None = Field(
        default=None,
        description="The project the rule belongs to. Omit for a workspace-wide rule (admins).",
    )
    enabled: bool = True
    trigger: Shape = Field(description="The trigger, with its type (see the shapes).")
    conditions: Shape = Field(default_factory=dict, description="Filters; empty: everything.")
    action: Shape = Field(description="The action, with its type (see the shapes).")


def _valid[M: BaseModel](model: type[M], values: dict[str, Any]) -> M:
    """The rule as the automations API takes it, or why it is not valid."""
    try:
        parsed = model.model_validate(values)
    except ValidationError as exc:
        reasons = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'rule'}: {error['msg']}"
            for error in exc.errors()
        )
        raise ToolError(
            "automation_rule.invalid", f"The rule is not valid ({reasons}). " + SHAPES
        ) from None
    action = getattr(parsed, "action", None)
    if model is AutomationRuleCreate and action.type == "living_block":
        raise ToolError(
            "automation_rule.living_block_page",
            "A living block is added to its page by a person in Syna; once it is there, "
            "update_automation changes it.",
        )
    if action is not None:
        _no_write_back(action.model_dump(mode="json"))
    return parsed


def _block_changes(stored: dict[str, Any], action: dict[str, Any]) -> dict[str, Any] | None:
    """What ``action`` changes in a living block that stays on its page; None when the rule or
    the action is another one, which is then taken whole."""
    if stored.get("type") != "living_block" or action.get("type", "living_block") != stored["type"]:
        return None
    if str(action.get("page_id", stored["page_id"])) != str(stored["page_id"]):
        return None
    return {
        key: value
        for key, value in action.items()
        if key not in ("type", "page_id") and value != stored.get(key)
    }


def _writes_back(action: dict[str, Any]) -> bool:
    """Whether the action, or one of the steps of a database rule, writes to an external
    system."""
    steps = action.get("steps") or []
    return action.get("type") == "connection_action" or any(
        isinstance(step, dict) and step.get("type") == "connection_action" for step in steps
    )


def _no_write_back(action: dict[str, Any]) -> None:
    if _writes_back(action):
        raise ToolError(
            "automation_rule.connection_action",
            "A rule that writes back to an external system (a connection action, also as a "
            "step of a database rule) is set up, changed and run by a person in Syna: "
            "external systems are never modified through MCP.",
        )


async def _changeable(call: Call, rule_id: Any) -> service.RuleAccess:
    """Refuse a rule that writes back to an external system before changing it."""
    found = await service.get_rule(call.session, call.principal, rule_id, edit=True)
    _no_write_back(found.rule.action)
    return found


def _within_token(call: Call, rule: AutomationRule) -> None:
    """A token runs a rule only when the rule reaches no more than the token does: its
    projects among the token's, its level at most the token's. A rule without an agent's
    limits reaches everything its owner does, so only a token without limits runs it."""
    token = call.principal
    limits = rule.envelope or {}
    projects = limits.get("project_ids")
    level = limits.get("max_level_rank")
    projects_within = token.project_ids is None or (
        projects is not None and {uuid.UUID(p) for p in projects} <= token.project_ids
    )
    level_within = token.max_level_rank is None or (
        level is not None and level <= token.max_level_rank
    )
    if not (projects_within and level_within):
        raise ToolError(
            "automation_rule.beyond_token",
            "This rule reaches more than this token does (more projects or a higher level): "
            "it runs from a token whose limits include the rule's, or in Syna.",
        )


@tool(
    "create_automation",
    CreateAutomation,
    target="automation_rule",
    writes=True,
    description=(
        "Create an automation rule in a project where you can edit (workspace-wide: admins). "
        "Everything it names (projects, pages, databases, channels, webhooks) must be within "
        "this token's reach, or it is refused. A rule that writes back to an external system "
        "(a connection action) is set up by a person in Syna. " + LIMITS + " " + SHAPES
    ),
)
async def create_automation(call: Call, args: CreateAutomation) -> Outcome:
    values = args.model_dump(exclude={"workspace_id"}, exclude_unset=True)
    values["action"] = await _named_values(call, args.action)
    payload = _valid(AutomationRuleCreate, values)
    rule = await service.create_rule(
        call.session, call.principal, args.workspace_id, payload, agent=True
    )
    await _audit_write(
        call, workspace_id=rule.workspace_id, target_type="automation_rule", target_id=rule.id
    )
    found = await service.get_rule(call.session, call.principal, rule.id)
    return await _answer(call, found, "Created the automation")


class UpdateAutomation(Arguments):
    id: Id = Field(description="The id of a rule you can change.")
    name: Name | None = None
    enabled: bool | None = Field(default=None, description="False pauses it, true turns it on.")
    trigger: Shape | None = Field(default=None, description="A whole new trigger.")
    conditions: Shape | None = Field(default=None, description="All the new filters.")
    action: Shape | None = Field(
        default=None,
        description="A whole new action; for a living block only the fields that change.",
    )


@tool(
    "update_automation",
    UpdateAutomation,
    target="automation_rule",
    writes=True,
    description=(
        "Change an automation rule you can change: give only what changes (name, enabled, "
        "trigger, conditions, action, each whole; of a living block's action only the fields "
        "that change). Whatever you change, also on a rule a "
        "person created, the rule afterwards runs only within this token's limits and "
        "becomes your own (it runs with your access), so it must be one you could create as "
        "it is. A rule paused because the token it worked within was revoked is left to a "
        "person in Syna. " + LIMITS + " Shapes: see create_automation."
    ),
)
async def update_automation(call: Call, args: UpdateAutomation) -> Outcome:
    values = args.model_dump(exclude={"id"}, exclude_unset=True)
    if args.action is not None:
        values["action"] = await _named_values(call, args.action)
        found = await _changeable(call, args.id)
        parts = _block_changes(found.rule.action, values["action"])
        if parts is not None:
            del values["action"]
            values["living_block"] = parts
    payload = _valid(AutomationRuleUpdate, values)
    await _changeable(call, args.id)
    rule = await service.update_rule(call.session, call.principal, args.id, payload, agent=True)
    await _audit_write(
        call,
        workspace_id=rule.workspace_id,
        target_type="automation_rule",
        target_id=rule.id,
        changed=sorted({"action" if name == "living_block" else name for name in values}),
    )
    found = await service.get_rule(call.session, call.principal, rule.id)
    return await _answer(call, found, "Updated the automation")


class AutomationTarget(Arguments):
    id: Id = Field(description="The id of a rule you can change.")


@tool(
    "resume_automation",
    AutomationTarget,
    target="automation_rule",
    writes=True,
    description=(
        "Resume one of your own rules that paused by itself (repeated failures, an owner that "
        "lost access). It is refused while the reason holds. A rule paused because the token "
        "it worked within was revoked is resumed by a person in Syna. " + LIMITS
    ),
)
async def resume_automation(call: Call, args: AutomationTarget) -> Outcome:
    await _changeable(call, args.id)
    rule = await service.resume(call.session, call.principal, args.id, agent=True)
    await _audit_write(
        call, workspace_id=rule.workspace_id, target_type="automation_rule", target_id=rule.id
    )
    found = await service.get_rule(call.session, call.principal, rule.id)
    return await _answer(call, found, "Resumed the automation")


@tool(
    "run_automation",
    AutomationTarget,
    target="automation_rule",
    writes=True,
    description=(
        "Run one of your own rules now, as Run now in Syna does: an item rule takes what "
        "changed since its last run, a page rule refreshes. It counts against the daily "
        "budget of the workspace; rules that send on their event only (webhooks, row "
        "steps) and rules that write back to an external system are refused, and so is a "
        "rule that reaches more than this token (projects or level): a rule without an "
        "agent's limits runs only from a token without limits. A rule written by an agent "
        "runs within its token's limits. See the outcome with get_automation."
    ),
)
async def run_automation(call: Call, args: AutomationTarget) -> Outcome:
    found = await _changeable(call, args.id)
    if found.rule.owner_id != call.principal.user_id:
        raise ToolError(
            "automation_rule.owner_required",
            "Only your own rules run from here: its owner runs it in Syna.",
        )
    _within_token(call, found.rule)
    queued = await service.run_now(call.session, call.principal, args.id)
    await _audit_write(
        call,
        workspace_id=found.rule.workspace_id,
        target_type="automation_rule",
        target_id=found.rule.id,
        queued=queued,
    )
    answer = await _answer(call, found, "Queued a run of the automation")
    if not queued:
        answer = Outcome(
            answer.data, answer.text.replace("Queued a run", "A run is already waiting for", 1)
        )
    return Outcome({**answer.data, "queued": queued}, answer.text)
