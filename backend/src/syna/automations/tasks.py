"""Runs of rules, the schedule and the default rules of older workspaces."""

import uuid

from syna import jobs
from syna.automations import engine, triggers
from syna.db import SessionLocal


@jobs.task(engine.RUN_TASK, retries=4)
async def run_rule(
    *,
    rule_id: str,
    trigger: str,
    item_id: str | None = None,
    page_id: str | None = None,
    key: str | None = None,
) -> None:
    """Run a rule once. Retried with backoff only after a provider error that may pass."""
    await engine.run_rule(
        rule_id=uuid.UUID(rule_id),
        trigger=trigger,
        item_id=uuid.UUID(item_id) if item_id else None,
        page_id=uuid.UUID(page_id) if page_id else None,
        key=key,
    )


@jobs.periodic("automations.tick", cron="* * * * *")
async def tick() -> None:
    """Enqueue the scheduled rules that are due, give older workspaces their default rules
    and run again what a dead worker left running."""
    async with SessionLocal() as session:
        await triggers.enqueue_due(session)
        await triggers.ensure_missing_defaults(session)
        await engine.recover_abandoned(session)
        await session.commit()
