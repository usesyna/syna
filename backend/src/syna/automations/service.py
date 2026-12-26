"""Managing rules: who may see and change them, and the changes themselves.

* Members see the rules of the workspace, of the projects they can reach and of
  the pages they can open: a rule on content they can read.
* Editors of a project create and change its rules; workspace-wide rules are
  for admins. A rule runs with the access of its owner: whoever created it or
  last changed what it does (its trigger, conditions or action).
* Default rules are edited, disabled and restored, never deleted.
* An agent creates and changes rules through the agent server with its token
  (``agent=True``): the rule then keeps the limits of that token and runs within
  them (``syna.automations.envelope``), until its owner removes them.

Functions add and flush; the caller commits. Configuration changes are audited.
"""

import base64
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import status
from pydantic import ValidationError
from sqlalchemy import ColumnElement, Text, and_, cast, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, permissions
from syna.ask.provenance import restricted_sources
from syna.audit import router as audit
from syna.audit.models import AuditEvent
from syna.auth.principal import principal_of_user
from syna.automations import (
    actions,
    defaults,
    engine,
    envelope,
    gradual,
    living,
    publications,
    shapes,
    webhooks,
)
from syna.automations.models import (
    AutomationPageBlock,
    AutomationPublication,
    AutomationRule,
    AutomationRun,
    RunStatus,
)
from syna.automations.schedule import next_run_at
from syna.automations.schemas import (
    ITEM_ACTIONS,
    MODEL_ACTIONS,
    AutomationAgentLimits,
    AutomationBlockSource,
    AutomationLivingBlockCreate,
    AutomationLivingBlockOut,
    AutomationOverview,
    AutomationOverviewRule,
    AutomationRuleCreate,
    AutomationRuleDraft,
    AutomationRuleOut,
    AutomationRuleUpdate,
    AutomationWaiting,
    RuleConditions,
    RuleDefinition,
    RuleLivingBlockAction,
    RuleScheduleTrigger,
)
from syna.connections import service as connections
from syna.connections.models import Connection
from syna.db import matches_ids
from syna.errors import ApiError
from syna.memory import access as memory_access
from syna.memory.access import ReferenceState, emptied, readable_items, resolve_references
from syna.memory.models import MemoryItem
from syna.messaging import access as conversation_access
from syna.messaging.models import Conversation, ConversationKind
from syna.pages import dependencies, locking, reading
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.workspaces.models import Workspace, WorkspaceMember
from syna.workspaces.settings import get_settings


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "automation_rule.not_found", "Rule not found")


def _invalid(code: str, detail: str, **params: Any) -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT, f"automation_rule.{code}", detail, params=params
    )


def _conflict(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, f"automation_rule.{code}", detail)


def _database_of(rule: AutomationRule) -> str | None:
    return rule.action.get("database_id") or (rule.action.get("rows") or {}).get("database_id")


def _page_of(rule: AutomationRule) -> uuid.UUID | None:
    page_id = rule.action.get("page_id")
    return uuid.UUID(page_id) if page_id else None


def _channel_of(rule: AutomationRule) -> uuid.UUID | None:
    conversation_id = rule.action.get("conversation_id")
    return uuid.UUID(conversation_id) if conversation_id else None


# --- Seeing and changing ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RuleAccess:
    rule: AutomationRule
    can_edit: bool


class _Reach:
    """The caller's access in one workspace, read once for a list of rules."""

    def __init__(self, workspace: WorkspaceAccess, projects: dict[uuid.UUID, Role]) -> None:
        self.workspace = workspace
        self.projects = projects

    @classmethod
    async def of(
        cls, session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
    ) -> "_Reach":
        workspace = await permissions.require_workspace_access(session, principal, workspace_id)
        projects = {
            access.project_id: access.role
            for access in await permissions.list_project_access(
                session, principal, workspace_id=workspace_id
            )
        }
        return cls(workspace, projects)

    async def sees(self, session: AsyncSession, principal: Principal, rule: AutomationRule) -> bool:
        if rule.project_id is not None and rule.project_id not in self.projects:
            return False
        channel_id = _channel_of(rule)
        if channel_id is not None and (
            await conversation_access.get_access(session, principal, channel_id) is None
        ):
            return False
        database_id = _database_of(rule)
        if database_id:
            found = await pages.find_page(session, principal, uuid.UUID(database_id))
            if not found or found.page.trashed_at or found.page.project_id != rule.project_id:
                return False
        for step in rule.action.get("steps", []):
            if target := step.get("target_database_id"):
                found = await pages.find_page(session, principal, uuid.UUID(target))
                if not found or found.page.trashed_at:
                    return False
            if channel := step.get("conversation_id"):
                found = await conversation_access.get_access(session, principal, uuid.UUID(channel))
                if not found or found.conversation.archived_at:
                    return False
            if connection := step.get("connection_id"):
                try:
                    await connections.get_connection(session, principal, uuid.UUID(connection))
                except ApiError:
                    return False
        for part in (rule.trigger, rule.action):
            page_id = part.get("page_id")
            if page_id and await pages.find_page(session, principal, uuid.UUID(page_id)) is None:
                return False
        return True

    def edits(self, rule: AutomationRule) -> bool:
        if rule.project_id is None or webhooks.uses_webhook(rule.action):
            # What a rule sends out of Syna is for admins to decide.
            return self.workspace.role.at_least(Role.ADMIN)
        role = self.projects.get(rule.project_id)
        return role is not None and role.at_least(Role.EDITOR)


async def get_rule(
    session: AsyncSession, principal: Principal, rule_id: uuid.UUID, *, edit: bool = False
) -> RuleAccess:
    """A rule the caller can see (404 otherwise), and may change with ``edit`` (403 otherwise)."""
    rule = await session.get(AutomationRule, rule_id, populate_existing=True)
    if rule is None:
        raise _not_found()
    access = await permissions.get_workspace_access(session, principal, rule.workspace_id)
    if access is None:
        raise _not_found()
    reach = await _Reach.of(session, principal, rule.workspace_id)
    if not await reach.sees(session, principal, rule):
        raise _not_found()
    can_edit = reach.edits(rule)
    if edit and not can_edit:
        admin = rule.project_id is None or webhooks.uses_webhook(rule.action)
        role = "admin" if admin else "editor"
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.role_required",
            f"Changing this rule requires the {role} role",
            params={"role": role},
        )
    return RuleAccess(rule, can_edit)


async def rule_visible(session: AsyncSession, principal: Principal, rule: AutomationRule) -> bool:
    """Whether the person sees the rule now, as :func:`get_rule` lets them."""
    if await permissions.get_workspace_access(session, principal, rule.workspace_id) is None:
        return False
    reach = await _Reach.of(session, principal, rule.workspace_id)
    return await reach.sees(session, principal, rule)


async def _audit_reach(session, principal, workspace_id):
    """What an audit reader reaches for the rules of a workspace: the conditions on a rule
    (``AutomationRule``) they see, and the pages, channels and items they read."""
    scope = permissions.access_scope(principal, workspace_id=workspace_id).cte()
    page_ids = (
        select(Page.id)
        .where(Page.trashed_at.is_(None))
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
    )
    channels = conversation_access.readable_conversations(
        principal, workspace_id=workspace_id, scope=scope
    )
    rule = AutomationRule
    rule_visible = [
        or_(rule.project_id.is_(None), rule.project_id.in_(select(scope.c.project_id))),
    ]
    for ref, readable in [
        (rule.trigger["page_id"].astext, page_ids.with_only_columns(cast(Page.id, Text))),
        (rule.action["page_id"].astext, page_ids.with_only_columns(cast(Page.id, Text))),
        (
            rule.action["conversation_id"].astext,
            channels.with_only_columns(cast(Conversation.id, Text)),
        ),
    ]:
        rule_visible.append(or_(ref.is_(None), ref.in_(readable)))
    database_id = func.coalesce(
        rule.action["database_id"].astext,
        rule.action["rows"]["database_id"].astext,
        AuditEvent.details["database_id"].astext,
    )
    rule_visible.append(
        or_(database_id.is_(None), database_id.in_(page_ids.with_only_columns(cast(Page.id, Text))))
    )
    steps = func.jsonb_array_elements(
        func.coalesce(rule.action["steps"], literal([], JSONB))
    ).column_valued(joins_implicitly=True)
    steps = cast(steps, JSONB)
    connections_read = [
        str(item.id)
        for item in await connections.list_connections(
            session, principal, workspace_id=workspace_id
        )
    ]
    rule_visible.append(
        ~select(1)
        .where(
            or_(
                and_(
                    steps["target_database_id"].astext.is_not(None),
                    steps["target_database_id"].astext.not_in(
                        page_ids.with_only_columns(cast(Page.id, Text))
                    ),
                ),
                and_(
                    steps["conversation_id"].astext.is_not(None),
                    steps["conversation_id"].astext.not_in(
                        channels.with_only_columns(cast(Conversation.id, Text))
                    ),
                ),
                and_(
                    steps["connection_id"].astext.is_not(None),
                    steps["connection_id"].astext.not_in(connections_read),
                ),
            )
        )
        .correlate(rule)
        .exists()
    )
    item_ids = select(MemoryItem.id).join(scope, memory_access.readable(principal, scope))
    return rule_visible, page_ids, channels, item_ids


async def _audited_rule(session, principal, workspace_id, _include_deleted=False):
    rule_visible, page_ids, _, item_ids = await _audit_reach(session, principal, workspace_id)
    rule = AutomationRule
    run = AutomationRun
    inputs = func.unnest(run.input_ids).table_valued("id").render_derived()
    single = and_(run.target_id.is_not(None), rule.action["type"].astext.in_(list(ITEM_ACTIONS)))
    run_visible = (
        select(run.id)
        .where(
            cast(run.id, Text) == AuditEvent.details["run_id"].astext,
            run.rule_id == rule.id,
            or_(
                run.target_id.is_(None),
                and_(run.target_type == "page", run.target_id.in_(page_ids)),
                and_(run.target_type.is_distinct_from("page"), run.target_id.in_(item_ids)),
            ),
            or_(
                single,
                and_(
                    run.input_ids.is_not(None),
                    ~select(inputs.c.id).where(inputs.c.id.not_in(item_ids)).exists(),
                ),
            ),
        )
        .correlate(rule, AuditEvent)
        .exists()
    )
    return (
        select(rule.id)
        .where(
            cast(rule.id, Text) == AuditEvent.target_id,
            *rule_visible,
            or_(AuditEvent.action != "automation_rule.run", run_visible),
        )
        .exists()
    )


async def _audited_publication(session, principal, workspace_id, _include_deleted=False):
    """The events of a draft are listed to an admin who sees its rule, reads its
    destination and every input it was prepared from, as it is now and as it was read
    (a source lowered since keeps the level it had)."""
    rule_visible, page_ids, channels, item_ids = await _audit_reach(
        session, principal, workspace_id
    )
    draft = AutomationPublication
    inputs = func.unnest(draft.input_ids).table_valued("id").render_derived()
    return (
        select(draft.id)
        .join(AutomationRule, AutomationRule.id == draft.rule_id)
        .where(
            cast(draft.id, Text) == AuditEvent.target_id,
            *rule_visible,
            or_(draft.page_id.is_(None), draft.page_id.in_(page_ids)),
            or_(
                draft.conversation_id.is_(None),
                draft.conversation_id.in_(channels.with_only_columns(Conversation.id)),
            ),
            ~select(inputs.c.id).where(inputs.c.id.not_in(item_ids)).exists(),
            ~restricted_sources(principal, draft.provenance).exists(),
        )
        .exists()
    )


audit.restrict_to_readers("automation_rule", _audited_rule)
audit.restrict_to_readers("automation_publication", _audited_publication)


async def readable_rule_names(
    session: AsyncSession, principal: Principal, rule_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The names of the rules among ``rule_ids`` the caller can read; the others are left out."""
    if not rule_ids:
        return {}
    names: dict[uuid.UUID, str] = {}
    reaches: dict[uuid.UUID, _Reach | None] = {}
    for rule in await session.scalars(
        select(AutomationRule).where(AutomationRule.id.in_(rule_ids))
    ):
        if rule.workspace_id not in reaches:
            reaches[rule.workspace_id] = (
                await _Reach.of(session, principal, rule.workspace_id)
                if await permissions.get_workspace_access(session, principal, rule.workspace_id)
                else None
            )
        reach = reaches[rule.workspace_id]
        if reach is not None and await reach.sees(session, principal, rule):
            names[rule.id] = rule.name
    return names


def applies_to(rule: AutomationRule, project_id: uuid.UUID) -> bool:
    """Whether a rule acts in a project: its own, or a workspace-wide one not limited elsewhere."""
    if rule.project_id is not None:
        return rule.project_id == project_id
    limited = (rule.conditions or {}).get("project_ids") or []
    return not limited or str(project_id) in {str(item) for item in limited}


async def list_rules(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    database_id: uuid.UUID | None = None,
) -> list[RuleAccess]:
    """The rules the caller can see; with ``project_id``, those that act in that project.

    A project the caller cannot reach is not found, like one that does not exist.
    """
    reach = await _Reach.of(session, principal, workspace_id)
    if project_id is not None and project_id not in reach.projects:
        raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
    stmt = select(AutomationRule).where(AutomationRule.workspace_id == workspace_id)
    if database_id is not None:
        stmt = stmt.where(
            or_(
                AutomationRule.action["database_id"].astext == str(database_id),
                AutomationRule.action["rows"]["database_id"].astext == str(database_id),
            )
        )
    rules = await session.scalars(
        stmt.order_by(AutomationRule.default_key.is_(None), AutomationRule.created_at)
    )
    return [
        RuleAccess(rule, reach.edits(rule))
        for rule in rules
        if (project_id is None or applies_to(rule, project_id))
        and await reach.sees(session, principal, rule)
    ]


async def model_configured(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    workspace = await session.get(Workspace, workspace_id)
    return workspace is not None and await engine.model_ready(session, workspace)


def state_of(rule: AutomationRule, model_ready: bool) -> str:
    if rule.pause_code == engine.PAUSE_DATABASE_MOVED:
        return "paused"
    if not rule.enabled:
        return "disabled"
    if rule.paused_at is not None:
        return "paused"
    if not model_ready and (
        rule.action.get("type") in MODEL_ACTIONS
        or (
            (steps := rule.action.get("steps"))
            and all(step["type"] == "fill_property" for step in steps)
        )
    ):
        return "waiting_for_model"
    return "active"


async def rules_out(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    found: Sequence[RuleAccess],
) -> list[AutomationRuleOut]:
    """The rules as the caller sees them, with how many items wait for each."""
    ready = await model_configured(session, workspace_id)
    counts = await gradual.waiting(
        session, [entry.rule.id for entry in found], _readable_ids(principal, workspace_id)
    )
    return [rule_out(entry, ready, counts.get(entry.rule.id)) for entry in found]


def _readable_ids(principal: Principal, workspace_id: uuid.UUID):
    return (
        readable_items(principal, workspace_id=workspace_id)
        .where(~emptied())
        .with_only_columns(MemoryItem.id)
    )


def rule_out(
    found: RuleAccess, model_ready: bool, waiting: tuple[int, int] | None = None
) -> AutomationRuleOut:
    rule = found.rule
    definition = engine.definition_of(rule)
    return AutomationRuleOut(
        id=rule.id,
        workspace_id=rule.workspace_id,
        project_id=rule.project_id,
        name=rule.name,
        enabled=rule.enabled,
        trigger=definition.trigger.model_dump(),
        conditions=definition.conditions.model_dump(),
        action=definition.action.model_dump(),
        owner_id=rule.owner_id,
        default_key=rule.default_key,
        is_default=rule.default_key is not None,
        edited=defaults.is_edited(rule),
        state=state_of(rule, model_ready),
        paused_at=rule.paused_at,
        pause_code=rule.pause_code,
        pause_reason=rule.pause_reason,
        next_run_at=rule.next_run_at,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
        can_edit=found.can_edit,
        waiting=AutomationWaiting(held=waiting[0], asked=waiting[1], per_day=gradual.ASKED_PER_DAY)
        if waiting is not None
        else None,
        agent_limits=agent_limits(rule),
    )


def agent_limits(rule: AutomationRule) -> AutomationAgentLimits | None:
    limits = rule.envelope
    if limits is None:
        return None
    return AutomationAgentLimits(
        token_name=limits.get("token_name") or "",
        project_ids=limits.get("project_ids"),
        max_level_rank=limits.get("max_level_rank"),
        include_conversations=bool(limits.get("include_conversations")),
    )


# --- Validation -------------------------------------------------------------------


def _definition(trigger: Any, conditions: Any, action: Any) -> RuleDefinition:
    try:
        return RuleDefinition.model_validate(
            {"trigger": trigger, "conditions": conditions, "action": action}
        )
    except ValidationError as exc:
        reasons = "; ".join(error["msg"] for error in exc.errors())
        raise _invalid("invalid", f"The rule is not valid: {reasons}") from None


async def _check_references(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    definition: RuleDefinition,
) -> None:
    """Everything the rule names exists in the workspace and is within the author's reach."""
    for condition_project in definition.conditions.project_ids:
        access = await permissions.get_project_access(session, principal, condition_project)
        if access is None or access.workspace_id != workspace_id:
            raise _invalid("unknown_project", "A project in the conditions is not reachable")
    action = definition.action
    if action.type == "database_action" or (action.type == "digest" and action.rows):
        from syna.automations.database_rules import validate

        if project_id is not None:
            await pages.lock_tree(session, project_id)
        await validate(session, principal, workspace_id, project_id, definition)
    if action.type == "living_block":
        raise _invalid(
            "living_block_endpoint",
            "Living blocks are created from their page: /pages/{id}/living-blocks",
        )
    if action.type == "digest" and action.page_id is not None:
        if action.per_project:
            raise _invalid("digest_page", "A digest per project creates its own pages")
        found = await pages.get_page(
            session, principal, action.page_id, Role.EDITOR, in_trash=False
        )
        if found.page.workspace_id != workspace_id or found.page.kind is not PageKind.DOC:
            raise _invalid("digest_page", "The digest page must be a doc page of this workspace")
        if project_id is not None and found.page.project_id != project_id:
            raise _invalid("digest_page", "The digest page must be in the rule's project")
    if action.type in ("notify", "digest") and action.conversation_id is not None:
        await _check_channel(session, principal, workspace_id, project_id, definition)
    if action.type == "digest" and action.approval is not None:
        await _check_approver(session, workspace_id, definition)
    if action.type == "notify":
        members = set(
            await session.scalars(
                select(WorkspaceMember.user_id).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id.in_(action.user_ids),
                )
            )
        )
        if members != set(action.user_ids):
            raise _invalid("unknown_recipient", "Every recipient must be a member of the workspace")
    if action.type == "connection_action":
        await _check_connection(session, principal, workspace_id, project_id, definition)
    if action.type == "webhook":
        await webhooks.check_rule(
            session,
            principal,
            workspace_id,
            _sources(project_id, definition),
            action,
            min_level_rank=definition.conditions.min_level_rank,
        )


def _sources(project_id: uuid.UUID | None, definition: RuleDefinition) -> set[uuid.UUID]:
    """The projects whose content the rule acts on; empty: any project."""
    conditions = set(definition.conditions.project_ids)
    if project_id is None:
        return conditions
    return {project_id} if not conditions or project_id in conditions else conditions


async def _check_approver(
    session: AsyncSession, workspace_id: uuid.UUID, definition: RuleDefinition
) -> None:
    """The approver of a digest is a member who edits where it goes: its page, or the
    project of its channel, whose channel they read."""
    action = definition.action
    approver = await principal_of_user(session, action.approval.approver_id)
    if await permissions.get_workspace_access(session, approver, workspace_id) is None:
        raise _invalid("unknown_approver", "The approver must be a member of the workspace")
    if not await publications.edits_destination(
        session, approver, page_id=action.page_id, conversation_id=action.conversation_id
    ):
        raise _invalid("approver_access", "The approver must be an editor of where the digest goes")


async def _check_connection(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    definition: RuleDefinition,
) -> None:
    action = definition.action
    connection = await connections.get_connection(session, principal, action.connection_id)
    if connection.workspace_id != workspace_id:
        raise _invalid("unknown_connection", "The connection must belong to this workspace")
    await permissions.require_project_access(session, principal, connection.project_id, Role.EDITOR)
    sources = {project_id} if project_id else set()
    sources.update(definition.conditions.project_ids)
    for source in sources:
        if not await actions.within_connection_audience(session, connection.project_id, source):
            raise _invalid(
                "connection_audience",
                "The connection is read by people who cannot read this project: choose a "
                "connection of the same project",
            )
    names = {
        spec["name"] for spec in await connections.list_actions(session, principal, connection.id)
    }
    if action.action not in names:
        raise _invalid("unknown_action", "This connection has no such action", action=action.action)


async def _check_channel(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    definition: RuleDefinition,
) -> None:
    """A rule posts in a channel of the workspace its author reads, and only when what it
    may post can be read by every reader of the channel."""
    action = definition.action
    found = await conversation_access.get_access(session, principal, action.conversation_id)
    if found is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "conversation.not_found", "Conversation not found"
        )
    channel: Conversation = found.conversation
    if (
        channel.kind is not ConversationKind.CHANNEL
        or channel.workspace_id != workspace_id
        or channel.archived_at is not None
    ):
        raise _invalid("channel_target", "Rules post in the open channels of their workspace")
    assert channel.project_id is not None
    assert channel.level_rank is not None
    sources = {project_id} if project_id else set()
    sources.update(definition.conditions.project_ids)
    low = definition.conditions.min_level_rank
    for source in sources:
        if not await actions.within_connection_audience(session, channel.project_id, source):
            raise _invalid(
                "channel_audience",
                "The channel is read by people who cannot read this project: choose a channel "
                "of the same project",
                reason="project",
            )
    if low is not None and low > channel.level_rank:
        raise _invalid(
            "channel_audience",
            "The channel's level is below every item this rule matches: choose a channel at "
            "a higher level",
            reason="level",
        )
    if await actions.channel_has_guests(session, channel):
        # Checked again at every run: a guest may come later.
        raise _invalid(
            "channel_audience",
            "A guest reads this channel and nothing of the memory: choose a channel without guests",
            reason="guest",
        )


async def _time_zone(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    workspace = await session.get(Workspace, workspace_id)
    assert workspace is not None
    return get_settings(workspace).time_zone


async def _check_enabled_owner(
    session: AsyncSession, rule: AutomationRule, definition: RuleDefinition
) -> None:
    if (
        rule.enabled
        and definition.action.type == "database_action"
        and definition.action.operation == "create_onboarding_project"
    ):
        access = None
        if rule.owner_id:
            owner = await principal_of_user(session, rule.owner_id)
            access = await permissions.get_workspace_access(session, owner, rule.workspace_id)
        if access is None or not access.role.at_least(Role.ADMIN):
            raise _invalid(
                "admin_owner_required",
                "A workspace admin must take ownership before enabling this rule.",
            )


async def _schedule(
    session: AsyncSession, rule: AutomationRule, definition: RuleDefinition
) -> None:
    from syna.automations.triggers import date_schedule

    trigger = definition.trigger
    if trigger.type == "date_reached":
        trigger = date_schedule()
    if isinstance(trigger, RuleScheduleTrigger) and rule.enabled:
        time_zone = await _time_zone(session, rule.workspace_id)
        rule.next_run_at = next_run_at(trigger, time_zone, datetime.now(UTC))
    else:
        rule.next_run_at = None


async def reschedule(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Move the next runs of the workspace to the same clock time in its new time zone."""
    from syna.automations.engine import definition_of

    rules = await session.scalars(
        select(AutomationRule).where(
            AutomationRule.workspace_id == workspace_id,
            AutomationRule.enabled,
            # A run already due still happens, and plans the next one by itself.
            AutomationRule.next_run_at > datetime.now(UTC),
        )
    )
    for rule in rules:
        await _schedule(session, rule, definition_of(rule))


async def _emit(session: AsyncSession, verb: str, rule: AutomationRule, **metadata: Any) -> None:
    if database_id := _database_of(rule):
        metadata["database_id"] = database_id
    await events.emit(
        session,
        f"automation_rule.{verb}",
        workspace_id=rule.workspace_id,
        target_type="automation_rule",
        target_id=rule.id,
        metadata={
            "project_id": rule.project_id,
            "action": rule.action.get("type"),
            "trigger": rule.trigger.get("type"),
            "page_ids": [
                part["page_id"] for part in (rule.trigger, rule.action) if part.get("page_id")
            ],
            **metadata,
        },
    )


def _dump(definition: RuleDefinition) -> dict[str, Any]:
    return definition.model_dump(mode="json")


# --- Changes ------------------------------------------------------------------


async def _check_moved_database_rule(
    session: AsyncSession, principal: Principal, rule: AutomationRule
) -> None:
    definition = engine.definition_of(rule)
    projects = definition.conditions.project_ids
    if _database_of(rule) and projects and rule.project_id not in projects:
        raise _invalid("database_scope", "Include the database's new project in the conditions.")
    await _require_could_create(session, principal, rule)


async def rebind_moved_databases(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    source_project: uuid.UUID,
    target_project: uuid.UUID,
    page_ids: list[uuid.UUID],
) -> None:
    """Move rules with their database under the same project locks as the tree change."""
    moved_ids = [str(page_id) for page_id in page_ids]
    rules = await session.scalars(
        select(AutomationRule)
        .where(
            AutomationRule.workspace_id == workspace_id,
            AutomationRule.project_id == source_project,
            matches_ids(AutomationRule.action["database_id"].astext, moved_ids)
            | matches_ids(AutomationRule.action["rows"]["database_id"].astext, moved_ids),
        )
        .execution_options(populate_existing=True)
    )
    for rule in rules:
        database_id = _database_of(rule)
        assert database_id is not None
        rule.project_id = target_project
        owner, code, reason = await engine.owner_access(session, rule)
        if owner is not None:
            if await pages.find_page(session, owner, uuid.UUID(database_id)) is None:
                code = engine.PAUSE_OWNER
                reason = "The rule's owner can no longer open its database."
            else:
                try:
                    await _check_moved_database_rule(session, owner, rule)
                except ApiError:
                    code = engine.PAUSE_DATABASE_MOVED
                    reason = "Review the rule's configuration after moving its database."
        if code:
            await engine.pause(session, rule, code, reason, database_id=database_id)
        await _emit(session, "move", rule, from_project_id=source_project)


async def retarget_project_rules(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    *,
    cross_workspace: bool = False,
) -> list[AutomationRule]:
    """Update project references across the workspace and return the rules to move."""
    source, target = str(source_id), str(target_id)
    moved_destination = and_(
        cross_workspace,
        AutomationRule.project_id.is_(None),
        or_(
            *(
                AutomationRule.action[field].astext.in_(
                    select(cast(model.id, Text)).where(model.project_id == source_id)
                )
                for field, model in (
                    ("page_id", Page),
                    ("conversation_id", Conversation),
                    ("connection_id", Connection),
                )
            )
        ),
    )
    rules = await session.execute(
        select(AutomationRule, moved_destination.label("moved_destination"))
        .where(
            AutomationRule.workspace_id == workspace_id,
            or_(
                AutomationRule.project_id == source_id,
                AutomationRule.conditions["project_ids"].contains([source]),
                AutomationRule.action["project_ids"].contains([source]),
                moved_destination,
            ),
        )
        .order_by(AutomationRule.id)
        .with_for_update(key_share=True, nowait=True)
        .execution_options(populate_existing=True)
    )
    moving = []
    for rule, destination_moved in rules:
        if rule.project_id == source_id:
            moving.append(rule)
        changed = []
        original_projects = [
            id_
            for settings in (rule.conditions, rule.action)
            for id_ in (settings.get("project_ids") or [])
        ]
        for field in ("conditions", "action"):
            settings = getattr(rule, field)
            projects = settings.get("project_ids") or []
            if cross_workspace and rule.project_id == source_id:
                # Only references to the moving project are meaningful in the destination.
                replacement = [target] if source in projects else []
            elif cross_workspace:
                replacement = [id_ for id_ in projects if id_ != source]
            else:
                replacement = list(
                    dict.fromkeys(target if id_ == source else id_ for id_ in projects)
                )
            if replacement != projects:
                setattr(rule, field, {**settings, "project_ids": replacement})
                changed.append(field)
        if changed and rule.project_id != source_id:
            await _emit(session, "update", rule, changed=changed)
        if destination_moved:
            await engine.pause(
                session,
                rule,
                engine.PAUSE_PROJECT_WORKSPACE_MOVED,
                "The rule's action points to content that moved to another workspace.",
            )
        elif changed and rule.project_id != source_id:
            await engine.pause(
                session,
                rule,
                engine.PAUSE_PROJECT_WORKSPACE_MOVED
                if cross_workspace
                else engine.PAUSE_PROJECT_MERGED,
                "A project was removed from its filters after moving to another workspace."
                if cross_workspace
                else "A project it filtered on was moved into another project.",
            )
        if (
            cross_workspace
            and rule.project_id == source_id
            and any(original != source for original in original_projects)
        ):
            await engine.pause(
                session,
                rule,
                engine.PAUSE_PROJECT_WORKSPACE_MOVED,
                "Review the project filters after moving this rule to another workspace.",
            )
    await session.flush()
    return moving


async def move_project_rules(
    session: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    rules: list[AutomationRule],
    *,
    workspace_id: uuid.UUID | None = None,
) -> None:
    """Move the remaining rules after the page move has rebound database-specific rules."""
    for rule in rules:
        if rule.project_id != source_id:
            continue
        rule.project_id = target_id
        if workspace_id is not None:
            rule.workspace_id = workspace_id
            if any(
                rule.conditions.get(key) is not None for key in ("min_level_rank", "max_level_rank")
            ):
                rule.conditions = {
                    **rule.conditions,
                    "min_level_rank": None,
                    "max_level_rank": None,
                }
                await engine.pause(
                    session,
                    rule,
                    engine.PAUSE_PROJECT_WORKSPACE_MOVED,
                    "Review the confidentiality filters in the destination workspace.",
                )
        owner, code, reason = await engine.owner_access(session, rule)
        if owner is not None:
            try:
                await _require_could_create(session, owner, rule)
            except ApiError:
                code = engine.PAUSE_OWNER
                reason = "Review the rule's configuration in the new project."
        if code:
            await engine.pause(session, rule, code, reason)
        await _emit(session, "move", rule, from_project_id=source_id)


async def _creatable(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    payload: AutomationRuleCreate | AutomationRuleDraft,
) -> RuleDefinition:
    """The definition of a rule the caller may create here, else the error creating it gives."""
    if payload.project_id is None:
        await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    else:
        access = await permissions.require_project_access(
            session, principal, payload.project_id, Role.EDITOR
        )
        if access.workspace_id != workspace_id:
            raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
    definition = _definition(
        payload.trigger.model_dump(), payload.conditions.model_dump(), payload.action.model_dump()
    )
    await _check_references(session, principal, workspace_id, payload.project_id, definition)
    return definition


async def create_rule(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    payload: AutomationRuleCreate,
    *,
    agent: bool = False,
) -> AutomationRule:
    """A rule runs with its owner's access as a person, beyond the limits of any token:
    making someone its owner (creating it or trying it before it is saved, changing what
    it does, restoring a default, taking it over) needs a browser session.

    An agent (``agent``) creates it with its token instead: the rule keeps the limits of
    the token and runs only within them."""
    limits = await envelope.of(session, principal) if agent else None
    if not agent:
        permissions.ensure_browser_session(principal)
    definition = await _creatable(session, principal, workspace_id, payload)
    values = _dump(definition)
    rule = AutomationRule(
        workspace_id=workspace_id,
        project_id=payload.project_id,
        name=payload.name,
        enabled=payload.enabled,
        trigger=values["trigger"],
        conditions=values["conditions"],
        action=values["action"],
        owner_id=principal.user_id,
        envelope=limits,
    )
    await _check_enabled_owner(session, rule, definition)
    session.add(rule)
    await session.flush()
    await _schedule(session, rule, definition)
    await _emit(session, "create", rule, agent_token_id=_agent_token(rule))
    return rule


def _agent_token(rule: AutomationRule) -> str | None:
    """The token whose limits the rule keeps, for the audit entry of a change."""
    return None if rule.envelope is None else rule.envelope["token_id"]


async def draft_rule(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    payload: AutomationRuleDraft,
) -> AutomationRule:
    """A rule not saved yet, owned by the caller as creating it would make them its owner.

    Needs what creating it needs, a browser session included; nothing is added to the
    session. A living block is tried on its page, which the caller must be able to edit.
    """
    permissions.ensure_browser_session(principal)
    project_id = payload.project_id
    if payload.action.type == "living_block":
        page = (
            await pages.get_page(
                session, principal, payload.action.page_id, Role.EDITOR, in_trash=False
            )
        ).page
        if (
            page.workspace_id != workspace_id
            or page.kind is not PageKind.DOC
            or project_id not in (None, page.project_id)
        ):
            raise _invalid("living_block_page", "Living blocks live in doc pages of the project")
        definition = _definition(
            payload.trigger.model_dump(),
            payload.conditions.model_dump(),
            payload.action.model_dump(),
        )
        for block_project in payload.action.project_ids:
            access = await permissions.get_project_access(session, principal, block_project)
            if access is None or access.workspace_id != workspace_id:
                raise _invalid("unknown_project", "A project to look in is not reachable")
        project_id = page.project_id
    else:
        definition = await _creatable(session, principal, workspace_id, payload)
    values = _dump(definition)
    return AutomationRule(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        name="Preview",
        enabled=True,
        trigger=values["trigger"],
        conditions=values["conditions"],
        action=values["action"],
        owner_id=principal.user_id,
    )


async def update_rule(
    session: AsyncSession,
    principal: Principal,
    rule_id: uuid.UUID,
    payload: AutomationRuleUpdate,
    *,
    agent: bool = False,
) -> AutomationRule:
    """Change a rule. A person keeps the limits of an agent's token the rule has; an agent
    (``agent``) sets those of its own token, whatever it changes, makes the token's person
    the owner, and may change only a rule that person could create as it is after the
    change. A rule paused because its agent's token was revoked is left to a person.

    ``payload.living_block`` changes parts of the action as it is stored now: a change under
    way ends first, and what it did stays."""
    limits = await envelope.of(session, principal) if agent else None
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    if payload.living_block is not None:
        await session.execute(
            select(AutomationRule.id)
            .where(AutomationRule.id == rule_id)
            .with_for_update(key_share=True)
        )
        rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    if agent:
        _refuse_revoked_to_agents(rule)
    changes = payload.model_dump(exclude_unset=True)
    current = engine.definition_of(rule)
    if changes.pop("living_block", None) is not None:
        if current.action.type != "living_block":
            raise _invalid("living_block_changes", "This rule does not write a living block")
        parts = payload.living_block.model_dump(exclude_none=True)
        changes["action"] = {**current.action.model_dump(), **parts}
    definition = _definition(
        changes.get("trigger", current.trigger.model_dump()),
        changes.get("conditions", current.conditions.model_dump()),
        changes.get("action", current.action.model_dump()),
    )
    behaviour = _dump(definition) != _dump(current)
    # A token sends no definition at all, changed or not: renaming and pausing stay open.
    if not agent and (behaviour or changes.keys() & {"trigger", "conditions", "action"}):
        permissions.ensure_browser_session(principal)
    if behaviour:
        before = _database_of(rule)
        new_action = definition.action.model_dump(mode="json")
        after = new_action.get("database_id") or (new_action.get("rows") or {}).get("database_id")
        if before and before != after:
            raise _invalid("database_scope", "A database rule stays with its database.")
        if current.action.type == "living_block":
            if (
                definition.action.type != "living_block"
                or definition.action.page_id != current.action.page_id
            ):
                raise _invalid(
                    "living_block_page", "A living block stays on its page: detach it instead"
                )
        else:
            await _check_references(
                session, principal, rule.workspace_id, rule.project_id, definition
            )
    changed = [
        name
        for name in ("name", "enabled", "trigger", "conditions", "action")
        if name in changes and changes[name] is not None
    ]
    if payload.name is not None:
        rule.name = payload.name
    if payload.enabled is not None:
        rule.enabled = payload.enabled
    values = _dump(definition)
    rule.trigger, rule.conditions, rule.action = (
        values["trigger"],
        values["conditions"],
        values["action"],
    )
    previous_owner = rule.owner_id
    if behaviour or agent:
        # The rule now does what this person configured, or what their agent left it doing
        # within its token: it runs with their access.
        rule.owner_id = principal.user_id
    if agent:
        await _require_could_create(session, principal, rule)
        rule.envelope = limits
    if behaviour or payload.enabled or rule.owner_id != previous_owner:
        await _check_enabled_owner(session, rule, definition)
    await _schedule(session, rule, definition)
    await session.flush()
    if behaviour or agent:
        await publications.withdraw(session, rule.id)
    await _emit(
        session,
        "update",
        rule,
        changed=changed,
        agent_token_id=_agent_token(rule),
        previous_owner_id=previous_owner if rule.owner_id != previous_owner else None,
    )
    return rule


async def delete_rule(
    session: AsyncSession, principal: Principal, rule_id: uuid.UUID
) -> list[uuid.UUID]:
    """Delete a rule; returns the pages whose blocks the caller must detach after the commit."""
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    if rule.default_key is not None:
        raise _conflict("default_rule", "A default rule cannot be deleted: disable it instead")
    bindings = list(
        await session.scalars(
            select(AutomationPageBlock)
            .where(AutomationPageBlock.rule_id == rule.id)
            .order_by(AutomationPageBlock.page_id)
        )
    )
    if await session.scalar(
        select(derived.block_inputs.c.rule_id)
        .where(derived.block_inputs.c.rule_id == rule.id, derived.inactive(derived.block_inputs))
        .limit(1)
    ):
        raise _conflict("sources_unreadable", "The sources of this block are unavailable")
    for binding in bindings:
        await _keep_detached_inputs(session, principal, await _lock_block_inputs(session, binding))
    page_ids = [binding.page_id for binding in bindings]
    await _emit(session, "delete", rule)
    await session.delete(rule)
    await session.flush()
    return page_ids


async def restore_default(
    session: AsyncSession, principal: Principal, rule_id: uuid.UUID
) -> AutomationRule:
    permissions.ensure_browser_session(principal)
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    if rule.default_key is None or rule.default_key not in defaults.DEFAULT_RULES:
        raise _conflict("not_default", "This rule is not a default rule")
    defaults.apply_default(rule, rule.default_key, await _time_zone(session, rule.workspace_id))
    rule.owner_id = principal.user_id
    await session.flush()
    await _emit(session, "restore_default", rule)
    return rule


async def take_ownership(
    session: AsyncSession, principal: Principal, rule_id: uuid.UUID
) -> AutomationRule:
    """An admin makes the rule run with their access, for instance when its owner left."""
    permissions.ensure_browser_session(principal)
    rule = (await get_rule(session, principal, rule_id)).rule
    await permissions.require_workspace_access(session, principal, rule.workspace_id, Role.ADMIN)
    await _require_could_create(session, principal, rule)
    previous = rule.owner_id
    rule.owner_id = principal.user_id
    if rule.pause_code in (engine.PAUSE_OWNER, engine.PAUSE_TWO_STEP):
        _unpause(rule)
    await session.flush()
    await _emit(session, "take_ownership", rule, previous_owner_id=previous)
    return rule


async def _require_could_create(
    session: AsyncSession, principal: Principal, rule: AutomationRule
) -> None:
    """The rule runs with its new owner's access: they must be able to create it as it is."""
    if rule.project_id is not None:
        await permissions.require_project_access(session, principal, rule.project_id, Role.EDITOR)
    definition = engine.definition_of(rule)
    action = definition.action
    if action.type == "living_block":
        await pages.get_page(session, principal, action.page_id, Role.EDITOR, in_trash=False)
        for project_id in action.project_ids:
            access = await permissions.get_project_access(session, principal, project_id)
            if access is None or access.workspace_id != rule.workspace_id:
                raise _invalid("unknown_project", "A project to look in is not reachable")
        return
    await _check_references(session, principal, rule.workspace_id, rule.project_id, definition)


def _refuse_revoked_to_agents(rule: AutomationRule) -> None:
    """A rule paused because the token it worked within was revoked is handled by a person:
    no agent changes or resumes it, whatever its token."""
    if rule.paused_at is not None and rule.pause_code == envelope.PAUSE_TOKEN:
        raise _conflict(
            envelope.PAUSE_TOKEN,
            "This rule paused because the access token it was written with was revoked "
            "together with its rules: a person resumes it in Syna",
        )


def _unpause(rule: AutomationRule) -> None:
    rule.paused_at = None
    rule.pause_code = None
    rule.pause_reason = None
    rule.consecutive_failures = 0


async def resume(
    session: AsyncSession, principal: Principal, rule_id: uuid.UUID, *, agent: bool = False
) -> AutomationRule:
    """Resume a paused rule. An agent (``agent``) resumes only a rule of its token's person,
    within the limits of its token as when it changes the rule, and never one paused because
    its agent's token was revoked with its rules: a person resumes it in Syna."""
    limits = await envelope.of(session, principal) if agent else None
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    if agent:
        _refuse_revoked_to_agents(rule)
        if rule.owner_id != principal.user_id:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "automation_rule.owner_required",
                "Only your own rules resume from here: its owner resumes it in Syna",
            )
    if rule.paused_at is None:
        return rule
    if agent:
        await _require_could_create(session, principal, rule)
        rule.envelope = limits
    owner, code, reason = await engine.owner_access(session, rule)
    if owner is None:
        raise _conflict(code, reason)
    if rule.pause_code == engine.PAUSE_BLOCK:
        raise _conflict(
            "block_removed", "The block of this rule is gone: create a new living block"
        )
    if _database_of(rule) or rule.pause_code == engine.PAUSE_DATABASE_MOVED:
        try:
            await _check_moved_database_rule(session, owner, rule)
        except ApiError as exc:
            raise _conflict("database_scope", exc.detail) from exc
    _unpause(rule)
    await _schedule(session, rule, engine.definition_of(rule))
    await session.flush()
    await _emit(session, "resume", rule, agent_token_id=_agent_token(rule))
    return rule


async def remove_agent_limits(
    session: AsyncSession, principal: Principal, rule_id: uuid.UUID
) -> AutomationRule:
    """The owner lets a rule an agent wrote run with their full access, from a browser
    session: never with a token, whose agent would widen its own reach. A rule paused
    because the agent's token no longer authenticates resumes."""
    permissions.ensure_browser_session(principal)
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    if rule.owner_id != principal.user_id:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "automation_rule.owner_required",
            "Only the owner of this rule can remove the limits of the agent",
        )
    if rule.envelope is None:
        return rule
    removed = rule.envelope["token_id"]
    rule.envelope = None
    if rule.pause_code == envelope.PAUSE_TOKEN:
        _unpause(rule)
        await _schedule(session, rule, engine.definition_of(rule))
    await session.flush()
    await publications.withdraw(session, rule.id)
    await _emit(session, "remove_agent_limits", rule, agent_token_id=removed)
    return rule


async def _pause_for_revoked_token(session: AsyncSession, event: events.Event) -> None:
    """A token is revoked together with the rules written with it: they pause at once, and
    their people see why."""
    if not event.metadata.get("stop_automations"):
        return
    if event.target_type != "token" or event.target_id is None:
        return
    await _pause_written_with(
        session, AutomationRule.envelope["token_id"].astext == event.target_id
    )


async def pause_rules_of_agents(session: AsyncSession, user_id: uuid.UUID) -> None:
    """When every credential of a person is revoked, their agents' rules stop too, also those
    whose token is long gone."""
    await _pause_written_with(session, AutomationRule.owner_id == user_id)


async def _pause_written_with(session: AsyncSession, which: ColumnElement[bool]) -> None:
    rules = await session.scalars(
        select(AutomationRule)
        .where(
            which,
            AutomationRule.envelope["token_id"].astext.is_not(None),
            AutomationRule.paused_at.is_(None),
        )
        .order_by(AutomationRule.id)
        .with_for_update()
    )
    for rule in rules:
        assert rule.envelope is not None
        await engine.pause(
            session, rule, envelope.PAUSE_TOKEN, envelope.revoked_reason(rule.envelope)
        )


events.subscribe(_pause_for_revoked_token, actions=["token.revoke"])


async def run_now(session: AsyncSession, principal: Principal, rule_id: uuid.UUID) -> bool:
    """Queue a manual run; False when one is already waiting."""
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    if rule.action.get("operation") == "steps":
        raise _conflict("event_required", "Use the row trigger or try a dry run.")
    if rule.action.get("type") == "webhook":
        # What goes out is what its event matched, never a batch of other items.
        raise _conflict("event_required", "This rule sends on its event only: try a dry run.")
    if not rule.enabled:
        raise _conflict("disabled", "This rule is disabled: enable it first")
    if rule.paused_at is not None:
        raise _conflict("paused", rule.pause_reason or "This rule is paused")
    job = await engine.enqueue_run(
        session,
        rule,
        "manual",
        key=str(uuid.uuid4()),
    )
    return job is not None


async def ask_waiting(
    session: AsyncSession, principal: Principal, rule_id: uuid.UUID, latest: int
) -> None:
    """Have the rule work on the latest of the items that wait for it, or on none."""
    # It spends: a person decides it, not an agent.
    permissions.ensure_browser_session(principal)
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    asked = await gradual.ask(session, rule, _readable_ids(principal, rule.workspace_id), latest)
    await _emit(session, "ask_waiting", rule, items=asked)


async def drop_waiting(session: AsyncSession, principal: Principal, rule_id: uuid.UUID) -> None:
    """Leave alone, as they read now, the items that wait for the rule."""
    permissions.ensure_browser_session(principal)
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    dropped = await gradual.drop(session, rule, _readable_ids(principal, rule.workspace_id))
    await _emit(session, "drop_waiting", rule, items=dropped)


async def _runs_visible(
    session: AsyncSession,
    principal: Principal,
    runs: list[AutomationRun],
    item_rules: Collection[uuid.UUID],
) -> list[AutomationRun]:
    """The runs the caller may know of, by what they can read now.

    A run of an item rule (``item_rules``) on one target is about that target only.
    Any other run read several items: it is known only to who reads every item it
    recorded (``input_ids``), and its target if it has one; a run that recorded
    nothing it read (from before they were recorded) to nobody. Clearance alone
    never stands for reading: private audiences and token options count too.
    """
    items: set[uuid.UUID] = set()
    for run in runs:
        if run.target_id is not None and run.target_type != "page":
            items.add(run.target_id)
        if not (run.rule_id in item_rules and run.target_id is not None):
            items.update(run.input_ids or ())
    references = await resolve_references(session, principal, items) if items else {}
    readable = {
        item_id
        for item_id, reference in references.items()
        if reference.state is ReferenceState.AVAILABLE
    }
    pages_read: dict[uuid.UUID, bool] = {}
    visible = []
    for run in runs:
        single = run.rule_id in item_rules and run.target_id is not None
        if not single and (run.input_ids is None or not set(run.input_ids) <= readable):
            continue
        if run.target_type == "page" and run.target_id is not None:
            if run.target_id not in pages_read:
                found = await pages.find_page(session, principal, run.target_id)
                pages_read[run.target_id] = found is not None and found.page.trashed_at is None
            if not pages_read[run.target_id]:
                continue
        elif run.target_id is not None and run.target_id not in readable:
            continue
        visible.append(run)
    return visible


def run_cursor(run: AutomationRun) -> str:
    return base64.urlsafe_b64encode(f"{run.created_at.isoformat()}|{run.id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        created_at, run_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(created_at), uuid.UUID(run_id)
    except ValueError:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "automation_rule.invalid_cursor",
            "Invalid cursor",
        ) from None


# What each outcome of the history filter selects.
OUTCOMES = {
    "done": RunStatus.SUCCEEDED,
    "skipped": RunStatus.SKIPPED,
    "failed": RunStatus.FAILED,
}
# Runs looked at to fill a page for a caller who may know of some only, in chunks.
HISTORY_CHUNK = 200
HISTORY_SCAN = 2000


async def list_runs(
    session: AsyncSession,
    principal: Principal,
    rule_id: uuid.UUID,
    *,
    limit: int,
    cursor: str | None = None,
    outcome: str | None = None,
) -> tuple[list[AutomationRun], bool]:
    """A page of the runs of a rule the caller may know of, newest first, and whether more follow.

    Only those on what the caller reads now (:func:`_runs_visible`). The next cursor
    comes from the last run they are shown, never from one they are not: a stretch
    of more than ``HISTORY_SCAN`` hidden runs ends their history.
    """
    rule = (await get_rule(session, principal, rule_id, edit=True)).rule
    stmt = select(AutomationRun).where(
        AutomationRun.rule_id == rule.id, AutomationRun.workspace_id == rule.workspace_id
    )
    if outcome is not None:
        stmt = stmt.where(AutomationRun.status == OUTCOMES[outcome])
    item_rules = {rule.id} if rule.action["type"] in ITEM_ACTIONS else set()
    position = _decode_cursor(cursor) if cursor is not None else None
    found: list[AutomationRun] = []
    scanned = 0
    while len(found) <= limit and scanned < HISTORY_SCAN:
        chunk_stmt = stmt
        if position is not None:
            chunk_stmt = chunk_stmt.where(
                tuple_(AutomationRun.created_at, AutomationRun.id) < tuple_(*position)
            )
        chunk = list(
            await session.scalars(
                chunk_stmt.order_by(AutomationRun.created_at.desc(), AutomationRun.id.desc()).limit(
                    HISTORY_CHUNK
                )
            )
        )
        scanned += len(chunk)
        found += await _runs_visible(session, principal, chunk, item_rules)
        if len(chunk) < HISTORY_CHUNK:
            break
        position = (chunk[-1].created_at, chunk[-1].id)
    return found[:limit], len(found) > limit


async def overview(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
) -> AutomationOverview:
    visible = await list_rules(session, principal, workspace_id, project_id=project_id)
    ready = await model_configured(session, workspace_id)
    since = datetime.now(UTC) - timedelta(days=1)
    await permissions.require_workspace_access(session, principal, workspace_id)
    # Activity is counted over the runs the caller may know of, as in the history: a run
    # they cannot know of is left out of every number, totals included.
    ids = [found.rule.id for found in visible]
    item_rules = {found.rule.id for found in visible if found.rule.action["type"] in ITEM_ACTIONS}
    recent: list[AutomationRun] = []
    if ids:
        recent = await _runs_visible(
            session,
            principal,
            list(
                await session.scalars(
                    select(AutomationRun).where(
                        AutomationRun.rule_id.in_(ids), AutomationRun.created_at >= since
                    )
                )
            ),
            item_rules,
        )
    stats: dict[uuid.UUID, dict[str, int]] = {}
    last: dict[uuid.UUID, AutomationRun] = {}
    for run in recent:
        counted = stats.setdefault(run.rule_id, {"runs": 0, "failures": 0})
        counted["runs"] += 1
        counted["failures"] += run.status is RunStatus.FAILED
        if run.rule_id not in last or run.created_at > last[run.rule_id].created_at:
            last[run.rule_id] = run
    for rule_id in set(ids) - last.keys():
        # The latest run the caller may know of, older than a day.
        older = select(AutomationRun).where(
            AutomationRun.rule_id == rule_id, AutomationRun.created_at < since
        )
        chunk = list(
            await session.scalars(
                older.order_by(AutomationRun.created_at.desc(), AutomationRun.id.desc()).limit(
                    HISTORY_CHUNK
                )
            )
        )
        shown = await _runs_visible(session, principal, chunk, item_rules)
        if shown:
            last[rule_id] = shown[0]
    calls: int | None = None
    cost: Decimal | None = None
    caller = await permissions.require_workspace_access(session, principal, workspace_id)
    if caller.role.at_least(Role.ADMIN):
        calls = sum(run.model_calls for run in recent)
        costs = [run.cost_usd for run in recent if run.cost_usd is not None]
        cost = sum(costs, Decimal(0)) if costs else None
    return AutomationOverview(
        model_configured=ready,
        model_calls_24h=calls,
        model_call_budget=engine.DAILY_MODEL_CALLS,
        cost_usd_24h=cost,
        rules=[
            AutomationOverviewRule(
                id=found.rule.id,
                name=found.rule.name,
                project_id=found.rule.project_id,
                action=found.rule.action["type"],
                trigger=found.rule.trigger["type"],
                state=state_of(found.rule, ready),
                is_default=found.rule.default_key is not None,
                last_run_at=last[found.rule.id].created_at if found.rule.id in last else None,
                last_status=last[found.rule.id].status.value if found.rule.id in last else None,
                failures_24h=stats.get(found.rule.id, {}).get("failures", 0),
                runs_24h=stats.get(found.rule.id, {}).get("runs", 0),
            )
            for found in visible
        ],
    )


# --- Living blocks ----------------------------------------------------------------


async def create_living_block(
    session: AsyncSession,
    principal: Principal,
    page_id: uuid.UUID,
    payload: AutomationLivingBlockCreate,
) -> AutomationRule:
    """A rule bound to a block of the page; the caller inserts the block after the commit."""
    permissions.ensure_browser_session(principal)
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    page = found.page
    if page.kind is not PageKind.DOC:
        raise _invalid("living_block_page", "Living blocks live in doc pages")
    # The block is the person's edit of the page: refused before the rule exists.
    await reading.require_writable(session, page.id)
    await locking.require_unlocked(session, page.id)
    if payload.after_block_id is not None and not await living.has_place(
        page.id, payload.after_block_id
    ):
        raise _invalid("block_not_found", "The block to place this one after is not in the page")
    action = RuleLivingBlockAction(
        page_id=page.id,
        instruction=payload.instruction,
        project_ids=payload.project_ids,
        shape=payload.shape,
    )
    definition = _definition(
        payload.trigger.model_dump(), RuleConditions().model_dump(), action.model_dump()
    )
    for project_id in payload.project_ids:
        access = await permissions.get_project_access(session, principal, project_id)
        if access is None or access.workspace_id != page.workspace_id:
            raise _invalid("unknown_project", "A project to look in is not reachable")
    values = _dump(definition)
    rule = AutomationRule(
        workspace_id=page.workspace_id,
        project_id=page.project_id,
        name=payload.name or payload.instruction[:120],
        enabled=True,
        trigger=values["trigger"],
        conditions=values["conditions"],
        action=values["action"],
        owner_id=principal.user_id,
    )
    session.add(rule)
    await session.flush()
    session.add(
        AutomationPageBlock(rule_id=rule.id, workspace_id=page.workspace_id, page_id=page.id)
    )
    await _schedule(session, rule, definition)
    await session.flush()
    await _emit(session, "create", rule, page_id=page.id)
    return rule


async def first_run(session: AsyncSession, rule: AutomationRule) -> None:
    await engine.enqueue_run(
        session,
        rule,
        "manual",
        key=str(uuid.uuid4()),
    )


async def list_living_blocks(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID
) -> list[AutomationLivingBlockOut]:
    found = await pages.get_page(session, principal, page_id)
    rows = (
        await session.execute(
            pages.visible_pages(principal)
            .with_only_columns(AutomationPageBlock, AutomationRule, Page.state)
            .join(AutomationPageBlock, AutomationPageBlock.page_id == Page.id)
            .join(AutomationRule, AutomationRule.id == AutomationPageBlock.rule_id)
            .where(Page.id == page_id)
            .order_by(AutomationPageBlock.created_at)
        )
    ).all()
    ready = await model_configured(session, found.page.workspace_id)
    states = (
        living.block_states(
            rows[0].state,
            {row.AutomationPageBlock.rule_id: row.AutomationPageBlock.state for row in rows},
        )
        if rows
        else {}
    )
    hidden = set(await session.scalars(derived.hidden_rules(page_id)))
    cited = {
        source
        for binding, _, _ in rows
        if binding.suspended_content is None and binding.rule_id not in hidden
        for source in binding.source_ids
    }
    references = await resolve_references(session, principal, cited)
    blocks = []
    for binding, rule, _ in rows:
        sources = []
        for source in (
            binding.source_ids
            if binding.suspended_content is None and binding.rule_id not in hidden
            else ()
        ):
            reference = references[source]
            title = None
            if reference.state is ReferenceState.AVAILABLE and reference.item is not None:
                # A fact has no title: its statement stands for it.
                title = reference.item.title or reference.item.body[:200]
            sources.append(
                AutomationBlockSource(item_id=source, state=reference.state.value, title=title)
            )
        blocks.append(
            AutomationLivingBlockOut(
                rule_id=rule.id,
                page_id=binding.page_id,
                name=rule.name,
                instruction=rule.action.get("instruction"),
                action=rule.action["type"],
                shape=(
                    # A block from before shapes existed leaves the choice to its refresh.
                    rule.action.get("shape", shapes.AUTO)
                    if rule.action["type"] == "living_block"
                    else None
                ),
                state=state_of(rule, ready),
                content_state="pending" if rule.id in hidden else states.get(rule.id, "pending"),
                generated_at=binding.generated_at
                if binding.suspended_content is None and binding.rule_id not in hidden
                else None,
                sources=sources,
            )
        )
    return blocks


async def _lock_block_inputs(session, binding):
    """Lock inputs before the binding, in the same order as a source withdrawal."""
    from syna.memory.models import MemoryItem

    inputs = set(binding.input_ids) | set(binding.source_ids)
    if inputs:
        await session.execute(
            select(MemoryItem.id)
            .where(MemoryItem.id.in_(inputs))
            .order_by(MemoryItem.id)
            .with_for_update(read=True)
        )
    locked = await session.get(
        AutomationPageBlock, binding.id, with_for_update=True, populate_existing=True
    )
    if locked is None or not (set(locked.input_ids) | set(locked.source_ids)) <= inputs:
        raise _conflict("block_changed", "The block changed while detaching. Try again.")
    return locked


async def _keep_detached_inputs(session, principal, binding):
    from syna.ask.provenance import Provenance, marked, private_projects, readable_by_id
    from syna.automations import provenance

    # A previously restricted input can still be readable by the person detaching.
    await provenance.recheck(session, [binding])
    inputs = {*binding.input_ids, *binding.source_ids}
    placement = Provenance()
    inputs.update(await dependencies.inherited_inputs(session, [binding.id], placement))
    placement.add(*(await readable_by_id(session, principal, inputs)).values())
    await dependencies.record(
        session,
        binding.workspace_id,
        "page",
        binding.page_id,
        inputs,
        provenance=marked(placement, await private_projects(session, principal.user_id)).dump(),
    )
    await dependencies.replace_block(session, binding, ())
    await session.flush()


async def detach_living_block(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID, rule_id: uuid.UUID
) -> AutomationRule:
    """Stop a rule writing into a page; the caller detaches the block after the commit.

    A living block's rule has nothing left to do and is deleted. A digest is
    disabled, so that it does not create a new page for the project.
    """
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    binding = await session.scalar(
        select(AutomationPageBlock).where(
            AutomationPageBlock.page_id == found.page.id, AutomationPageBlock.rule_id == rule_id
        )
    )
    if binding is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "living_block.not_found", "This page has no such block"
        )
    binding = await _lock_block_inputs(session, binding)
    inputs = {*binding.input_ids, *binding.source_ids}
    references = await resolve_references(session, principal, inputs)
    if any(reference.state is not ReferenceState.AVAILABLE for reference in references.values()):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "living_block.sources_unreadable",
            "This block was made from content you cannot read: only someone who can read all "
            "of it can detach it",
        )
    rule = await session.get(AutomationRule, rule_id)
    assert rule is not None
    await _emit(session, "detach_block", rule, page_id=page_id)
    await _keep_detached_inputs(session, principal, binding)
    await session.delete(binding)
    if rule.action.get("type") == "living_block":
        await session.delete(rule)
    else:
        rule.enabled = False
        rule.next_run_at = None
    await session.flush()
    return rule


async def detach_blocks(rule_id: uuid.UUID, page_ids: list[uuid.UUID]) -> None:
    for page_id in page_ids:
        await living.detach_block(page_id, rule_id)
