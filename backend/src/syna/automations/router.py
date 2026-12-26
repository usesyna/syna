"""Automation rules, their runs, the workspace overview and living blocks."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from syna import errors, permissions
from syna.auth.principal import PrincipalDep
from syna.automations import defaults, engine, living, service, webhooks
from syna.automations.models import AutomationRule, AutomationWebhook
from syna.automations.schemas import (
    AutomationDryRun,
    AutomationDryRunRequest,
    AutomationLivingBlockCreate,
    AutomationLivingBlockOut,
    AutomationMatches,
    AutomationOverview,
    AutomationRuleCreate,
    AutomationRuleDraft,
    AutomationRuleDryRunRequest,
    AutomationRuleOut,
    AutomationRuleUpdate,
    AutomationRunOut,
    AutomationRunPage,
    AutomationRunQueued,
    AutomationWaitingAsk,
    AutomationWebhookCreate,
    AutomationWebhookDeliveryOut,
    AutomationWebhookOut,
    AutomationWebhookUpdate,
    RowAutomationChangeOut,
)
from syna.db import SessionDep
from syna.memory.schemas import MemoryItemOut, rule_ids_of
from syna.permissions import Principal
from syna.workspaces import people

router = APIRouter(tags=["automations"])


async def _out(session: SessionDep, principal: Principal, rule_id: uuid.UUID) -> AutomationRuleOut:
    found = await service.get_rule(session, principal, rule_id)
    [out] = await service.rules_out(session, principal, found.rule.workspace_id, [found])
    return out


async def _matches(
    session: SessionDep, rule: AutomationRule, principal: Principal, limit: int
) -> AutomationMatches:
    items = await engine.recent_matches(session, rule, principal, limit)
    names = await service.readable_rule_names(
        session, principal, {rule_id for item in items for rule_id in rule_ids_of(item)}
    )
    authors = await people.authors(session, principal, items)
    return AutomationMatches(
        items=[
            MemoryItemOut.of(item, author_name=author, rule_names=names)
            for item, author in zip(items, authors, strict=True)
        ]
    )


# --- Rules --------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/automation-rules", responses=errors.responses(404))
async def list_automation_rules(
    workspace_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    project_id: uuid.UUID | None = None,
) -> list[AutomationRuleOut]:
    """The rules on content the caller can read; default rules first.

    With `project_id`, the rules that act in that project: its own, and the
    workspace-wide rules not limited to other projects. A project the caller
    cannot reach is not found. The default rules of a workspace created before
    automations existed are created on first use.
    """
    await permissions.require_workspace_access(session, principal, workspace_id)
    if await defaults.ensure_defaults(session, workspace_id):
        await session.commit()
    rules = await service.list_rules(session, principal, workspace_id, project_id=project_id)
    return await service.rules_out(session, principal, workspace_id, rules)


@router.post(
    "/workspaces/{workspace_id}/automation-rules",
    status_code=status.HTTP_201_CREATED,
    responses=errors.responses(404, 422),
)
async def create_automation_rule(
    workspace_id: uuid.UUID,
    payload: AutomationRuleCreate,
    principal: PrincipalDep,
    session: SessionDep,
) -> AutomationRuleOut:
    """Create a rule: editors for a project, admins for the whole workspace.

    The rule runs with the caller's access, checked again on every run: from a browser
    session, not with an access token.
    """
    rule = await service.create_rule(session, principal, workspace_id, payload)
    await session.commit()
    return await _out(session, principal, rule.id)


@router.post(
    "/workspaces/{workspace_id}/automation-rules/dry-run",
    responses=errors.responses(404, 409, 422, 429),
)
async def dry_run_unsaved_automation_rule(
    workspace_id: uuid.UUID,
    payload: AutomationRuleDryRunRequest,
    principal: PrincipalDep,
    session: SessionDep,
) -> AutomationDryRun:
    """Show what a rule that is not saved yet would write, like the dry run of a saved rule.

    Needs what creating the rule needs, from a browser session: the caller would be its
    owner. The model is called and its usage counted against the daily budget; no rule, run
    or audit event is recorded.
    """
    rule = await service.draft_rule(session, principal, workspace_id, payload)
    return await engine.dry_run(session, rule, principal, payload.item_id, saved=False)


@router.post(
    "/workspaces/{workspace_id}/automation-rules/matches", responses=errors.responses(404, 409, 422)
)
async def matches_of_unsaved_automation_rule(
    workspace_id: uuid.UUID,
    payload: AutomationRuleDraft,
    principal: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> AutomationMatches:
    """The latest items a rule that is not saved yet would match, to see examples.

    Needs what creating the rule needs, from a browser session. Only items the caller can
    read appear.
    """
    rule = await service.draft_rule(session, principal, workspace_id, payload)
    return await _matches(session, rule, principal, limit)


@router.get("/workspaces/{workspace_id}/automation-overview", responses=errors.responses(404))
async def get_automation_overview(
    workspace_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    project_id: uuid.UUID | None = None,
) -> AutomationOverview:
    """Rules the caller can see with their last run and failures, and the model budget.

    With `project_id`, only the rules that act in that project, as in the list.
    """
    return await service.overview(session, principal, workspace_id, project_id=project_id)


@router.get("/automation-rules/{rule_id}", responses=errors.responses(404))
async def get_automation_rule(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationRuleOut:
    return await _out(session, principal, rule_id)


@router.patch("/automation-rules/{rule_id}", responses=errors.responses(404, 422))
async def update_automation_rule(
    rule_id: uuid.UUID, payload: AutomationRuleUpdate, principal: PrincipalDep, session: SessionDep
) -> AutomationRuleOut:
    """Change a rule. Changing what it does makes it run with the caller's access."""
    await service.update_rule(session, principal, rule_id, payload)
    await session.commit()
    return await _out(session, principal, rule_id)


@router.delete(
    "/automation-rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=errors.responses(404, 409),
)
async def delete_automation_rule(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Delete a rule (not a default one). The blocks it wrote become ordinary content."""
    page_ids = await service.delete_rule(session, principal, rule_id)
    await session.commit()
    await service.detach_blocks(rule_id, page_ids)


@router.post("/automation-rules/{rule_id}/restore-default", responses=errors.responses(404, 409))
async def restore_automation_rule_default(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationRuleOut:
    await service.restore_default(session, principal, rule_id)
    await session.commit()
    return await _out(session, principal, rule_id)


@router.post("/automation-rules/{rule_id}/take-ownership", responses=errors.responses(404))
async def take_automation_rule_ownership(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationRuleOut:
    """An admin makes the rule run with their access; a rule paused because its owner
    lost access resumes."""
    await service.take_ownership(session, principal, rule_id)
    await session.commit()
    return await _out(session, principal, rule_id)


@router.post(
    "/automation-rules/{rule_id}/remove-agent-limits", responses=errors.responses(403, 404)
)
async def remove_automation_rule_agent_limits(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationRuleOut:
    """The owner of a rule an agent wrote lets it run with their full access, beyond the
    limits of the agent's token (`agent_limits`); a rule paused because that token was
    revoked with its rules resumes. From a browser session only: an access token is refused (403
    `auth.session_required`), and so is anyone but the owner (403
    `automation_rule.owner_required`)."""
    await service.remove_agent_limits(session, principal, rule_id)
    await session.commit()
    return await _out(session, principal, rule_id)


@router.post("/automation-rules/{rule_id}/resume", responses=errors.responses(404, 409))
async def resume_automation_rule(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationRuleOut:
    await service.resume(session, principal, rule_id)
    await session.commit()
    return await _out(session, principal, rule_id)


@router.post(
    "/automation-rules/{rule_id}/run",
    status_code=status.HTTP_202_ACCEPTED,
    responses=errors.responses(404, 409),
)
async def run_automation_rule(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationRunQueued:
    """Run now: item rules process what changed since their last run, page rules refresh."""
    queued = await service.run_now(session, principal, rule_id)
    await session.commit()
    return AutomationRunQueued(rule_id=rule_id, queued=queued)


@router.put("/automation-rules/{rule_id}/waiting-items", responses=errors.responses(403, 404))
async def ask_for_waiting_items(
    rule_id: uuid.UUID,
    payload: AutomationWaitingAsk,
    principal: PrincipalDep,
    session: SessionDep,
) -> AutomationRuleOut:
    """Have the rule work on items it has not worked on (`waiting`), a few at a time.

    They came with a large import, or when the model calls of the day were spent. Each takes
    about one model call. For people who can change the rule, from a browser session; only the
    items the caller can read are asked for.
    """
    await service.ask_waiting(session, principal, rule_id, payload.latest)
    await session.commit()
    return await _out(session, principal, rule_id)


@router.delete("/automation-rules/{rule_id}/waiting-items", responses=errors.responses(403, 404))
async def leave_waiting_items(
    rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationRuleOut:
    """Leave the waiting items alone: the rule works on one of them, by itself or in a run
    asked by hand, only once its text changes."""
    await service.drop_waiting(session, principal, rule_id)
    await session.commit()
    return await _out(session, principal, rule_id)


@router.post("/automation-rules/{rule_id}/dry-run", responses=errors.responses(404, 409, 422, 429))
async def dry_run_automation_rule(
    rule_id: uuid.UUID,
    payload: AutomationDryRunRequest,
    principal: PrincipalDep,
    session: SessionDep,
) -> AutomationDryRun:
    """Show what the rule would write, on an item for item rules, without saving anything.

    The model is called (and its usage recorded); nothing else changes.
    """
    found = await service.get_rule(session, principal, rule_id, edit=True)
    return await engine.dry_run(session, found.rule, principal, payload.item_id)


@router.get("/automation-rules/{rule_id}/matches", responses=errors.responses(404, 409, 422))
async def matches_of_automation_rule(
    rule_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> AutomationMatches:
    """The latest items the rule matches (its trigger and conditions), newest first.

    For people who can change the rule. Only items both the caller and the rule's owner
    can read appear, since the rule acts with its owner's access.
    """
    found = await service.get_rule(session, principal, rule_id, edit=True)
    return await _matches(session, found.rule, principal, limit)


@router.get("/automation-rules/{rule_id}/runs", responses=errors.responses(404, 422))
async def list_automation_runs(
    rule_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    outcome: Annotated[
        Literal["done", "skipped", "failed"] | None,
        Query(description="Only runs that ended this way; running ones show without a filter."),
    ] = None,
) -> AutomationRunPage:
    """The runs of a rule, newest first, a page at a time: counts only, never content."""
    runs, more = await service.list_runs(
        session, principal, rule_id, limit=limit, cursor=cursor, outcome=outcome
    )
    return AutomationRunPage(
        items=[AutomationRunOut.model_validate(run, from_attributes=True) for run in runs],
        next_cursor=service.run_cursor(runs[-1]) if more else None,
    )


# --- Living blocks ----------------------------------------------------------------


@router.get("/pages/{page_id}/living-blocks", responses=errors.responses(404))
async def list_living_blocks(
    page_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[AutomationLivingBlockOut]:
    """The blocks of the page kept up to date by rules: when and from what they were made."""
    return await service.list_living_blocks(session, principal, page_id)


async def _withdraw(session: SessionDep, principal: Principal, rule_id: uuid.UUID) -> None:
    await session.rollback()
    await service.delete_rule(session, principal, rule_id)
    await session.commit()


@router.post(
    "/pages/{page_id}/living-blocks",
    status_code=status.HTTP_201_CREATED,
    responses=errors.responses(404, 409, 413, 422),
)
async def create_living_block(
    page_id: uuid.UUID,
    payload: AutomationLivingBlockCreate,
    principal: PrincipalDep,
    session: SessionDep,
) -> AutomationRuleOut:
    """Add a block to the page that a rule keeps answering, and fill it now.

    It goes after `after_block_id`, at the start (`at_start`) or, by default, at the end.
    """
    rule = await service.create_living_block(session, principal, page_id, payload)
    await session.commit()
    # The room writes the block in its own transaction: a rule whose block could not go in
    # is taken back before anything runs it.
    try:
        placed = await living.place_block(
            page_id,
            rule.id,
            after=payload.after_block_id,
            at_start=payload.at_start,
            editor_id=principal.user_id,
        )
    except errors.ApiError:
        await _withdraw(session, principal, rule.id)
        raise
    if placed is not True:
        await _withdraw(session, principal, rule.id)
        if placed == "too_large":
            raise errors.ApiError(
                status.HTTP_413_CONTENT_TOO_LARGE, "page.too_large", "The page would be too large"
            )
        raise errors.ApiError(status.HTTP_404_NOT_FOUND, "page.not_found", "Page not found.")
    await service.first_run(session, rule)
    await session.commit()
    return await _out(session, principal, rule.id)


@router.post(
    "/pages/{page_id}/living-blocks/{rule_id}/detach",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=errors.responses(404),
)
async def detach_living_block(
    page_id: uuid.UUID, rule_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """The block becomes ordinary content of the page and the rule stops writing it."""
    await service.detach_living_block(session, principal, page_id, rule_id)
    await session.commit()
    await living.detach_block(page_id, rule_id)


@router.get("/databases/{database_id}/automation-rules", responses=errors.responses(404))
async def list_database_automation_rules(
    database_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[AutomationRuleOut]:
    from syna.databases.access import get_database

    found = await get_database(session, principal, database_id)
    ready = await service.model_configured(session, found.page.workspace_id)
    return [
        service.rule_out(rule, ready)
        for rule in await service.list_rules(
            session, principal, found.page.workspace_id, database_id=database_id
        )
    ]


@router.post(
    "/database-rows/{row_id}/buttons/{property_id}/click",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=errors.responses(404, 409),
)
async def click_database_row_button(
    row_id: uuid.UUID, property_id: str, principal: PrincipalDep, session: SessionDep
) -> None:
    from syna import events
    from syna.databases.access import get_database, get_row
    from syna.databases.properties import PropertyType, Schema
    from syna.errors import ApiError
    from syna.pages.service import lock_tree

    permissions.ensure_browser_session(principal)
    row = await get_row(session, principal, row_id, permissions.Role.EDITOR)
    await lock_tree(session, row.page.project_id)
    row = await get_row(session, principal, row_id, permissions.Role.EDITOR)
    found = await get_database(session, principal, row.database_id, permissions.Role.EDITOR)
    prop = Schema(found.database.properties).get(property_id)
    if prop is None or prop.type is not PropertyType.BUTTON:
        raise ApiError(404, "database_property.not_found", "Button property not found.")
    await events.emit(
        session,
        "database_row.click_button",
        workspace_id=row.page.workspace_id,
        target_type="database_row",
        target_id=row_id,
        actor_user_id=principal.user_id,
        metadata={"database_id": found.id, "property_id": property_id},
        payload={
            "database_id": found.id,
            "property": property_id,
            "version": uuid.uuid4().hex[:16],
        },
    )
    await session.commit()


@router.get("/database-rows/{row_id}/automation-history", responses=errors.responses(404))
async def list_database_row_automation_history(
    row_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[RowAutomationChangeOut]:
    from syna.automations.row_history import history

    return await history(session, principal, row_id)


@router.post(
    "/database-rows/{row_id}/automation-history/{change_id}/{decision}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=errors.responses(404, 409),
)
async def review_database_row_automation_change(
    row_id: uuid.UUID,
    change_id: uuid.UUID,
    decision: Literal["confirm", "dismiss", "undo"],
    principal: PrincipalDep,
    session: SessionDep,
) -> None:
    from syna.automations.row_history import review

    await review(session, principal, row_id, change_id, decision)
    await session.commit()


# --- Webhooks -----------------------------------------------------------------


async def _webhook_out(
    session: SessionDep, webhook: AutomationWebhook, secret: str | None = None
) -> AutomationWebhookOut:
    return webhooks.webhook_out(
        webhook, rule_count=await webhooks.rule_count(session, webhook.id), secret=secret
    )


@router.get("/workspaces/{workspace_id}/automation-webhooks", responses=errors.responses(403, 404))
async def list_automation_webhooks(
    workspace_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[AutomationWebhookOut]:
    """The webhooks rules can send to: admins only."""
    found = await webhooks.list_webhooks(session, principal, workspace_id)
    return [await _webhook_out(session, webhook) for webhook in found]


@router.post(
    "/workspaces/{workspace_id}/automation-webhooks",
    status_code=status.HTTP_201_CREATED,
    responses=errors.responses(403, 404, 409, 422),
)
async def create_automation_webhook(
    workspace_id: uuid.UUID,
    payload: AutomationWebhookCreate,
    principal: PrincipalDep,
    session: SessionDep,
) -> AutomationWebhookOut:
    """An address outside Syna that rules send signed requests to: admins only.

    It carries only content of its project (or of any project when none is given), at
    or below `level_rank` (at most the caller's clearance), never content of a private
    audience. The answer carries the signing secret, shown once. Requests carry
    `X-Syna-Delivery`, `X-Syna-Event`, `X-Syna-Timestamp` and `X-Syna-Signature`
    (`sha256=` and the hex HMAC-SHA256 of `<timestamp>.<raw body>` keyed with the secret).

    Needs a browser session and, with two-step verification on, a recent second step.
    Audited with what it may send.
    """
    webhook, secret = await webhooks.create_webhook(session, principal, workspace_id, payload)
    await session.commit()
    return await _webhook_out(session, webhook, secret)


@router.patch("/automation-webhooks/{webhook_id}", responses=errors.responses(403, 404, 409, 422))
async def update_automation_webhook(
    webhook_id: uuid.UUID,
    payload: AutomationWebhookUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> AutomationWebhookOut:
    """Rename a webhook, change its address or its level. A new address or a lower level
    drops the requests still waiting; changing either needs a browser session and a recent
    second step."""
    webhook = await webhooks.update_webhook(session, principal, webhook_id, payload)
    await session.commit()
    return await _webhook_out(session, webhook)


@router.delete(
    "/automation-webhooks/{webhook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=errors.responses(403, 404, 409),
)
async def delete_automation_webhook(
    webhook_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Delete a webhook no rule sends to (409 `automation_webhook.in_use` otherwise)."""
    await webhooks.delete_webhook(session, principal, webhook_id)
    await session.commit()


@router.post("/automation-webhooks/{webhook_id}/secret", responses=errors.responses(403, 404))
async def rotate_automation_webhook_secret(
    webhook_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationWebhookOut:
    """A new signing secret, shown once: requests are signed with it from now on."""
    webhook, secret = await webhooks.rotate_secret(session, principal, webhook_id)
    await session.commit()
    return await _webhook_out(session, webhook, secret)


@router.post("/automation-webhooks/{webhook_id}/resume", responses=errors.responses(403, 404))
async def resume_automation_webhook(
    webhook_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationWebhookOut:
    """Send again after an automatic pause. What happened meanwhile is not sent."""
    webhook = await webhooks.resume(session, principal, webhook_id)
    await session.commit()
    return await _webhook_out(session, webhook)


@router.post("/automation-webhooks/{webhook_id}/test", responses=errors.responses(403, 404))
async def send_automation_webhook_test(
    webhook_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AutomationWebhookDeliveryOut:
    """Send a `ping` now (`{"type": "ping", "workspace_id", "webhook_id"}`), also while
    paused, and tell how it went."""
    delivery = await webhooks.send_test(session, principal, webhook_id)
    await session.commit()
    return webhooks.delivery_out(delivery)


@router.get("/automation-webhooks/{webhook_id}/deliveries", responses=errors.responses(403, 404))
async def list_automation_webhook_deliveries(
    webhook_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AutomationWebhookDeliveryOut]:
    """The latest requests sent to the webhook, newest first: status, attempts, last answer
    code and error. Never their content."""
    deliveries = await webhooks.list_deliveries(session, principal, webhook_id, limit=limit)
    return [webhooks.delivery_out(delivery) for delivery in deliveries]
