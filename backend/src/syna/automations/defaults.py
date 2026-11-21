"""The rules every workspace starts with: the built-in behaviours, editable.

They are created with the workspace (``workspace.create``), and for workspaces
that existed before by the periodic tick and when rules are listed. A default
rule can be edited, disabled and restored, not deleted, so that it is never
created again behind its owner's back. Its owner is the first owner of the
workspace.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import AutomationRule
from syna.automations.schedule import next_run_at
from syna.automations.schemas import (
    RuleClassifyAction,
    RuleConditions,
    RuleDefinition,
    RuleDigestAction,
    RuleExtractFactsAction,
    RuleMemoryTrigger,
    RuleScheduleTrigger,
    RuleSummariseAction,
)
from syna.messaging.mirror import SOURCE_TYPE as CONVERSATIONS
from syna.workspaces.models import Role, Workspace, WorkspaceMember
from syna.workspaces.settings import get_settings

STARTER_LABELS = [
    "decision",
    "incident",
    "bug",
    "feature request",
    "question",
    "meeting notes",
    "how-to",
    "announcement",
]


@dataclass(frozen=True, slots=True)
class DefaultRule:
    name: str
    enabled: bool
    definition: RuleDefinition


# Conversations are mirrored into the memory message after message: the defaults leave
# them out, so that chatting never calls the model. A rule of the workspace can include them.
DEFAULT_RULES: dict[str, DefaultRule] = {
    "summarise_long_items": DefaultRule(
        "Summarise long items",
        True,
        RuleDefinition(
            trigger=RuleMemoryTrigger(),
            conditions=RuleConditions(kinds=["source"], exclude_source_types=[CONVERSATIONS]),
            action=RuleSummariseAction(),
        ),
    ),
    "extract_facts": DefaultRule(
        "Extract facts from imported items",
        True,
        RuleDefinition(
            trigger=RuleMemoryTrigger(),
            # Imported: from connections, the ingest API and uploads, not notes written here.
            conditions=RuleConditions(
                kinds=["source"], exclude_source_types=["manual", CONVERSATIONS]
            ),
            action=RuleExtractFactsAction(),
        ),
    ),
    "classify_by_type": DefaultRule(
        "Classify by type",
        True,
        RuleDefinition(
            trigger=RuleMemoryTrigger(events=["created"]),
            conditions=RuleConditions(kinds=["source"], exclude_source_types=[CONVERSATIONS]),
            action=RuleClassifyAction(labels=STARTER_LABELS),
        ),
    ),
    # Disabled: it creates a page in every project.
    "weekly_digest": DefaultRule(
        "Weekly digest per project",
        False,
        RuleDefinition(
            trigger=RuleScheduleTrigger(every="weekly", weekday="monday", time="08:00"),
            action=RuleDigestAction(per_project=True),
        ),
    ),
}


def definition_json(definition: RuleDefinition) -> dict:
    return definition.model_dump(mode="json")


def is_edited(rule: AutomationRule) -> bool:
    default = DEFAULT_RULES.get(rule.default_key or "")
    if default is None:
        return False
    stored = {"trigger": rule.trigger, "conditions": rule.conditions, "action": rule.action}
    current = definition_json(RuleDefinition.model_validate(stored))
    return rule.name != default.name or current != definition_json(default.definition)


def apply_default(rule: AutomationRule, key: str) -> None:
    """Set a rule to the default it was created from."""
    default = DEFAULT_RULES[key]
    values = definition_json(default.definition)
    rule.name = default.name
    rule.enabled = default.enabled
    rule.trigger, rule.conditions, rule.action = (
        values["trigger"],
        values["conditions"],
        values["action"],
    )


def _next(definition: RuleDefinition, time_zone: str) -> datetime | None:
    if isinstance(definition.trigger, RuleScheduleTrigger):
        return next_run_at(definition.trigger, time_zone, datetime.now(UTC))
    return None


async def first_owner(session: AsyncSession, workspace_id: uuid.UUID) -> uuid.UUID | None:
    return await session.scalar(
        select(WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == Role.OWNER)
        .order_by(WorkspaceMember.created_at)
        .limit(1)
    )


async def ensure_defaults(
    session: AsyncSession, workspace_id: uuid.UUID, owner_id: uuid.UUID | None = None
) -> int:
    """Create the default rules a workspace lacks; returns how many were created."""
    present = set(
        await session.scalars(
            select(AutomationRule.default_key).where(
                AutomationRule.workspace_id == workspace_id,
                AutomationRule.default_key.is_not(None),
            )
        )
    )
    missing = [key for key in DEFAULT_RULES if key not in present]
    if not missing:
        return 0
    workspace = await session.get(
        Workspace, workspace_id, populate_existing=True, with_for_update={"read": True}
    )
    if workspace is None:
        return 0
    time_zone = get_settings(workspace).time_zone
    owner_id = owner_id or await first_owner(session, workspace_id)
    rows = []
    for key in missing:
        default = DEFAULT_RULES[key]
        values = definition_json(default.definition)
        rows.append(
            {
                "workspace_id": workspace_id,
                "name": default.name,
                "enabled": default.enabled,
                "trigger": values["trigger"],
                "conditions": values["conditions"],
                "action": values["action"],
                "owner_id": owner_id,
                "default_key": key,
                "next_run_at": _next(default.definition, time_zone) if default.enabled else None,
            }
        )
    result = await session.execute(
        insert(AutomationRule)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["workspace_id", "default_key"])
        .returning(AutomationRule.id)
    )
    return len(result.all())
