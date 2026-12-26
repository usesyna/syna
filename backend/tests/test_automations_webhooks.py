"""Outgoing webhooks: admins create them, rules send ids and chosen fields, signed, retried,
paused and logged, and never content above the webhook's level or of a private audience."""

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import net
from syna.audiences import service as audiences
from syna.auth.principal import principal_of_user
from syna.automations import engine, webhooks
from syna.automations.models import (
    AutomationWebhook,
    AutomationWebhookDelivery,
    WebhookDeliveryStatus,
)
from syna.automations.schemas import RuleWebhookAction
from syna.db import SessionLocal
from syna.memory.models import MemoryItem

from .automation_support import create_rule, only_defaults, run_due, runs_of
from .conftest import Api, World
from .database_support import add_property, create_database, create_row, update_row
from .search_support import imported, note

URL = "https://hooks.example.com/syna"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every name resolves to a public address: nothing is looked up for real."""

    async def resolve(host: str, port: int) -> list:
        return [ipaddress.ip_address("93.184.215.14")]

    monkeypatch.setattr(net, "_resolve", resolve)


class Receiver:
    """A fake receiver: records the requests and answers with ``status``."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]


@pytest.fixture
def receiver(monkeypatch: pytest.MonkeyPatch) -> Receiver:
    fake = Receiver()
    monkeypatch.setattr(webhooks, "client", fake.client)
    return fake


def verify(secret: str, request: httpx.Request) -> bool:
    """What a receiver does."""
    timestamp = request.headers["X-Syna-Timestamp"]
    expected = hmac.new(
        secret.encode(), timestamp.encode() + b"." + request.content, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest("sha256=" + expected, request.headers["X-Syna-Signature"])


async def create_webhook(world: World, **fields) -> dict:
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/automation-webhooks",
        json={"name": "n8n", "url": URL, "level_rank": 10, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


def webhook_rule(world: World, webhook: dict, **fields) -> dict:
    return {
        "name": "To n8n",
        "project_id": world.general,
        "trigger": {"type": "memory_item", "debounce_seconds": 0},
        "conditions": {"text_contains": "deploy"},
        "action": {"type": "webhook", "webhook_id": webhook["id"], "fields": ["title"]},
        **fields,
    }


async def deliveries(webhook: dict) -> list[AutomationWebhookDelivery]:
    async with SessionLocal() as session:
        rows = await session.scalars(
            select(AutomationWebhookDelivery)
            .where(AutomationWebhookDelivery.webhook_id == uuid.UUID(webhook["id"]))
            .order_by(AutomationWebhookDelivery.created_at)
        )
        return list(rows)


async def attempt_all(webhook: dict) -> None:
    for delivery in await deliveries(webhook):
        await webhooks.attempt(delivery.id)


# --- Configuration ----------------------------------------------------------


async def test_admins_create_webhooks_within_their_clearance_and_the_secret_is_shown_once(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"/workspaces/{world.acme}/automation-webhooks"
    refused = await world.editor.client.post(url, json={"name": "x", "url": URL, "level_rank": 0})
    assert refused.status_code == 403
    assert (await world.editor.client.get(url)).status_code == 403
    above = await world.admin.client.post(url, json={"name": "x", "url": URL, "level_rank": 30})
    assert above.json()["code"] in (
        "automation_webhook.level_above_clearance",
        "automation_webhook.unknown_level",
    )
    http = await world.admin.client.post(
        url, json={"name": "x", "url": "http://hooks.example.com/x", "level_rank": 0}
    )
    assert http.json()["code"] == "automation_webhook.url_blocked"
    for literal in ("https://127.0.0.1/x", "https://169.254.169.254/latest", "https://[::1]/x"):
        blocked = await world.admin.client.post(
            url, json={"name": "x", "url": literal, "level_rank": 0}
        )
        assert blocked.status_code == 422, literal

    async def private(host: str, port: int) -> list:
        return [ipaddress.ip_address("10.1.2.3")]

    monkeypatch.setattr(net, "_resolve", private)
    intranet = await world.admin.client.post(
        url, json={"name": "x", "url": "https://intranet.example.com/x", "level_rank": 0}
    )
    assert intranet.json()["code"] == "automation_webhook.url_blocked"
    monkeypatch.undo()

    async def public(host: str, port: int) -> list:
        return [ipaddress.ip_address("93.184.215.14")]

    monkeypatch.setattr(net, "_resolve", public)
    webhook = await create_webhook(world, project_id=world.general)
    secret = webhook["secret"]
    assert secret.startswith("syna_whsec_")
    [listed] = (await world.admin.client.get(url)).json()
    assert listed["secret"] is None
    assert (listed["project_id"], listed["level_rank"], listed["active"]) == (
        world.general,
        10,
        True,
    )
    taken = await world.admin.client.post(url, json={"name": "N8N", "url": URL, "level_rank": 0})
    assert taken.json()["code"] == "automation_webhook.name_taken"
    rotated = await world.admin.client.post(f"/automation-webhooks/{webhook['id']}/secret")
    assert rotated.json()["secret"] not in (None, secret)

    [created] = await api.audit(world.owner, world.acme, action="automation_webhook.create")
    reach = created["metadata"]["reach"]
    assert reach["level_rank"] == 10
    assert reach["project_ids"] == [world.general]
    assert reach["private_audiences"] is False
    audit = str(await api.audit(world.owner, world.acme))
    assert secret not in audit
    assert rotated.json()["secret"] not in audit
    assert "/syna" not in audit


async def test_an_admin_cannot_redirect_a_webhook_above_their_clearance(world: World) -> None:
    created = await world.owner.client.post(
        f"/workspaces/{world.acme}/automation-webhooks",
        json={"name": "Board", "url": URL, "level_rank": 20},
    )
    assert created.status_code == 201, created.text
    webhook = created.json()
    lowered = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"clearance_rank": 10}
    )
    assert lowered.status_code == 200, lowered.text
    moved = await world.admin.client.patch(
        f"/automation-webhooks/{webhook['id']}", json={"url": "https://elsewhere.example.com/x"}
    )
    assert moved.status_code == 422
    assert moved.json()["code"] == "automation_webhook.level_above_clearance"
    renamed = await world.admin.client.patch(
        f"/automation-webhooks/{webhook['id']}", json={"name": "Board sync"}
    )
    assert renamed.status_code == 200, renamed.text
    [listed] = (
        await world.admin.client.get(f"/workspaces/{world.acme}/automation-webhooks")
    ).json()
    assert (listed["url"], listed["name"]) == (URL, "Board sync")


async def test_an_address_no_longer_allowed_can_be_replaced_and_bad_ones_are_refused(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operator = webhooks.allowlist
    monkeypatch.setattr(webhooks, "allowlist", lambda: net.Allowlist.parse(["hooks.internal"]))
    webhook = await create_webhook(world, url="http://hooks.internal/syna")
    monkeypatch.setattr(webhooks, "allowlist", operator)
    # The operator no longer allows the host: an admin replaces the address, or deletes it.
    moved = await world.admin.client.patch(
        f"/automation-webhooks/{webhook['id']}", json={"url": "https://hooks.example.com/new"}
    )
    assert moved.status_code == 200, moved.text
    [changed] = await api.audit(world.owner, world.acme, action="automation_webhook.update")
    assert changed["metadata"]["changes"]["host"] == {
        "from": "hooks.internal",
        "to": "hooks.example.com",
    }
    for malformed in ("https://hooks.example.com:99999/x", "https://[::1/x"):
        refused = await world.admin.client.patch(
            f"/automation-webhooks/{webhook['id']}", json={"url": malformed}
        )
        assert refused.status_code == 422, malformed
        created = await world.admin.client.post(
            f"/workspaces/{world.acme}/automation-webhooks",
            json={"name": "Other", "url": malformed, "level_rank": 0},
        )
        assert created.status_code == 422, malformed
    removed = await world.admin.client.delete(f"/automation-webhooks/{webhook['id']}")
    assert removed.status_code == 204, removed.text


async def test_names_differing_only_in_case_are_refused_also_in_a_race(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await create_webhook(world)
    other = await create_webhook(world, name="Zapier")

    async def raced(*args, **kwargs) -> None:
        """Another request passed the check at the same time."""

    monkeypatch.setattr(webhooks, "_name_free", raced)
    url = f"/workspaces/{world.acme}/automation-webhooks"
    created = await world.admin.client.post(url, json={"name": "N8N", "url": URL, "level_rank": 0})
    assert created.status_code == 409, created.text
    assert created.json()["code"] == "automation_webhook.name_taken"
    renamed = await world.admin.client.patch(
        f"/automation-webhooks/{other['id']}", json={"name": "n8N"}
    )
    assert renamed.status_code == 409, renamed.text
    assert renamed.json()["code"] == "automation_webhook.name_taken"
    names = [item["name"] for item in (await world.admin.client.get(url)).json()]
    assert names == [first["name"], "Zapier"]


# --- Rules ------------------------------------------------------------------


async def test_only_admins_create_rules_that_send_to_a_webhook_within_its_scope(
    world: World,
) -> None:
    webhook = await create_webhook(world, project_id=world.general)
    url = f"/workspaces/{world.acme}/automation-rules"
    by_editor = await world.editor.client.post(url, json=webhook_rule(world, webhook))
    assert by_editor.status_code == 403
    elsewhere = await world.admin.client.post(
        url, json=webhook_rule(world, webhook, project_id=None)
    )
    assert elsewhere.json()["code"] == "automation_rule.webhook_scope"
    too_high = await world.admin.client.post(
        url, json=webhook_rule(world, webhook, conditions={"min_level_rank": 20})
    )
    assert too_high.json()["code"] == "automation_rule.webhook_scope"
    scheduled = await world.admin.client.post(
        url,
        json=webhook_rule(
            world,
            webhook,
            trigger={"type": "schedule", "every": "interval", "interval_minutes": 60},
        ),
    )
    assert scheduled.status_code == 422
    unknown = await world.admin.client.post(
        url,
        json=webhook_rule(
            world, webhook, action={"type": "webhook", "webhook_id": str(uuid.uuid4())}
        ),
    )
    assert unknown.json()["code"] == "automation_rule.unknown_webhook"
    content = await world.admin.client.post(
        url,
        json=webhook_rule(
            world,
            webhook,
            action={"type": "webhook", "webhook_id": webhook["id"], "fields": ["secret_field"]},
        ),
    )
    assert content.status_code == 422
    rule = await create_rule(world.admin, world.acme, **webhook_rule(world, webhook))
    assert rule["action"] == {
        "type": "webhook",
        "webhook_id": webhook["id"],
        "fields": ["title"],
    }
    # Editors of the project see it, and only admins change it.
    shown = await world.editor.client.get(f"/automation-rules/{rule['id']}")
    assert shown.json()["can_edit"] is False
    renamed = await world.editor.client.patch(
        f"/automation-rules/{rule['id']}", json={"enabled": False}
    )
    assert renamed.status_code == 403
    # A webhook in use stays.
    removed = await world.admin.client.delete(f"/automation-webhooks/{webhook['id']}")
    assert removed.json()["code"] == "automation_webhook.in_use"
    [listed] = (
        await world.admin.client.get(f"/workspaces/{world.acme}/automation-webhooks")
    ).json()
    assert listed["rule_count"] == 1


async def test_deliveries_carry_ids_and_chosen_fields_signed_and_nothing_beyond_the_level(
    world: World, receiver: Receiver, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    rule = await create_rule(
        world.admin,
        world.acme,
        **webhook_rule(world, webhook, project_id=None),
    )
    item = await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    secret_item = await note(
        db, world.admin, world.general, "Board", "Deploy the merger plan.", level_rank=20
    )
    dm = await audiences.create_audience(db, uuid.UUID(world.acme), [world.admin.id])
    await db.commit()
    private_item = await imported(
        db, world.general, "Personal", "deploy notes", level_rank=0, audience_id=dm.id
    )
    await run_due()
    await attempt_all(webhook)

    [request] = receiver.requests
    assert verify(webhook["secret"], request)
    [delivery] = await deliveries(webhook)
    assert request.headers["X-Syna-Delivery"] == str(delivery.id)
    assert request.headers["X-Syna-Event"] == "rule.matched"
    body = json.loads(request.content)
    assert body["id"] == str(delivery.id)
    assert body["rule"] == {"id": rule["id"], "trigger": "memory_item"}
    assert body["item"] == {"id": str(item.id), "project_id": world.general, "title": "Release"}
    assert "Friday" not in request.content.decode()
    assert delivery.status is WebhookDeliveryStatus.DELIVERED
    assert delivery.payload is None
    assert delivery.response_status == 200

    runs = {run.target_id: run for run in await runs_of(rule["id"])}
    assert runs[item.id].written_count == 1
    assert runs[secret_item.id].skipped == {"confidentiality": 1}
    assert private_item.id not in runs or runs[private_item.id].written_count == 0

    log = await world.admin.client.get(f"/automation-webhooks/{webhook['id']}/deliveries")
    [entry] = log.json()
    assert (entry["status"], entry["attempts"], entry["response_status"]) == ("delivered", 1, 200)
    assert entry["rule_id"] == rule["id"]
    assert "Release" not in log.text
    viewer = await world.editor.client.get(f"/automation-webhooks/{webhook['id']}/deliveries")
    assert viewer.status_code == 403


async def test_a_rule_that_chose_no_field_sends_ids_only_and_more_only_when_chosen(
    world: World, receiver: Receiver, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    plain = await create_rule(
        world.admin,
        world.acme,
        **webhook_rule(
            world,
            webhook,
            name="Merger watch",
            action={"type": "webhook", "webhook_id": webhook["id"], "fields": []},
        ),
    )
    item = await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    await attempt_all(webhook)
    [request] = receiver.requests
    [delivery] = await deliveries(webhook)
    body = json.loads(request.content)
    assert body == {
        "id": str(delivery.id),
        "at": body["at"],
        "type": "rule.matched",
        "workspace_id": world.acme,
        "webhook_id": webhook["id"],
        "rule": {"id": plain["id"], "trigger": "memory_item"},
        "item": {"id": str(item.id), "project_id": world.general},
    }
    assert "Merger" not in request.content.decode()

    chosen = {"type": "webhook", "webhook_id": webhook["id"]}
    response = await world.admin.client.patch(
        f"/automation-rules/{plain['id']}",
        json={"action": {**chosen, "fields": ["rule_name", "kind", "level_rank"]}},
    )
    assert response.status_code == 200, response.text
    hotfix = await note(db, world.editor, world.general, "Hotfix", "Deploy the hotfix.")
    await run_due()
    await attempt_all(webhook)
    latest = receiver.bodies()[-1]
    assert latest["rule"]["name"] == "Merger watch"
    assert latest["item"] == {
        "id": str(hotfix.id),
        "project_id": world.general,
        "kind": "source",
        "level_rank": hotfix.level_rank,
    }


async def test_a_webhook_rule_never_runs_on_demand(
    world: World, receiver: Receiver, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    rule = await create_rule(
        world.admin, world.acme, **webhook_rule(world, webhook, project_id=None)
    )
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await db.commit()
    refused = await world.admin.client.post(f"/automation-rules/{rule['id']}/run")
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "automation_rule.event_required"
    # A manual run queued before, or recovered, sends nothing either.
    await engine.run_rule(rule_id=uuid.UUID(rule["id"]), trigger="manual", key="queued")
    assert [run for run in await runs_of(rule["id"]) if run.trigger == "manual"] == []
    assert await deliveries(webhook) == []
    await run_due()
    assert len(await deliveries(webhook)) == 1


async def test_what_may_no_longer_go_out_is_dropped_before_it_is_sent(
    world: World, receiver: Receiver, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def later(*args, **kwargs) -> None:
        """The attempt is made by hand below."""

    monkeypatch.setattr(webhooks, "_enqueue", later)
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    await create_rule(world.admin, world.acme, **webhook_rule(world, webhook, project_id=None))
    item = await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    [waiting] = await deliveries(webhook)
    assert waiting.status is WebhookDeliveryStatus.PENDING
    await db.execute(update(MemoryItem).where(MemoryItem.id == item.id).values(level_rank=20))
    await db.commit()
    await attempt_all(webhook)
    assert receiver.requests == []
    [dropped] = await deliveries(webhook)
    assert dropped.status is WebhookDeliveryStatus.DROPPED
    assert dropped.payload is None
    assert "no longer within" in (dropped.error or "")


async def test_a_change_of_the_rule_or_its_owner_drops_what_waits(
    world: World, receiver: Receiver, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def later(*args, **kwargs) -> None:
        """The attempts are made by hand below."""

    monkeypatch.setattr(webhooks, "_enqueue", later)
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    action = {"type": "webhook", "webhook_id": webhook["id"], "fields": ["title", "body"]}
    rule = await create_rule(
        world.admin, world.acme, **webhook_rule(world, webhook, project_id=None, action=action)
    )
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    # The body is no longer chosen: what was recorded with it does not go out.
    changed = await world.admin.client.patch(
        f"/automation-rules/{rule['id']}", json={"action": {**action, "fields": ["title"]}}
    )
    assert changed.status_code == 200, changed.text
    await attempt_all(webhook)
    [dropped] = await deliveries(webhook)
    assert (dropped.status, dropped.error) == (
        WebhookDeliveryStatus.DROPPED,
        "Not sent: the rule was changed",
    )

    await note(db, world.editor, world.general, "Hotfix", "Deploy the hotfix.")
    await run_due()
    demoted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"role": "editor"}
    )
    assert demoted.status_code == 200, demoted.text
    await attempt_all(webhook)
    assert receiver.requests == []
    assert {delivery.status for delivery in await deliveries(webhook)} == {
        WebhookDeliveryStatus.DROPPED
    }


async def test_what_was_recorded_goes_out_only_while_the_item_still_gives_it(
    world: World, receiver: Receiver, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def later(*args, **kwargs) -> None:
        """The attempts are made by hand below."""

    monkeypatch.setattr(webhooks, "_enqueue", later)
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    action = {"type": "webhook", "webhook_id": webhook["id"], "fields": ["title", "body"]}
    await create_rule(
        world.admin, world.acme, **webhook_rule(world, webhook, project_id=None, action=action)
    )
    item = await note(db, world.editor, world.general, "Release", "Deploy with key 1234.")
    await run_due()
    # The body is redacted before the attempt: the old one does not leave.
    await db.execute(
        update(MemoryItem).where(MemoryItem.id == item.id).values(body="Deploy with key [x].")
    )
    await db.commit()
    await attempt_all(webhook)
    assert receiver.requests == []
    [dropped] = await deliveries(webhook)
    assert (dropped.status, dropped.error) == (
        WebhookDeliveryStatus.DROPPED,
        "Not sent: the item changed since",
    )

    # Recorded at a level the owner no longer reaches, then lowered with the same content.
    board = await note(
        db, world.editor, world.general, "Board", "Deploy the merger plan.", level_rank=10
    )
    await run_due()
    await db.execute(update(MemoryItem).where(MemoryItem.id == board.id).values(level_rank=0))
    await db.commit()
    lowered = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"clearance_rank": 0}
    )
    assert lowered.status_code == 200, lowered.text
    await attempt_all(webhook)
    assert receiver.requests == []
    latest = (await deliveries(webhook))[-1]
    assert latest.error == "Not sent: the item was recorded at a level no longer within reach"


async def test_a_row_sent_as_recorded_or_not_at_all(
    world: World, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def later(*args, **kwargs) -> None:
        """The attempts are made by hand below."""

    monkeypatch.setattr(webhooks, "_enqueue", later)
    await only_defaults(world.acme)
    webhook = await create_webhook(world, project_id=world.general)
    database = await create_database(world.editor, world.general)
    stage = (await add_property(world.editor, database, "Stage", "text"))["id"]
    budget = (await add_property(world.editor, database, "Budget", "text"))["id"]
    other = (await add_property(world.editor, database, "Other", "text"))["id"]
    first = await create_row(world.editor, database, "First", values={stage: "open"})
    second = await create_row(world.editor, database, "Second", values={stage: "open"})
    step = {"type": "webhook", "webhook_id": webhook["id"], "properties": [stage, budget]}
    await create_rule(
        world.admin,
        world.acme,
        project_id=world.general,
        name="Done to n8n",
        trigger={"type": "property_changed", "property": stage, "to": "done"},
        action={
            "type": "database_action",
            "database_id": database["id"],
            "operation": "steps",
            "steps": [step],
        },
    )
    await update_row(world.editor, first, {stage: "done", budget: "10k"})
    await update_row(world.editor, second, {stage: "done", budget: "20k"})
    await run_due()
    # A value not chosen changes: the first still goes out as recorded.
    await update_row(world.editor, first, {other: "anything"})
    # A chosen value changes: the second does not.
    await update_row(world.editor, second, {budget: "25k"})
    await attempt_all(webhook)
    [body] = receiver.bodies()
    assert body["row"]["id"] == first["id"]
    statuses = sorted(delivery.status.value for delivery in await deliveries(webhook))
    assert statuses == ["delivered", "dropped"]

    # A chosen property deleted while a delivery waits: it is not sent.
    await update_row(world.editor, first, {stage: "open"})
    await update_row(world.editor, first, {stage: "done"})
    await run_due()
    removed = await world.editor.client.delete(f"/databases/{database['id']}/properties/{budget}")
    assert removed.status_code in (200, 204), removed.text
    await attempt_all(webhook)
    assert len(receiver.requests) == 1
    latest = (await deliveries(webhook))[-1]
    assert latest.error == "Not sent: the item changed since"


async def test_failures_are_retried_with_backoff_then_pause_the_webhook(
    world: World, receiver: Receiver, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    rule = await create_rule(
        world.admin, world.acme, **webhook_rule(world, webhook, project_id=None)
    )
    receiver.status = 503
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    [delivery] = await deliveries(webhook)
    while delivery.status is WebhookDeliveryStatus.PENDING:
        # Each retry waits for its delay of the backoff: a job that comes early sends nothing.
        assert delivery.next_attempt_at is not None
        assert (
            delivery.next_attempt_at - delivery.last_attempt_at
            == webhooks.BACKOFF[delivery.attempts - 1]
        )
        sent = len(receiver.requests)
        await webhooks.attempt(delivery.id)
        [early] = await deliveries(webhook)
        assert (len(receiver.requests), early.attempts) == (sent, delivery.attempts)
        async with SessionLocal() as session:
            await session.execute(
                update(AutomationWebhookDelivery)
                .where(AutomationWebhookDelivery.id == delivery.id)
                .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await session.commit()
        await webhooks.attempt(delivery.id)
        [delivery] = await deliveries(webhook)
        assert len(receiver.requests) == sent + 1
    assert delivery.attempts == webhooks.MAX_ATTEMPTS == len(receiver.requests)
    assert delivery.status is WebhookDeliveryStatus.FAILED
    assert delivery.response_status == 503
    assert delivery.error == "The address answered with the status 503"
    assert len({request.headers["X-Syna-Delivery"] for request in receiver.requests}) == 1

    # Failing long enough pauses the webhook; its rules skip it until an admin resumes it.
    monkeypatch.setattr(webhooks, "PAUSE_AFTER_FAILURES", webhooks.MAX_ATTEMPTS + 1)
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationWebhook)
            .where(AutomationWebhook.id == uuid.UUID(webhook["id"]))
            .values(failing_since=datetime.now(UTC) - timedelta(hours=2))
        )
        await session.commit()
    await note(db, world.editor, world.general, "Hotfix", "Deploy the hotfix.")
    await run_due()
    shown = (await world.admin.client.get(f"/workspaces/{world.acme}/automation-webhooks")).json()
    assert shown[0]["active"] is False
    assert "failed attempts" in shown[0]["pause_reason"]
    await note(db, world.editor, world.general, "Rollback", "Deploy the rollback.")
    await run_due()
    latest = (await runs_of(rule["id"]))[-1]
    assert latest.skipped == {"webhook_paused": 1}
    resumed = await world.admin.client.post(f"/automation-webhooks/{webhook['id']}/resume")
    assert resumed.json()["active"] is True


async def test_the_address_of_a_webhook_stays_out_of_the_logs(
    world: World, receiver: Receiver, db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="httpx")
    await only_defaults(world.acme)
    webhook = await create_webhook(world, url="https://hooks.example.com/s3cret-path?token=t0ken")
    await create_rule(world.admin, world.acme, **webhook_rule(world, webhook, project_id=None))
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    await attempt_all(webhook)
    receiver.status = 500
    await world.admin.client.post(f"/automation-webhooks/{webhook['id']}/test")
    assert len(receiver.requests) == 2
    logged = [record.getMessage() for record in caplog.records if record.name == "httpx"]
    # A success and a failure, each with the host only.
    sent = [message for message in logged if "hooks.example.com" in message]
    assert [message.rsplit('"', 2)[1].split()[1] for message in sent] == ["200", "500"]
    assert "s3cret" not in caplog.text
    assert "t0ken" not in caplog.text


async def test_plain_http_stops_when_the_operator_no_longer_allows_the_host(
    world: World, receiver: Receiver, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def later(*args, **kwargs) -> None:
        """The attempt is made by hand below."""

    monkeypatch.setattr(webhooks, "_enqueue", later)
    operator = webhooks.allowlist
    monkeypatch.setattr(webhooks, "allowlist", lambda: net.Allowlist.parse(["hooks.internal"]))
    await only_defaults(world.acme)
    webhook = await create_webhook(world, url="http://hooks.internal/syna")
    await create_rule(world.admin, world.acme, **webhook_rule(world, webhook, project_id=None))
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    monkeypatch.setattr(webhooks, "allowlist", operator)
    await attempt_all(webhook)
    ping = await world.admin.client.post(f"/automation-webhooks/{webhook['id']}/test")
    assert ping.json()["status"] == "failed"
    assert ping.json()["error"] == "The address must use https"
    assert receiver.requests == []
    sent = [delivery for delivery in await deliveries(webhook) if delivery.event_type != "ping"]
    assert [(delivery.attempts, delivery.error) for delivery in sent] == [
        (1, "The address must use https")
    ]


async def test_a_change_of_the_webhook_waits_for_an_attempt_in_progress(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    webhook_id = uuid.UUID(webhook["id"])
    await create_rule(world.admin, world.acme, **webhook_rule(world, webhook, project_id=None))
    seen: dict[str, str] = {}

    async def receive(request: httpx.Request) -> httpx.Response:
        """While the request is in flight, another session acts on the webhook."""
        async with SessionLocal() as other:
            await other.execute(text("SET LOCAL lock_timeout = '300ms'"))
            try:
                # What a change of its address or level, or its deletion, takes first.
                await other.execute(
                    select(AutomationWebhook.id)
                    .where(AutomationWebhook.id == webhook_id)
                    .with_for_update()
                )
                seen["change"] = "went through"
            except DBAPIError:
                seen["change"] = "waits"
            await other.rollback()
            await other.execute(text("SET LOCAL lock_timeout = '300ms'"))
            try:
                # A pause by another attempt leaves this delivery to its attempt.
                locked = await other.get(AutomationWebhook, webhook_id)
                assert locked is not None
                await webhooks._drop_pending(other, locked, "Not sent: the webhook was paused")
                seen["pause"] = "went through"
            except DBAPIError:
                seen["pause"] = "waits"
            await other.rollback()
        return httpx.Response(200)

    monkeypatch.setattr(
        webhooks, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(receive))
    )
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    await attempt_all(webhook)
    assert seen == {"change": "waits", "pause": "went through"}
    [delivery] = await deliveries(webhook)
    assert delivery.status is WebhookDeliveryStatus.DELIVERED


async def test_a_revocation_waits_for_the_request_it_would_have_stopped(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    rule = await create_rule(
        world.admin, world.acme, **webhook_rule(world, webhook, project_id=None)
    )
    item = await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    admin = world.admin.id
    changes = {
        "level": f"UPDATE memory_items SET level_rank = 20 WHERE id = '{item.id}'",
        "trash": f"UPDATE memory_items SET trashed_at = now(), trash_reason = 'x' "
        f"WHERE id = '{item.id}'",
        "demotion": f"UPDATE workspace_members SET role = 'editor', given_role = 'editor' "
        f"WHERE user_id = '{admin}' AND workspace_id = '{world.acme}'",
        "rule": f"UPDATE automation_rules SET enabled = false WHERE id = '{rule['id']}'",
    }
    seen: dict[str, str] = {}

    async def receive(request: httpx.Request) -> httpx.Response:
        """While the request is in flight, other sessions revoke what allowed it."""
        for name, change in changes.items():
            async with SessionLocal() as other:
                await other.execute(text("SET LOCAL lock_timeout = '300ms'"))
                try:
                    await other.execute(text(change))
                    seen[name] = "went through"
                except DBAPIError:
                    seen[name] = "waits"
                await other.rollback()
        return httpx.Response(200)

    monkeypatch.setattr(
        webhooks, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(receive))
    )
    await run_due()
    await attempt_all(webhook)
    assert seen == dict.fromkeys(changes, "waits")
    [delivery] = await deliveries(webhook)
    assert delivery.status is WebhookDeliveryStatus.DELIVERED


async def test_failures_of_concurrent_attempts_are_all_counted(
    world: World, receiver: Receiver, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def later(*args, **kwargs) -> None:
        """The attempts are made by hand below."""

    monkeypatch.setattr(webhooks, "_enqueue", later)
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    await create_rule(world.admin, world.acme, **webhook_rule(world, webhook, project_id=None))
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await note(db, world.editor, world.general, "Hotfix", "Deploy the hotfix.")
    await run_due()
    first, second = await deliveries(webhook)
    receiver.status = 503
    settle = webhooks._settle
    arrived = 0
    both = asyncio.Event()

    async def settle_together(*args, **kwargs) -> None:
        """Each attempt records its outcome only once the other could have read the count."""
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both.set()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(both.wait(), 1)
        await settle(*args, **kwargs)

    monkeypatch.setattr(webhooks, "_settle", settle_together)
    await asyncio.wait_for(
        asyncio.gather(webhooks.attempt(first.id), webhooks.attempt(second.id)), 20
    )
    async with SessionLocal() as session:
        stored = await session.get(AutomationWebhook, uuid.UUID(webhook["id"]))
        assert stored is not None
        assert stored.failure_count == 2


async def test_a_test_request_is_signed_and_logged(world: World, receiver: Receiver) -> None:
    webhook = await create_webhook(world)
    response = await world.admin.client.post(f"/automation-webhooks/{webhook['id']}/test")
    assert response.status_code == 200, response.text
    assert (response.json()["event_type"], response.json()["status"]) == ("ping", "delivered")
    [request] = receiver.requests
    assert verify(webhook["secret"], request)
    assert json.loads(request.content)["type"] == "ping"


async def test_a_rule_whose_owner_is_no_longer_an_admin_pauses(
    api: Api, world: World, receiver: Receiver, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    rule = await create_rule(
        world.admin, world.acme, **webhook_rule(world, webhook, project_id=world.general)
    )
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"role": "editor"}
    )
    assert response.status_code == 200, response.text
    await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    await run_due()
    assert receiver.requests == []
    shown = await world.owner.client.get(f"/automation-rules/{rule['id']}")
    assert shown.json()["pause_code"] == "owner_lost_access"


async def test_a_row_step_sends_the_chosen_properties_of_the_row(
    world: World, receiver: Receiver
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world, project_id=world.general)
    database = await create_database(world.editor, world.general)
    stage = (await add_property(world.editor, database, "Stage", "text"))["id"]
    notes = (await add_property(world.editor, database, "Notes", "text"))["id"]
    owner = (await add_property(world.editor, database, "Owner", "person"))["id"]
    row = await create_row(
        world.editor, database, "Ship it", values={stage: "open", notes: "private notes"}
    )
    step = {"type": "webhook", "webhook_id": webhook["id"], "properties": [stage]}
    rule_fields = {
        "project_id": world.general,
        "name": "Done to n8n",
        "trigger": {"type": "property_changed", "property": stage, "to": "done"},
        "action": {
            "type": "database_action",
            "database_id": database["id"],
            "operation": "steps",
            "steps": [step],
        },
    }
    url = f"/workspaces/{world.acme}/automation-rules"
    assert (await world.editor.client.post(url, json=rule_fields)).status_code == 403
    people = {
        **rule_fields,
        "action": {**rule_fields["action"], "steps": [{**step, "properties": [owner]}]},
    }
    assert (await world.admin.client.post(url, json=people)).status_code == 422
    await create_rule(world.admin, world.acme, **rule_fields)
    await update_row(world.editor, row, {stage: "done"})
    await run_due()
    await attempt_all(webhook)
    [body] = receiver.bodies()
    assert body["rule"]["trigger"] == "property_changed"
    assert body["item"]["page_id"] == row["id"]
    assert body["row"] == {
        "id": row["id"],
        "database_id": database["id"],
        "properties": [{"id": stage, "name": "Stage", "type": "text", "value": "done"}],
    }
    assert "private notes" not in json.dumps(body)


async def test_the_body_of_a_row_is_its_own_text_without_its_values(
    world: World, receiver: Receiver
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world, project_id=world.general)
    database = await create_database(world.editor, world.general)
    stage = (await add_property(world.editor, database, "Stage", "text"))["id"]
    notes = (await add_property(world.editor, database, "Salary", "text"))["id"]
    row = await create_row(
        world.editor, database, "Ship it", values={stage: "open", notes: "95000 EUR"}
    )
    await run_due()
    step = {
        "type": "webhook",
        "webhook_id": webhook["id"],
        "properties": [stage],
        "fields": ["title", "body"],
    }
    rule_fields = {
        "project_id": world.general,
        "name": "Done to n8n",
        "trigger": {"type": "property_changed", "property": stage, "to": "done"},
        "action": {
            "type": "database_action",
            "database_id": database["id"],
            "operation": "steps",
            "steps": [step],
        },
    }
    summary = {
        **rule_fields,
        "action": {**rule_fields["action"], "steps": [{**step, "fields": ["summary"]}]},
    }
    url = f"/workspaces/{world.acme}/automation-rules"
    assert (await world.admin.client.post(url, json=summary)).status_code == 422
    await create_rule(world.admin, world.acme, **rule_fields)
    await update_row(world.editor, row, {stage: "done"})
    await run_due()
    await attempt_all(webhook)
    [body] = receiver.bodies()
    assert body["item"]["title"] == "Ship it"
    assert "95000" not in json.dumps(body)
    assert "Salary" not in json.dumps(body)


async def test_a_webhook_used_only_by_row_steps_is_counted_and_kept(world: World) -> None:
    webhook = await create_webhook(world, project_id=world.general)
    database = await create_database(world.editor, world.general)
    stage = (await add_property(world.editor, database, "Stage", "text"))["id"]
    await create_rule(
        world.admin,
        world.acme,
        project_id=world.general,
        name="Done to n8n",
        trigger={"type": "property_changed", "property": stage, "to": "done"},
        action={
            "type": "database_action",
            "database_id": database["id"],
            "operation": "steps",
            "steps": [{"type": "webhook", "webhook_id": webhook["id"], "properties": [stage]}],
        },
    )
    [listed] = (
        await world.admin.client.get(f"/workspaces/{world.acme}/automation-webhooks")
    ).json()
    assert listed["rule_count"] == 1
    removed = await world.admin.client.delete(f"/automation-webhooks/{webhook['id']}")
    assert removed.json()["code"] == "automation_webhook.in_use"


async def test_saving_a_rule_holds_its_webhook_against_deletion(world: World) -> None:
    webhook = await create_webhook(world)
    webhook_id = uuid.UUID(webhook["id"])
    async with SessionLocal() as saving, SessionLocal() as deleting:
        admin = await principal_of_user(saving, world.admin.id)
        await webhooks.check_rule(
            saving,
            admin,
            uuid.UUID(world.acme),
            set(),
            RuleWebhookAction(webhook_id=webhook_id),
        )
        # A deletion locks the webhook to check that no rule sends to it: it waits.
        with pytest.raises(DBAPIError, match="could not obtain lock"):
            await deleting.execute(
                select(AutomationWebhook.id)
                .where(AutomationWebhook.id == webhook_id)
                .with_for_update(nowait=True)
            )


async def test_a_dry_run_shows_the_payload_without_sending(
    world: World, receiver: Receiver, db: AsyncSession
) -> None:
    webhook = await create_webhook(world)
    rule = await create_rule(
        world.admin, world.acme, **webhook_rule(world, webhook, project_id=None)
    )
    item = await note(db, world.editor, world.general, "Release", "We deploy on Friday.")
    preview = await world.admin.client.post(
        f"/automation-rules/{rule['id']}/dry-run", json={"item_id": str(item.id)}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["status"] == "would_write"
    assert preview.json()["webhook_payload"]["item"]["title"] == "Release"
    assert receiver.requests == []
    assert await deliveries(webhook) == []


async def test_a_dry_run_of_row_steps_shows_each_request_with_its_row_and_step(
    world: World, receiver: Receiver
) -> None:
    await only_defaults(world.acme)
    n8n = await create_webhook(world, project_id=world.general)
    zapier = await create_webhook(world, name="Zapier", project_id=world.general)
    database = await create_database(world.editor, world.general)
    stage = (await add_property(world.editor, database, "Stage", "text"))["id"]
    first = await create_row(world.editor, database, "First", values={stage: "open"})
    second = await create_row(world.editor, database, "Second", values={stage: "open"})
    rule = await create_rule(
        world.admin,
        world.acme,
        project_id=world.general,
        name="Done to both",
        trigger={"type": "property_changed", "property": stage, "to": "done"},
        action={
            "type": "database_action",
            "database_id": database["id"],
            "operation": "steps",
            "steps": [
                {"type": "webhook", "webhook_id": n8n["id"], "properties": [stage]},
                {"type": "webhook", "webhook_id": zapier["id"], "fields": ["title"]},
            ],
        },
    )
    await update_row(world.editor, first, {stage: "done"})
    await update_row(world.editor, second, {stage: "done"})
    preview = await world.admin.client.post(f"/automation-rules/{rule['id']}/dry-run", json={})
    assert preview.status_code == 200, preview.text
    assert preview.json()["webhook_payload"] is None
    shown = {
        row["row_id"]: [(sent["step"], sent["payload"]) for sent in row["webhooks"]]
        for row in preview.json()["rows"]
    }
    assert set(shown) == {first["id"], second["id"]}
    for row_id, sent in shown.items():
        assert [step for step, _ in sent] == [0, 1]
        assert [payload["webhook_id"] for _, payload in sent] == [n8n["id"], zapier["id"]]
        assert all(payload["item"]["page_id"] == row_id for _, payload in sent)
        assert sent[0][1]["row"]["properties"][0]["value"] == "done"
        assert "title" in sent[1][1]["item"]
    assert receiver.requests == []
