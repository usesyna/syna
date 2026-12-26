"""Runs of rules, the schedule and the default rules of older workspaces."""

import logging
import uuid

from sqlalchemy import select

from syna import jobs
from syna.automations import engine, gradual, publications, triggers
from syna.automations.models import AutomationRule
from syna.db import SessionLocal
from syna.pages import mirror
from syna.pages.models import Page

logger = logging.getLogger(__name__)


@jobs.task(engine.RUN_TASK, retries=4)
async def run_rule(
    *,
    rule_id: str,
    trigger: str,
    item_id: str | None = None,
    page_id: str | None = None,
    key: str | None = None,
    revision: int | None = None,
) -> None:
    """Run a rule once. Retried with backoff only after a provider error that may pass.

    A run spans several transactions and locks nothing in between: its rule may be
    deleted meanwhile (with its workspace). What fails then (a row written that is
    gone) ends the run as for a rule that no longer exists; with the rule still there,
    any failure is raised.
    """
    try:
        await engine.run_rule(
            rule_id=uuid.UUID(rule_id),
            trigger=trigger,
            item_id=uuid.UUID(item_id) if item_id else None,
            page_id=uuid.UUID(page_id) if page_id else None,
            key=key,
            revision=revision,
        )
    except Exception:
        async with SessionLocal() as session:
            if await session.get(AutomationRule, uuid.UUID(rule_id)) is not None:
                raise
        logger.info("Rule %s was deleted while it ran", rule_id)


@jobs.task(publications.PUBLISH_TASK, retries=4)
async def publish_draft(*, publication_id: str) -> None:
    """Publish an approved draft whose approval ended before its outcome; nothing when it
    is finished already."""
    await publications.finish(uuid.UUID(publication_id))


@jobs.task(triggers.REPLAY_IMPORT_TASK, retries=4)
async def replay_imported_row(*, page_id: str, runs: list[tuple[str, int, str, str]]) -> None:
    """Queue the creation event's matched rules in the transaction that mirrors the row."""
    row_id = uuid.UUID(page_id)
    async with SessionLocal() as session:
        if not await mirror.sync_page(session, row_id):
            tenancy = (
                await session.execute(
                    select(Page.workspace_id, Page.project_id).where(Page.id == row_id)
                )
            ).one_or_none()
            if tenancy is not None:
                await jobs.enqueue(
                    session,
                    triggers.REPLAY_IMPORT_TASK,
                    idempotency_key=engine.deferred_key_prefix(*tenancy) + f"import:{row_id}",
                    delay=engine.INACTIVE_RETRY_DELAY,
                    page_id=row_id,
                    runs=runs,
                )
                await session.commit()
            return
        for rule_id, revision, trigger, key in runs:
            rule = await session.get(AutomationRule, uuid.UUID(rule_id))
            if rule is not None and rule.definition_revision == revision:
                await engine.enqueue_run(session, rule, trigger, page_id=row_id, key=key)
        await session.commit()


@jobs.periodic("automations.tick", cron="* * * * *")
async def tick() -> None:
    """Enqueue the scheduled rules that are due and the next items someone asked for, give
    older workspaces their default rules, run again what a dead worker left running and close
    the drafts past their deadline."""
    async with SessionLocal() as session:
        await triggers.enqueue_due(session)
        await gradual.release(session)
        await triggers.ensure_missing_defaults(session)
        await engine.recover_abandoned(session)
        await publications.expire_due(session)
        await session.commit()
