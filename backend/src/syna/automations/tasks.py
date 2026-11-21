"""Runs of rules, the schedule and the default rules of older workspaces."""

import logging
import uuid
from datetime import datetime

from syna import jobs
from syna.automations import engine, triggers
from syna.automations.models import AutomationRule
from syna.db import SessionLocal

logger = logging.getLogger(__name__)


@jobs.task(engine.RUN_TASK, retries=4)
async def run_rule(
    *,
    rule_id: str,
    trigger: str,
    revision: int | None = None,
    item_id: str | None = None,
    page_id: str | None = None,
    key: str | None = None,
    scheduled_at: str | None = None,
) -> None:
    """Run a rule once. Retried with backoff only after a provider error that may pass.

    A run spans several transactions and locks nothing in between: its rule may be
    deleted meanwhile (with its workspace). What fails then (a row written that is
    gone) ends the run as for a rule that no longer exists; with the rule still there,
    any failure is raised.
    """
    # Older jobs stored the occurrence in the key, except for batch continuations.
    if (
        revision is None
        and trigger == "schedule"
        and scheduled_at is None
        and key is not None
        and not key.startswith("continue:")
    ):
        scheduled_at = key
    try:
        occurrence = datetime.fromisoformat(scheduled_at) if scheduled_at is not None else None
    except ValueError:
        return
    try:
        await engine.run_rule(
            rule_id=uuid.UUID(rule_id),
            revision=revision,
            trigger=trigger,
            item_id=uuid.UUID(item_id) if item_id else None,
            page_id=uuid.UUID(page_id) if page_id else None,
            key=key,
            scheduled_at=occurrence,
        )
    except Exception:
        async with SessionLocal() as session:
            if await session.get(AutomationRule, uuid.UUID(rule_id)) is not None:
                raise
        logger.info("Rule %s was deleted while it ran", rule_id)


@jobs.periodic("automations.tick", cron="* * * * *")
async def tick() -> None:
    """Enqueue the scheduled rules that are due, give older workspaces their default rules
    and run again what a dead worker left running."""
    async with SessionLocal() as session:
        await triggers.ensure_missing_defaults(session)
        await triggers.enqueue_due(session)
        await engine.recover_abandoned(session)
        await session.commit()
