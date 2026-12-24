"""The owner of a rule hears when Syna stops it: its work ends without an error anywhere."""

import uuid
from collections.abc import Collection

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions, weblinks
from syna.automations.models import AutomationRule
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import Principal
from syna.workspaces.models import Workspace

PAUSED = "automation_paused"
RULE = "automation_rule"


class _RuleSource:
    """A rule, for its owner only."""

    name = RULE

    def tenancy(self) -> Select:
        return select(AutomationRule.id, AutomationRule.workspace_id, AutomationRule.project_id)

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        reached = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
        projects = permissions.access_scope(principal).subquery()
        return select(AutomationRule.id).where(
            AutomationRule.owner_id == principal.user_id,
            AutomationRule.workspace_id.in_(select(reached.c.workspace_id)),
            or_(
                AutomationRule.project_id.is_(None),
                AutomationRule.project_id.in_(select(projects.c.project_id)),
            ),
        )

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found = set()
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=True)
            if await session.scalar(
                self.readable(principal, workspace_id).where(AutomationRule.id == source_id)
            ):
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, registry.Rendered]:
        rules = {
            rule_id: registry.Rendered(
                place=name, excerpt=None, path=weblinks.automation(workspace, rule_id)
            )
            for rule_id, name, workspace in await session.execute(
                self.readable(principal, None)
                .add_columns(AutomationRule.name, Workspace.slug)
                .join(Workspace, Workspace.id == AutomationRule.workspace_id)
                .where(AutomationRule.id.in_({item.source_id for item in notifications}))
            )
        }
        return {item.id: rules[item.source_id] for item in notifications if item.source_id in rules}


registry.register_source(_RuleSource())


@registry.on("automation_rule.pause")
async def _paused(session: AsyncSession, event: events.Event) -> list[registry.Notice]:
    rule = await session.get(AutomationRule, uuid.UUID(str(event.target_id)))
    if rule is None or rule.owner_id is None or rule.paused_at is None:
        return []
    return [
        registry.Notice(
            kind=PAUSED,
            workspace_id=rule.workspace_id,
            user_ids=[rule.owner_id],
            source=registry.Ref(RULE, rule.id),
            # One for each time it stops.
            target=registry.Ref(
                "automation_pause", uuid.uuid5(rule.id, rule.paused_at.isoformat())
            ),
        )
    ]
