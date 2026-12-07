"""Automation rules of the sample company and a living block, through the automations service.

The default rules come with the workspace. These are added on top: they run as
their author, and without a model they wait ("waiting for a model") without
recording anything; the living block stays in its pending state until a model
fills it.
"""

from syna.automations import living
from syna.automations import service as automations
from syna.automations.schemas import AutomationLivingBlockCreate, AutomationRuleCreate
from syna.sample.content import SampleContext


async def add_rules(context: SampleContext) -> None:
    session = context.session
    data = context.data["automations"]
    for spec in data["rules"]:
        payload = AutomationRuleCreate.model_validate(
            {
                "name": spec["name"],
                "project_id": context.projects[spec["project"]],
                "enabled": spec.get("enabled", True),
                "trigger": spec["trigger"],
                "conditions": spec.get("conditions", {}),
                "action": spec["action"],
            }
        )
        await automations.create_rule(
            session, context.principal(spec["by"]), context.workspace.id, payload
        )
    for spec in data["living_blocks"]:
        page_id = context.pages[spec["page"]]
        rule = await automations.create_living_block(
            session,
            context.principal(spec["by"]),
            page_id,
            AutomationLivingBlockCreate.model_validate(
                {
                    "name": spec["name"],
                    "instruction": spec["instruction"],
                    "trigger": spec["trigger"],
                }
            ),
        )
        # As the endpoint does: the rule exists before its block is written into the page.
        await session.commit()
        await living.insert_block(page_id, rule.id, editor_id=context.user(spec["by"]))
        await automations.first_run(session, rule)
