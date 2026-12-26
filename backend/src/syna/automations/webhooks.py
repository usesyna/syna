"""Outgoing webhooks: an automation action that sends signed requests to an address outside Syna.

Admins create a webhook for the workspace or for one project, with the most
confidential level whose content it may carry (``/automation-webhooks``). A rule
with the ``webhook`` action (or a ``webhook`` step of a row rule) records a
delivery for each item it matches; a background job sends it as a ``POST`` with
a JSON body::

    {"id": "<delivery id>", "type": "rule.matched", "at": "<ISO 8601>",
     "workspace_id": "<id>", "webhook_id": "<id>",
     "rule": {"id": "<id>", "trigger": "memory_item"},
     "item": {"id": "<id>", "project_id": "<id>",
              "page_id": "<id of a page or row>", "external_id": "<id in its source>",
              ...the fields chosen in the rule},
     "row": {"id": "<id>", "database_id": "<id>",
             "properties": [{"id": "...", "name": "...", "type": "...", "value": "..."}]}}

Besides the ids, only what the rule chose: ``rule_name`` adds ``rule.name``,
``kind`` and ``level_rank`` add them to ``item``, and the fields of the item go in
``item`` under their names. ``row`` is there for a step of a row rule, with only
the properties chosen in it.
A test request has the type ``ping`` and no ``rule``, ``item`` or ``row``.

Headers, as for the events of a bot (``syna.messaging.outgoing``):
``X-Syna-Delivery`` (the same on every retry), ``X-Syna-Event``,
``X-Syna-Timestamp`` (Unix seconds of the attempt) and ``X-Syna-Signature``
(``sha256=`` and the hex HMAC-SHA256, keyed with the webhook's secret, of
``<timestamp>.`` followed by the raw body).

Delivery is at least once: an attempt whose outcome could not be recorded (the
server stopped, its transaction failed) is made again with the same id. Receivers
keep the first request of each ``X-Syna-Delivery`` and ignore the others.

What goes out
-------------
* Ids, and only the fields the rule chose.
* Nothing of an item above the webhook's level, outside its project, or of a
  private audience: the run counts it as ``skipped: confidentiality``.
* Rules that send to a webhook are created, changed and owned by admins, and run
  on their event only (never on demand). On every attempt, under locks that make
  a revocation wait for the request, the owner must still be an admin who reads
  the item, the rule unchanged, and what was recorded what the item (and row)
  gives now, at a level the webhook and the owner still reach: otherwise the
  delivery is dropped with its content.
* The address of a webhook stays out of the server's logs but for its host.

Sending: through ``syna.net`` (https on public addresses, unless the operator
allows the host in ``SYNA_CONNECTOR_ALLOWED_HOSTS``; no redirects), the answer's
body is never read, a 2xx is a success. Otherwise the delivery is retried after
each delay of :data:`BACKOFF`, then marked failed. After
:data:`PAUSE_AFTER_FAILURES` failed attempts in a row over at least
:data:`PAUSE_AFTER` the webhook is paused with the reason; what waits is dropped
and the rules skip it (``webhook_paused``) until an admin resumes it.

The delivery log keeps the type, status, attempts, last answer code and a
plain-language error for :data:`LOG_RETENTION`, never the content.
"""

import json
import logging
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, status
from sqlalchemy import Row, cast, func, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import hmac_sha256

from syna import crypto, events, jobs, net, permissions
from syna.auth import two_step
from syna.automations.models import (
    NAME_INDEX,
    AutomationRule,
    AutomationWebhook,
    AutomationWebhookDelivery,
    WebhookDeliveryStatus,
)
from syna.automations.schemas import (
    WEBHOOK_FIELDS,
    AutomationWebhookCreate,
    AutomationWebhookDeliveryOut,
    AutomationWebhookOut,
    AutomationWebhookUpdate,
    RowWebhookStep,
    RuleWebhookAction,
)
from syna.config import get_settings
from syna.databases.models import DatabaseRow
from syna.db import SessionLocal
from syna.errors import ApiError, raise_on_unique
from syna.memory.access import get_readable
from syna.memory.errors import ItemNotFound
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.workspaces.models import ConfidentialityLevel, Project

DELIVER_TASK = "automations.deliver_webhook"
EVENT = "rule.matched"
SEND_TIMEOUT = 10.0
# The wait before each retry: six attempts over about three hours.
BACKOFF = (
    timedelta(seconds=30),
    timedelta(minutes=2),
    timedelta(minutes=10),
    timedelta(minutes=30),
    timedelta(hours=2),
)
MAX_ATTEMPTS = len(BACKOFF) + 1
PAUSE_AFTER_FAILURES = 10
PAUSE_AFTER = timedelta(hours=1)
LOG_RETENTION = timedelta(days=7)
SECRET_PREFIX = "syna_whsec_"
# The longest body of an item a request carries.
MAX_BODY_CHARS = 20_000

_ERROR_LENGTH = 300


# Set while a request to a webhook is made: see :class:`_HideAddress`.
_sending: ContextVar[bool] = ContextVar("automation_webhook_sending", default=False)


class _HideAddress(logging.Filter):
    """The address of a webhook may carry a secret in its path or query: the HTTP client
    logs each request it makes with its address, which keeps only the host here."""

    def filter(self, record: logging.LogRecord) -> bool:
        if _sending.get() and isinstance(record.args, tuple):
            record.args = tuple(_hidden(arg) for arg in record.args)
        return True


def _hidden(arg: object) -> object:
    if isinstance(arg, httpx.URL) or (
        isinstance(arg, str) and arg.startswith(("http://", "https://"))
    ):
        url = httpx.URL(str(arg))
        port = f":{url.port}" if url.port else ""
        return f"{url.scheme}://{url.host}{port}/[hidden]"
    return arg


logging.getLogger("httpx").addFilter(_HideAddress())


def allowlist() -> net.Allowlist:
    return net.Allowlist.parse(get_settings().connector_allowed_hosts)


def client() -> httpx.AsyncClient:
    """The HTTP client of every attempt (replaced in tests)."""
    return net.guarded_client(allowlist(), timeout=httpx.Timeout(SEND_TIMEOUT))


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The value of ``X-Syna-Signature`` for a body sent at ``timestamp``."""
    return "sha256=" + hmac_sha256(secret, timestamp.encode() + b"." + body)


def uses_webhook(action: dict[str, Any]) -> bool:
    """Whether a stored action sends to a webhook, itself or in one of its row steps."""
    return action.get("type") == "webhook" or any(
        step.get("type") == "webhook" for step in action.get("steps") or []
    )


def within(webhook: AutomationWebhook, item: MemoryItem) -> bool:
    """Whether the item may go out through the webhook: its workspace and project, at or
    below its level, and not of a private audience."""
    return (
        item.workspace_id == webhook.workspace_id
        and item.level_rank <= webhook.level_rank
        and item.audience_id is None
        and webhook.project_id in (None, item.project_id)
    )


# --- Errors -----------------------------------------------------------------


def _name_taken() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT, "automation_webhook.name_taken", "A webhook has this name"
    )


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "automation_webhook.not_found", "Webhook not found")


def _invalid(code: str, detail: str) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, f"automation_webhook.{code}", detail)


# --- Configuration ----------------------------------------------------------


async def _ensure_confirmed(session: AsyncSession, principal: Principal) -> None:
    """Where the requests go decides who reads what leaves Syna: a person at a browser with,
    when they use two-step verification, a recent second step."""
    permissions.ensure_browser_session(principal)
    await two_step.ensure_recently_confirmed(session, principal)


async def _check_url(url: str) -> None:
    """A new address: allowed by the destination rules now, and well formed."""
    try:
        await net.check_destination(url, allow=allowlist())
    except net.BlockedDestination as exc:
        raise _invalid("url_blocked", str(exc)) from None
    except ValueError:
        # A port out of range or a broken IPv6 authority.
        raise _invalid("url_invalid", "The address is not a valid URL") from None


def _host(url: str) -> str:
    """The host of an address, for the audit: whatever the destination rules say of it now."""
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


async def _check_level(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, level_rank: int
) -> str:
    """The name of the level, which must exist and be within the admin's own clearance."""
    name = await session.scalar(
        select(ConfidentialityLevel.name).where(
            ConfidentialityLevel.workspace_id == workspace_id,
            ConfidentialityLevel.rank == level_rank,
        )
    )
    if name is None:
        raise _invalid("unknown_level", "This level does not exist in the workspace")
    access = await permissions.require_workspace_access(session, principal, workspace_id)
    if level_rank > access.clearance_rank:
        raise _invalid("level_above_clearance", "A webhook cannot send above your own clearance")
    return name


async def _reach(
    session: AsyncSession, webhook: AutomationWebhook, level_name: str
) -> dict[str, Any]:
    """What the webhook may send, for the audit: its level and the projects of its scope."""
    projects = select(Project.id).where(Project.workspace_id == webhook.workspace_id)
    if webhook.project_id is not None:
        projects = projects.where(Project.id == webhook.project_id)
    return {
        "level_rank": webhook.level_rank,
        "level_name": level_name,
        "project_ids": sorted(str(project) for project in await session.scalars(projects)),
        "private_audiences": False,
    }


async def _emit(
    session: AsyncSession, action: str, webhook: AutomationWebhook, **metadata: object
) -> None:
    """Audited, without the address's path or the secret."""
    await events.emit(
        session,
        action,
        workspace_id=webhook.workspace_id,
        target_type="automation_webhook",
        target_id=webhook.id,
        metadata={"name": webhook.name, "project_id": webhook.project_id, **metadata},
    )


def _new_secret() -> str:
    from syna.security import new_token

    return new_token(SECRET_PREFIX)


async def rule_count(session: AsyncSession, webhook_id: uuid.UUID) -> int:
    """How many rules send to the webhook."""
    return len(await _rules_using(session, webhook_id))


async def _rules_using(session: AsyncSession, webhook_id: uuid.UUID) -> list[uuid.UUID]:
    value = str(webhook_id)
    rows = await session.scalars(
        select(AutomationRule.id).where(
            or_(
                AutomationRule.action["webhook_id"].astext == value,
                AutomationRule.action["steps"].op("@>")(
                    cast([{"type": "webhook", "webhook_id": value}], JSONB)
                ),
            )
        )
    )
    return list(rows)


def webhook_out(
    webhook: AutomationWebhook, *, rule_count: int, secret: str | None = None
) -> AutomationWebhookOut:
    return AutomationWebhookOut(
        id=webhook.id,
        workspace_id=webhook.workspace_id,
        project_id=webhook.project_id,
        name=webhook.name,
        url=webhook.url,
        level_rank=webhook.level_rank,
        active=webhook.paused_at is None,
        paused_at=webhook.paused_at,
        pause_reason=webhook.pause_reason,
        failing_since=webhook.failing_since,
        failure_count=webhook.failure_count,
        rule_count=rule_count,
        created_by_id=webhook.created_by_id,
        created_at=webhook.created_at,
        updated_at=webhook.updated_at,
        secret=secret,
    )


def delivery_out(delivery: AutomationWebhookDelivery) -> AutomationWebhookDeliveryOut:
    return AutomationWebhookDeliveryOut(
        id=delivery.id,
        rule_id=delivery.rule_id,
        event_type=delivery.event_type,
        status=delivery.status.value,
        attempts=delivery.attempts,
        response_status=delivery.response_status,
        error=delivery.error,
        created_at=delivery.created_at,
        last_attempt_at=delivery.last_attempt_at,
        next_attempt_at=delivery.next_attempt_at,
        delivered_at=delivery.delivered_at,
    )


async def list_webhooks(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[AutomationWebhook]:
    await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    rows = await session.scalars(
        select(AutomationWebhook)
        .where(AutomationWebhook.workspace_id == workspace_id)
        .order_by(func.lower(AutomationWebhook.name), AutomationWebhook.id)
    )
    return list(rows)


async def get_webhook(
    session: AsyncSession, principal: Principal, webhook_id: uuid.UUID, *, lock: bool = False
) -> AutomationWebhook:
    """A webhook of a workspace the caller administers (404 otherwise)."""
    webhook = await session.get(
        AutomationWebhook, webhook_id, populate_existing=True, with_for_update=lock or None
    )
    if webhook is None:
        raise _not_found()
    access = await permissions.get_workspace_access(session, principal, webhook.workspace_id)
    if access is None:
        raise _not_found()
    if not access.role.at_least(Role.ADMIN):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.role_required",
            "Managing webhooks requires the admin role",
            params={"role": "admin"},
        )
    return webhook


async def _name_free(
    session: AsyncSession, workspace_id: uuid.UUID, name: str, except_id: uuid.UUID | None = None
) -> None:
    taken = select(AutomationWebhook.id).where(
        AutomationWebhook.workspace_id == workspace_id,
        func.lower(AutomationWebhook.name) == name.lower(),
    )
    if except_id is not None:
        taken = taken.where(AutomationWebhook.id != except_id)
    if await session.scalar(taken) is not None:
        raise _name_taken()


async def create_webhook(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    payload: AutomationWebhookCreate,
) -> tuple[AutomationWebhook, str]:
    """A new webhook and its secret, shown once. Audited with what it may send."""
    await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    await _ensure_confirmed(session, principal)
    if payload.project_id is not None:
        project = await session.get(Project, payload.project_id)
        if project is None or project.workspace_id != workspace_id:
            raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
        await permissions.require_project_access(session, principal, payload.project_id)
    level_name = await _check_level(session, principal, workspace_id, payload.level_rank)
    await _check_url(payload.url)
    await _name_free(session, workspace_id, payload.name)
    secret = _new_secret()
    webhook = AutomationWebhook(
        workspace_id=workspace_id,
        project_id=payload.project_id,
        name=payload.name,
        url=payload.url,
        secret=crypto.encrypt(secret),
        level_rank=payload.level_rank,
        created_by_id=principal.user_id,
    )
    session.add(webhook)
    # Another request may take the name meanwhile.
    with raise_on_unique({NAME_INDEX: _name_taken}):
        await session.flush()
    await _emit(
        session,
        "automation_webhook.create",
        webhook,
        host=_host(webhook.url),
        reach=await _reach(session, webhook, level_name),
    )
    return webhook, secret


async def _drop_pending(session: AsyncSession, webhook: AutomationWebhook, reason: str) -> None:
    """Drop what waits. A delivery an attempt holds is left to it: a change of the webhook
    waits for that attempt (:func:`attempt`), and a pause made by another attempt does not,
    the next attempt of that delivery drops it."""
    waiting = (
        select(AutomationWebhookDelivery.id)
        .where(
            AutomationWebhookDelivery.webhook_id == webhook.id,
            AutomationWebhookDelivery.status == WebhookDeliveryStatus.PENDING,
        )
        .with_for_update(skip_locked=True)
    )
    await session.execute(
        update(AutomationWebhookDelivery)
        .where(AutomationWebhookDelivery.id.in_(waiting.scalar_subquery()))
        .values(
            status=WebhookDeliveryStatus.DROPPED, payload=None, next_attempt_at=None, error=reason
        )
        .execution_options(synchronize_session=False)
    )


async def update_webhook(
    session: AsyncSession,
    principal: Principal,
    webhook_id: uuid.UUID,
    payload: AutomationWebhookUpdate,
) -> AutomationWebhook:
    """Rename it, send to another address, or change its level. A new address or a lower
    level drops what waits; what it may send now is audited.

    Who sends to another address or at another level decides who reads what the webhook
    carries: the level it then has must be within their own clearance, and its project
    within their reach, even when only the address changes."""
    webhook = await get_webhook(session, principal, webhook_id, lock=True)
    changes: dict[str, Any] = {}
    if payload.name is not None and payload.name != webhook.name:
        await _name_free(session, webhook.workspace_id, payload.name, except_id=webhook.id)
        changes["name"] = {"from": webhook.name, "to": payload.name}
    reach_changed = False
    new_url = payload.url is not None and payload.url != webhook.url
    new_level = payload.level_rank is not None and payload.level_rank != webhook.level_rank
    if new_url or new_level:
        await _ensure_confirmed(session, principal)
        if webhook.project_id is not None:
            await permissions.require_project_access(session, principal, webhook.project_id)
        level_rank = payload.level_rank if payload.level_rank is not None else webhook.level_rank
        await _check_level(session, principal, webhook.workspace_id, level_rank)
    if new_url:
        assert payload.url is not None
        await _check_url(payload.url)
        changes["host"] = {"from": _host(webhook.url), "to": _host(payload.url)}
        await _drop_pending(session, webhook, "Not sent: the address of the webhook changed")
        webhook.url = payload.url
    if new_level:
        assert payload.level_rank is not None
        if payload.level_rank < webhook.level_rank:
            await _drop_pending(session, webhook, "Not sent: the level of the webhook was lowered")
        changes["level_rank"] = {"from": webhook.level_rank, "to": payload.level_rank}
        webhook.level_rank = payload.level_rank
        reach_changed = True
    if not changes:
        return webhook
    if "name" in changes:
        # Set last: the queries above would write it before the check of its uniqueness.
        webhook.name = changes["name"]["to"]
    with raise_on_unique({NAME_INDEX: _name_taken}):
        await session.flush()
    extra: dict[str, Any] = {}
    if reach_changed:
        level_name = await session.scalar(
            select(ConfidentialityLevel.name).where(
                ConfidentialityLevel.workspace_id == webhook.workspace_id,
                ConfidentialityLevel.rank == webhook.level_rank,
            )
        )
        extra["reach"] = await _reach(session, webhook, level_name or "")
    await _emit(session, "automation_webhook.update", webhook, changes=changes, **extra)
    return webhook


async def delete_webhook(
    session: AsyncSession, principal: Principal, webhook_id: uuid.UUID
) -> None:
    """Delete a webhook no rule sends to; its log goes with it."""
    webhook = await get_webhook(session, principal, webhook_id, lock=True)
    if await _rules_using(session, webhook.id):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "automation_webhook.in_use",
            "Rules send to this webhook: change or delete them first",
        )
    await _emit(session, "automation_webhook.delete", webhook, host=_host(webhook.url))
    await session.delete(webhook)
    await session.flush()


async def rotate_secret(
    session: AsyncSession, principal: Principal, webhook_id: uuid.UUID
) -> tuple[AutomationWebhook, str]:
    """A new secret: requests are signed with it from now on."""
    webhook = await get_webhook(session, principal, webhook_id, lock=True)
    await _ensure_confirmed(session, principal)
    secret = _new_secret()
    webhook.secret = crypto.encrypt(secret)
    await session.flush()
    await _emit(session, "automation_webhook.rotate_secret", webhook)
    return webhook, secret


async def resume(
    session: AsyncSession, principal: Principal, webhook_id: uuid.UUID
) -> AutomationWebhook:
    """Send again after a pause; what happened meanwhile is not sent."""
    webhook = await get_webhook(session, principal, webhook_id, lock=True)
    permissions.ensure_browser_session(principal)
    if webhook.paused_at is None:
        return webhook
    webhook.paused_at = webhook.pause_reason = webhook.failing_since = None
    webhook.failure_count = 0
    await session.flush()
    await _emit(session, "automation_webhook.resume", webhook)
    return webhook


async def list_deliveries(
    session: AsyncSession, principal: Principal, webhook_id: uuid.UUID, *, limit: int
) -> list[AutomationWebhookDelivery]:
    webhook = await get_webhook(session, principal, webhook_id)
    rows = await session.scalars(
        select(AutomationWebhookDelivery)
        .where(AutomationWebhookDelivery.webhook_id == webhook.id)
        .order_by(AutomationWebhookDelivery.created_at.desc(), AutomationWebhookDelivery.id)
        .limit(limit)
    )
    return list(rows)


# --- Rules ------------------------------------------------------------------


async def check_rule(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_ids: set[uuid.UUID],
    action: RuleWebhookAction,
    *,
    min_level_rank: int | None = None,
) -> AutomationWebhook:
    """A rule sending to a webhook is an admin's, and stays within what the webhook may send:
    ``project_ids`` are where the rule's content comes from (none: anywhere).

    The webhook is key-share locked until the transaction ends: a deletion, which checks
    that no rule sends to it, waits for the rule to be saved."""
    await permissions.require_workspace_access(session, principal, workspace_id, Role.ADMIN)
    webhook = await session.get(
        AutomationWebhook,
        action.webhook_id,
        with_for_update={"read": True, "key_share": True},
        populate_existing=True,
    )
    if webhook is None or webhook.workspace_id != workspace_id:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "automation_rule.unknown_webhook",
            "The webhook must belong to this workspace",
        )
    if webhook.project_id is not None and (not project_ids or project_ids - {webhook.project_id}):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "automation_rule.webhook_scope",
            "This webhook sends only content of its project: limit the rule to that project",
            params={"reason": "project"},
        )
    if min_level_rank is not None and min_level_rank > webhook.level_rank:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "automation_rule.webhook_scope",
            "The webhook's level is below every item this rule matches",
            params={"reason": "level"},
        )
    return webhook


def _item_part(item: MemoryItem, fields: list[str], body: str | None = None) -> dict[str, Any]:
    """The ids of the item and the chosen fields. ``body``: the text to send instead of the
    item's (a row's own text, as its mirror holds every value of the row too)."""
    part: dict[str, Any] = {"id": str(item.id), "project_id": str(item.project_id)}
    if item.kind is MemoryKind.PAGE and item.external_id:
        part["page_id"] = item.external_id
    elif item.kind is MemoryKind.SOURCE and item.external_id:
        part["external_id"] = item.external_id
    values: dict[str, Any] = {
        "kind": item.kind.value,
        "level_rank": item.level_rank,
        "title": item.title,
        "url": item.url,
        "source_type": item.source_type,
        "item_type": item.item_type,
        "author_name": item.author_name,
        "occurred_at": item.occurred_at.isoformat() if item.occurred_at else None,
        "labels": list(item.labels),
        "summary": item.summary,
        "body": (item.body or "" if body is None else body)[:MAX_BODY_CHARS],
    }
    for name in fields:
        if name in values:
            part[name] = values[name]
    return part


def payload_of(
    rule: AutomationRule,
    trigger: str,
    webhook: AutomationWebhook,
    item: MemoryItem,
    action: RuleWebhookAction,
    row: dict[str, Any] | None = None,
    body: str | None = None,
) -> dict[str, Any]:
    """The body of a request, without its delivery id and time."""
    fields = list(action.fields)
    rule_part: dict[str, Any] = {"id": str(rule.id), "trigger": trigger}
    if "rule_name" in fields:
        rule_part["name"] = rule.name
    payload: dict[str, Any] = {
        "type": EVENT,
        "workspace_id": str(webhook.workspace_id),
        "webhook_id": str(webhook.id),
        "rule": rule_part,
        "item": _item_part(item, fields, body),
    }
    if row is not None:
        payload["row"] = row
    return payload


async def send_for(
    ctx: Any,
    item: MemoryItem,
    *,
    step: RowWebhookStep | None = None,
    index: int | None = None,
    row: dict[str, Any] | None = None,
    body: str | None = None,
    preview: dict[str, Any] | None = None,
) -> None:
    """Record a delivery of the item for the run (``actions.RunContext``), when it may go out.

    A row step gives the row's part of the request, the row's own text (``body``) and, in a
    dry run, the preview of the row, which shows the request of each of its steps.

    The delivery is part of the run's transaction: a run done again records it once.
    """
    action: RuleWebhookAction = step or ctx.action
    # Key-share locked: a change of its address or level, or its deletion, waits for the run.
    webhook = await ctx.session.get(
        AutomationWebhook, action.webhook_id, with_for_update={"read": True, "key_share": True}
    )
    if webhook is None or webhook.workspace_id != ctx.workspace.id:
        from syna.automations.actions import ActionFailed

        raise ActionFailed("The webhook this rule sends to no longer exists")
    if webhook.paused_at is not None:
        ctx.skip("webhook_paused")
        return
    ctx.read += 1
    # As the item is now, not as the run loaded it.
    await ctx.session.refresh(item)
    if not within(webhook, item):
        ctx.skip("confidentiality")
        return
    from syna.automations.actions import unasked

    if await unasked(ctx, item):
        ctx.skip("written_by_agent")
        return
    payload = payload_of(ctx.rule, ctx.definition.trigger.type, webhook, item, action, row, body)
    if ctx.dry_run:
        if preview is not None:
            preview.setdefault("webhooks", []).append({"step": index, "payload": payload})
        else:
            ctx.preview["webhook_payload"] = payload
        ctx.written += 1
        return
    key = f"{ctx.run_id}:{item.id}" + (f":{index}" if index is not None else "")
    if ctx.row_deadline is not None:
        key += f":{ctx.row_deadline}"
    delivery_id = await ctx.session.scalar(
        insert(AutomationWebhookDelivery)
        .values(
            webhook_id=webhook.id,
            rule_id=ctx.rule.id,
            item_id=item.id,
            rule_revision=ctx.rule.definition_revision,
            level_rank=item.level_rank,
            key=key[:200],
            event_type=EVENT,
            payload=payload,
            status=WebhookDeliveryStatus.PENDING,
            next_attempt_at=func.now(),
        )
        .on_conflict_do_nothing(index_elements=["key"])
        .returning(AutomationWebhookDelivery.id)
    )
    if delivery_id is None:
        ctx.skip("duplicate")
        return
    await _enqueue(ctx.session, delivery_id)
    ctx.written += 1


async def _enqueue(
    session: AsyncSession, delivery_id: uuid.UUID, delay: timedelta | None = None
) -> None:
    await jobs.enqueue(
        session,
        DELIVER_TASK,
        idempotency_key=f"webhook-delivery:{delivery_id}",
        delay=delay,
        delivery_id=delivery_id,
    )


# --- Sending ----------------------------------------------------------------


def _body(delivery: AutomationWebhookDelivery, payload: dict[str, Any]) -> bytes:
    envelope = {
        "id": str(delivery.id),
        "at": datetime.now(UTC).isoformat(),
        **payload,
    }
    return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode()


async def _send(
    webhook: AutomationWebhook, delivery: AutomationWebhookDelivery, payload: dict[str, Any]
) -> tuple[int | None, str | None]:
    """One attempt: ``(status of the answer, error in plain language or None)``.

    The scheme and host are checked against the destination rules as they are now (an
    operator may have stopped allowing plain http to the host), the addresses again when
    the connection is made."""
    try:
        net.check_url(webhook.url, allow=allowlist())
    except net.BlockedDestination as exc:
        return None, str(exc)
    except ValueError:
        return None, "The address is not a valid URL"
    body = _body(delivery, payload)
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Syna-Webhooks/1",
        "X-Syna-Delivery": str(delivery.id),
        "X-Syna-Event": delivery.event_type,
        "X-Syna-Timestamp": timestamp,
        "X-Syna-Signature": sign(crypto.decrypt(webhook.secret), timestamp, body),
    }
    sending = _sending.set(True)
    try:
        async with (
            client() as http,
            http.stream("POST", webhook.url, content=body, headers=headers) as response,
        ):
            code = response.status_code
    except net.BlockedDestination:
        return None, "The address points into a private network: nothing is sent there"
    except httpx.TimeoutException:
        return None, f"The address did not answer within {int(SEND_TIMEOUT)} seconds"
    except (httpx.HTTPError, OSError):
        return None, "The address could not be reached"
    finally:
        _sending.reset(sending)
    if 200 <= code < 300:
        return code, None
    if 300 <= code < 400:
        return code, f"The address answered with a redirect ({code}), which is not followed"
    return code, f"The address answered with the status {code}"


async def _undeliverable(
    session: AsyncSession, webhook: AutomationWebhook, delivery: AutomationWebhookDelivery
) -> str | None:
    """Why the delivery may no longer go out, checked with the owner's access as it is now,
    under the locks of :func:`_lock`."""
    from syna.automations import engine

    if webhook.paused_at is not None:
        return "Not sent: the webhook is paused"
    rule = await session.get(AutomationRule, delivery.rule_id) if delivery.rule_id else None
    if rule is None:
        return "Not sent: the rule was deleted"
    if not rule.enabled or rule.paused_at is not None:
        return "Not sent: the rule was turned off or paused"
    if rule.definition_revision != delivery.rule_revision:
        # Another webhook, other fields or another action: what was recorded is not what
        # the rule sends now.
        return "Not sent: the rule was changed"
    owner, _, _ = await engine.owner_access(session, rule)
    if owner is None:
        return "Not sent: the owner of the rule can no longer run it"
    # What leaves Syna is for admins to decide, whatever the rule does now.
    access = await permissions.get_workspace_access(session, owner, rule.workspace_id)
    if access is None or not access.role.at_least(Role.ADMIN):
        return "Not sent: the owner of the rule is no longer an admin"
    if delivery.item_id is None:
        return "Not sent: the item was deleted"
    try:
        item = await get_readable(session, owner, delivery.item_id)
    except (ItemNotFound, HTTPException):
        return "Not sent: the owner of the rule can no longer read the item"
    if not within(webhook, item):
        return "Not sent: the item is no longer within what the webhook may send"
    # What was recorded, at the level it had then: the item may have been lowered since.
    level = delivery.level_rank if delivery.level_rank is not None else item.level_rank
    if level > webhook.level_rank or level > access.clearance_rank:
        return "Not sent: the item was recorded at a level no longer within reach"
    if not await _recorded_as_now(session, owner, webhook, delivery, item):
        return "Not sent: the item changed since"
    return None


async def _recorded_as_now(
    session: AsyncSession,
    owner: Principal,
    webhook: AutomationWebhook,
    delivery: AutomationWebhookDelivery,
    item: MemoryItem,
) -> bool:
    """Whether what the delivery carries is what the item, and the row of a row step, would
    give now: a body redacted, a value changed or a property deleted since is not sent."""
    from syna.automations import row_steps

    payload = delivery.payload or {}
    recorded = payload.get("item") or {}
    fields = [name for name in recorded if name in WEBHOOK_FIELDS]
    body = None
    if (row := payload.get("row")) is not None:
        now = await row_steps.webhook_row_now(
            session,
            owner,
            uuid.UUID(row["id"]),
            [prop["id"] for prop in row.get("properties", [])],
        )
        if now is None:
            return False
        part, body, page = now
        if part != row or page.audience_id is not None or page.level_rank > webhook.level_rank:
            return False
    return _item_part(item, fields, body) == recorded


async def _pause(session: AsyncSession, webhook: AutomationWebhook, error: str) -> None:
    since = f"{webhook.failing_since:%Y-%m-%d %H:%M} UTC" if webhook.failing_since else "a while"
    webhook.paused_at = datetime.now(UTC)
    webhook.pause_reason = (
        f"Paused after {webhook.failure_count} failed attempts in a row since {since}. "
        f"Last error: {error}"
    )[:_ERROR_LENGTH]
    await _drop_pending(session, webhook, "Not sent: the webhook was paused")
    await session.flush()
    await _emit(session, "automation_webhook.pause", webhook, failures=webhook.failure_count)


async def _settle(
    session: AsyncSession,
    webhook: AutomationWebhook,
    delivery: AutomationWebhookDelivery,
    code: int | None,
    error: str | None,
) -> None:
    """Record an attempt and decide what comes next."""
    now = datetime.now(UTC)
    delivery.attempts += 1
    delivery.last_attempt_at = now
    delivery.response_status = code
    delivery.error = error[:_ERROR_LENGTH] if error else None
    if error is None:
        delivery.status = WebhookDeliveryStatus.DELIVERED
        delivery.delivered_at = now
        delivery.payload = None
        delivery.next_attempt_at = None
        webhook.failure_count = 0
        webhook.failing_since = None
        await session.flush()
        return
    webhook.failure_count += 1
    webhook.failing_since = webhook.failing_since or now
    if delivery.attempts >= MAX_ATTEMPTS:
        delivery.status = WebhookDeliveryStatus.FAILED
        delivery.payload = None
        delivery.next_attempt_at = None
    else:
        delay = BACKOFF[delivery.attempts - 1]
        delivery.next_attempt_at = now + delay
        await _enqueue(session, delivery.id, delay)
    await session.flush()
    if webhook.failure_count >= PAUSE_AFTER_FAILURES and now - webhook.failing_since >= PAUSE_AFTER:
        await _pause(session, webhook, delivery.error or "")


def _drop(delivery: AutomationWebhookDelivery, reason: str) -> None:
    delivery.status = WebhookDeliveryStatus.DROPPED
    delivery.payload = None
    delivery.next_attempt_at = None
    delivery.error = reason


async def _lock(session: AsyncSession, found: Row[Any]) -> AutomationWebhook | None:
    """Share-lock what an attempt checks, in the order a publication of a rule locks it: the
    tenancy, the rule, the webhook, the grants of the rule's owner, then the row and its page
    and the item. A privacy change of the item or row, a demotion of the owner, a change of
    the rule or of the webhook waits for the attempt. None while the workspace is in the
    trash: the delivery waits for its restore."""
    from syna.automations import engine

    if not await permissions.lock_active_tenancy(session, found.workspace_id, None):
        return None
    if found.project_id is not None:
        # In the trash, the item is not readable: :func:`_undeliverable` says so.
        await permissions.lock_active_tenancy(session, found.workspace_id, found.project_id)
    rule = None
    if found.rule_id is not None:
        rule = await session.get(
            AutomationRule,
            found.rule_id,
            with_for_update={"read": True},
            populate_existing=True,
        )
    webhook = await session.get(
        AutomationWebhook,
        found.webhook_id,
        with_for_update={"read": True, "key_share": True},
        populate_existing=True,
    )
    if webhook is None:
        return None
    if rule is not None:
        owner, _, _ = await engine.owner_access(session, rule)
        if owner is not None:
            await permissions.lock_membership(session, owner, found.workspace_id)
    if found.row_id is not None:
        row_id = uuid.UUID(found.row_id)
        # As writing its values does: the row before its page.
        await session.execute(
            select(DatabaseRow.id).where(DatabaseRow.id == row_id).with_for_update(read=True)
        )
        await session.execute(select(Page.id).where(Page.id == row_id).with_for_update(read=True))
    if found.item_id is not None:
        await session.execute(
            select(MemoryItem.id).where(MemoryItem.id == found.item_id).with_for_update(read=True)
        )
    return webhook


async def attempt(delivery_id: uuid.UUID) -> None:
    """Send a waiting delivery once its attempt is due. Safe to run twice or early: a settled
    delivery, or one whose next attempt is still ahead, is left alone.

    What it checks is locked first (:func:`_lock`) and stays locked until the outcome is
    recorded: a change of any of it waits for the request, or the request for the change
    and then sees it. The webhook is locked before the delivery, as a change of the webhook
    (its address, level, pause or deletion) locks it before dropping what waits: the
    attempt is never left between a request sent and its outcome recorded.
    """
    due = (
        AutomationWebhookDelivery.id == delivery_id,
        AutomationWebhookDelivery.status == WebhookDeliveryStatus.PENDING,
        AutomationWebhookDelivery.next_attempt_at <= func.now(),
    )
    async with SessionLocal() as session:
        found = (
            await session.execute(
                select(
                    AutomationWebhookDelivery.webhook_id,
                    AutomationWebhookDelivery.rule_id,
                    AutomationWebhookDelivery.item_id,
                    AutomationWebhookDelivery.payload["row"]["id"].astext.label("row_id"),
                    AutomationWebhook.workspace_id,
                    MemoryItem.project_id,
                )
                .join(
                    AutomationWebhook,
                    AutomationWebhook.id == AutomationWebhookDelivery.webhook_id,
                )
                .outerjoin(MemoryItem, MemoryItem.id == AutomationWebhookDelivery.item_id)
                .where(*due)
            )
        ).one_or_none()
        if found is None:
            return
        webhook = await _lock(session, found)
        if webhook is None:
            return
        delivery = await session.scalar(
            select(AutomationWebhookDelivery)
            .where(*due, AutomationWebhookDelivery.webhook_id == webhook.id)
            .with_for_update(skip_locked=True)
        )
        if delivery is None:
            return
        reason = await _undeliverable(session, webhook, delivery)
        if reason is not None or not delivery.payload:
            _drop(delivery, reason or "Not sent: nothing to send")
            await session.commit()
            return
        code, error = await _send(webhook, delivery, delivery.payload)
        # Attempts of the same webhook settle one at a time: the run of failures is counted right.
        # Without ``read`` this is FOR NO KEY UPDATE, which conflicts with itself.
        await session.refresh(webhook, with_for_update={"key_share": True})
        await _settle(session, webhook, delivery, code, error)
        await session.commit()


async def send_test(
    session: AsyncSession, principal: Principal, webhook_id: uuid.UUID
) -> AutomationWebhookDelivery:
    """Send a ``ping`` now, also while paused, and record the outcome. It does not count
    towards pausing the webhook."""
    webhook = await get_webhook(session, principal, webhook_id)
    permissions.ensure_browser_session(principal)
    delivery = AutomationWebhookDelivery(
        webhook_id=webhook.id,
        event_type="ping",
        status=WebhookDeliveryStatus.PENDING,
    )
    session.add(delivery)
    await session.flush()
    payload = {
        "type": "ping",
        "workspace_id": str(webhook.workspace_id),
        "webhook_id": str(webhook.id),
    }
    code, error = await _send(webhook, delivery, payload)
    now = datetime.now(UTC)
    delivery.attempts = 1
    delivery.last_attempt_at = now
    delivery.response_status = code
    delivery.error = error
    delivery.status = WebhookDeliveryStatus.FAILED if error else WebhookDeliveryStatus.DELIVERED
    delivery.delivered_at = None if error else now
    await session.flush()
    await session.refresh(delivery)
    return delivery


@jobs.task(DELIVER_TASK, retries=0)
async def deliver_webhook(*, delivery_id: str) -> None:
    await attempt(uuid.UUID(delivery_id))


@jobs.sweeper("automations.sweep_webhook_deliveries", cron="* * * * *")
async def sweep_webhook_deliveries(session: AsyncSession) -> int:
    """Enqueue again the deliveries whose attempt is overdue, and forget old settled ones."""
    await session.execute(
        AutomationWebhookDelivery.__table__.delete().where(
            AutomationWebhookDelivery.status != WebhookDeliveryStatus.PENDING,
            AutomationWebhookDelivery.created_at < func.now() - LOG_RETENTION,
        )
    )
    overdue = list(
        await session.scalars(
            select(AutomationWebhookDelivery.id)
            .join(AutomationWebhook, AutomationWebhook.id == AutomationWebhookDelivery.webhook_id)
            .where(
                AutomationWebhookDelivery.status == WebhookDeliveryStatus.PENDING,
                AutomationWebhookDelivery.next_attempt_at < func.now() - timedelta(minutes=2),
                permissions.active_workspace(AutomationWebhook.workspace_id),
            )
            .limit(500)
        )
    )
    for delivery_id in overdue:
        await _enqueue(session, delivery_id)
    return len(overdue)
