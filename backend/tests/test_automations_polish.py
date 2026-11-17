"""What the automation screens need from the API: schemas, dry runs of unsaved rules, examples,
run history paging, placing living blocks, labels and block states."""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.automations import actions, engine
from syna.automations.models import AutomationRule, AutomationRun
from syna.db import SessionLocal
from syna.main import app

from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    only_defaults,
    rules,
    runs_of,
)
from .conftest import Api, World
from .search_support import note
from .test_pages import create

LONG = "The quarterly launch plan. " * 80


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


def _union_members(field: dict) -> dict:
    """The oneOf of a property, looking through an optional wrapper."""
    for option in field.get("anyOf", [field]):
        if "oneOf" in option:
            return option
    raise AssertionError(f"no union in {field}")


def test_rule_requests_and_responses_have_their_own_discriminated_models() -> None:
    schemas = app.openapi()["components"]["schemas"]
    seen = {}
    for name in ("AutomationRuleCreate", "AutomationRuleUpdate", "AutomationRuleOut"):
        for prop in ("trigger", "action"):
            union = _union_members(schemas[name]["properties"][prop])
            members = {option["$ref"] for option in union["oneOf"]}
            # Every variant the discriminator maps to is one the union offers.
            assert set(union["discriminator"]["mapping"].values()) == members, (name, prop)
            seen[name, prop] = members
    for prop in ("trigger", "action"):
        assert seen["AutomationRuleCreate", prop] == seen["AutomationRuleUpdate", prop]
        assert not seen["AutomationRuleCreate", prop] & seen["AutomationRuleOut", prop]
    # Requests take what is optional, responses always carry every field.
    request = schemas["RuleMemoryTrigger"]
    response = schemas["RuleMemoryTriggerOut"]
    assert "events" not in request.get("required", [])
    assert {"type", "events", "debounce_seconds"} <= set(response["required"])
    assert "RuleConditionsOut" in schemas


# --- Dry run of a rule that is not saved yet --------------------------------------


def draft(project_id: str | None, **fields) -> dict:
    return {
        "project_id": project_id,
        "trigger": {"type": "manual"},
        "action": {"type": "summarise", "min_chars": 10},
        **fields,
    }


async def rule_events(workspace_id: str) -> int:
    async with SessionLocal() as session:
        return await session.scalar(
            select(func.count()).where(
                AuditEvent.workspace_id == uuid.UUID(workspace_id),
                AuditEvent.action.like("automation_rule.%"),
            )
        )


async def rule_rows() -> int:
    async with SessionLocal() as session:
        return await session.scalar(select(func.count()).select_from(AutomationRule))


async def runs_total() -> int:
    async with SessionLocal() as session:
        return await session.scalar(select(func.count()).select_from(AutomationRun))


async def test_a_rule_not_saved_yet_can_be_tried_like_a_saved_one(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    item = await note(db, world.admin, world.general, "Plan", LONG)
    saved = await create_rule(
        world.editor,
        world.acme,
        name="Summaries",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "summarise", "min_chars": 10},
    )
    url = f"/workspaces/{world.acme}/automation-rules/dry-run"
    body = draft(world.general, item_id=str(item.id))
    before = (await rule_rows(), await runs_total(), await rule_events(world.acme))
    used = await actions.model_calls_today(db, uuid.UUID(world.acme))

    tried = await world.editor.client.post(url, json=body)
    assert tried.status_code == 200, tried.text
    same = await world.editor.client.post(
        f"/automation-rules/{saved['id']}/dry-run", json={"item_id": str(item.id)}
    )
    assert tried.json() == same.json()
    assert tried.json()["status"] == "would_write"
    # The model was called and its call counted; no rule, run or audit event came of it.
    assert len(model.bodies) == 2
    await db.rollback()
    assert await actions.model_calls_today(db, uuid.UUID(world.acme)) == used + 2
    assert (await rule_rows(), await runs_total(), await rule_events(world.acme)) == before
    assert await runs_of(saved["id"]) == []
    assert len(await rules(world.editor, world.acme)) == len(await rules(world.owner, world.acme))


async def test_the_budget_applies_to_a_rule_not_saved_yet(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "DAILY_MODEL_CALLS", 1)
    item = await note(db, world.admin, world.general, "Plan", LONG)
    url = f"/workspaces/{world.acme}/automation-rules/dry-run"
    statuses = [
        (
            await world.editor.client.post(url, json=draft(world.general, item_id=str(item.id)))
        ).json()["status"]
        for _ in range(2)
    ]
    assert statuses == ["would_write", "skipped"]
    assert len(model.bodies) == 1


async def test_trying_an_unsaved_rule_needs_what_creating_it_needs(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    item = await note(db, world.admin, world.general, "Plan", LONG)
    secret = await note(db, world.owner, world.general, "Board", LONG, level_rank=20)
    url = f"/workspaces/{world.acme}/automation-rules/dry-run"
    body = draft(world.general, item_id=str(item.id))

    assert (await world.viewer.client.post(url, json=body)).status_code == 403
    # Workspace-wide rules are for admins; a project one cannot see does not exist.
    wide = draft(None, item_id=str(item.id))
    assert (await world.editor.client.post(url, json=wide)).status_code == 403
    assert (await world.admin.client.post(url, json=wide)).status_code == 200
    private = draft(world.secret, item_id=str(item.id))
    assert (await world.editor.client.post(url, json=private)).status_code == 404
    # What the preview shows must be readable by the caller.
    hidden = draft(world.general, item_id=str(secret.id))
    assert (await world.editor.client.post(url, json=hidden)).status_code == 404
    # The rule must be valid and everything it names within reach.
    nothing = draft(world.general, trigger={"type": "schedule", "every": "daily"})
    assert (await world.editor.client.post(url, json=nothing)).status_code == 422
    elsewhere = draft(
        world.general,
        conditions={"project_ids": [world.secret]},
        item_id=str(item.id),
    )
    assert (await world.editor.client.post(url, json=elsewhere)).status_code == 422
    # Nobody outside the workspace tries a rule in it.
    assert (await world.outsider.client.post(url, json=body)).status_code == 404
    # A token holds no more than its person's browser does: it creates no rule, so tries none.
    token, _ = await api.token(world.editor)
    refused = await token.post(url, json=body)
    assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")
    assert len(model.bodies) == 1


async def test_a_living_block_not_saved_yet_is_tried_on_its_page(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await note(db, world.admin, world.general, "Vendors", "Vendor risk is rising in May.")
    page = await create(world.editor, world.general, "Risks")
    url = f"/workspaces/{world.acme}/automation-rules/dry-run"
    action = {"type": "living_block", "page_id": page["id"], "instruction": "vendor risk"}
    before = await rule_rows()

    tried = await world.editor.client.post(url, json=draft(world.general, action=action))
    assert tried.status_code == 200, tried.text
    assert tried.json()["status"] == "would_write"
    assert tried.json()["statements"]
    assert await rule_rows() == before
    # Only on a page the caller may reach, and edit.
    viewer = await world.viewer.client.post(url, json=draft(world.general, action=action))
    assert viewer.status_code == 404
    other = await create(world.admin, world.general, "Admin page", level_rank=20)
    action["page_id"] = other["id"]
    assert (
        await world.editor.client.post(url, json=draft(world.general, action=action))
    ).status_code == 404
