"""What the automation screens need from the API: schemas, dry runs of unsaved rules, examples,
run history paging, placing living blocks, labels and block states."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits
from syna.audit.models import AuditEvent
from syna.automations import actions, engine, service
from syna.automations.models import AutomationRule, AutomationRun, RunStatus
from syna.db import SessionLocal
from syna.main import app
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.messaging import tasks as messaging_tasks
from syna.permissions import Principal

from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    only_defaults,
    rules,
    run_due,
    runs_of,
)
from .conftest import Api, World
from .messaging import create_channel, post
from .search_support import imported, note
from .test_pages import create, write

LONG = "The quarterly launch plan. " * 80
INSTRUCTION = "vendor risk"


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


async def test_dry_runs_count_against_limits_of_their_own(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saved rules per rule, unsaved ones per caller, both per workspace; never runs."""
    await only_defaults(world.acme)
    monkeypatch.setattr(engine, "_now", lambda: datetime(2026, 5, 4, 10, 30, 15, tzinfo=UTC))
    monkeypatch.setattr(limits, "AUTOMATION_PREVIEWS_PER_RULE_PER_HOUR", 2)
    monkeypatch.setattr(limits, "AUTOMATION_PREVIEWS_PER_CALLER_PER_HOUR", 1)
    monkeypatch.setattr(limits, "AUTOMATION_PREVIEWS_PER_WORKSPACE_PER_MINUTE", 4)
    item = await note(db, world.admin, world.general, "Plan", LONG)
    saved = await create_rule(
        world.editor,
        world.acme,
        name="Summaries",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "summarise", "min_chars": 10},
    )
    tried = f"/automation-rules/{saved['id']}/dry-run"
    unsaved = f"/workspaces/{world.acme}/automation-rules/dry-run"
    body = draft(world.general, item_id=str(item.id))

    statuses = [
        (await world.editor.client.post(tried, json={"item_id": str(item.id)})).status_code
        for _ in range(3)
    ]
    assert statuses == [200, 200, 429]
    first = await world.editor.client.post(unsaved, json=body)
    assert first.status_code == 200, first.text
    again = await world.editor.client.post(unsaved, json=body)
    assert again.status_code == 429
    assert again.json()["code"] == "automation_rule.rate_limited"
    assert again.json()["params"]["retry_after"] > 0
    # Another person, within their own allowance, meets the workspace's.
    other = await world.admin.client.post(unsaved, json=body)
    assert other.status_code == 200, other.text
    full = await world.owner.client.post(unsaved, json=body)
    assert full.status_code == 429

    # Real runs keep their own limits.
    run = await world.editor.client.post(f"/automation-rules/{saved['id']}/run")
    assert run.status_code == 202, run.text
    await run_due()
    assert [run.status for run in await runs_of(saved["id"])] == [RunStatus.SUCCEEDED]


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


# --- What would this match ----------------------------------------------------------


async def test_the_editor_sees_the_latest_items_a_rule_would_match(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    created = [
        await note(db, world.admin, world.general, f"Launch {number}", "The launch plan.")
        for number in range(12)
    ]
    await note(db, world.admin, world.general, "Lunch", "Pasta on Friday.")
    await note(db, world.owner, world.general, "Launch board", "Launch.", level_rank=20)
    await note(db, world.owner, world.general, "Launch top", "Launch.", level_rank=30)
    saved = await create_rule(
        world.editor,
        world.acme,
        name="Launch",
        project_id=world.general,
        trigger={"type": "memory_item"},
        conditions={"text_contains": "launch"},
        action={"type": "classify", "labels": ["plan"]},
    )
    newest_first = [str(item.id) for item in reversed(created)]

    saved_url = f"/automation-rules/{saved['id']}/matches"
    shown = await world.editor.client.get(saved_url)
    assert shown.status_code == 200, shown.text
    assert [item["id"] for item in shown.json()["items"]] == newest_first[:10]
    few = await world.editor.client.get(saved_url, params={"limit": 3})
    assert [item["id"] for item in few.json()["items"]] == newest_first[:3]
    assert (await world.editor.client.get(saved_url, params={"limit": 0})).status_code == 422

    # A definition in the body gives the same examples, and a rule of the editor's own cannot
    # show what they cannot read (the admin reads the board's level, the editor does not).
    url = f"/workspaces/{world.acme}/automation-rules/matches"
    body = {
        "project_id": world.general,
        "trigger": {"type": "memory_item"},
        "conditions": {"text_contains": "launch"},
        "action": {"type": "classify", "labels": ["plan"]},
    }
    unsaved = await world.editor.client.post(url, json=body, params={"limit": 3})
    assert unsaved.status_code == 200, unsaved.text
    assert unsaved.json() == few.json()
    wide = {**body, "project_id": None}
    assert (await world.editor.client.post(url, json=wide)).status_code == 403
    admin = await world.admin.client.post(url, json=wide, params={"limit": 50})
    titles = {item["title"] for item in admin.json()["items"]}
    assert "Launch board" in titles
    assert "Launch top" not in titles
    assert "Lunch" not in titles


async def test_examples_hold_only_what_both_the_owner_and_the_caller_can_read(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    await note(db, world.admin, world.general, "Plan", "Plan.")
    await note(db, world.owner, world.general, "Board", "Board.", level_rank=20)
    saved = await create_rule(
        world.editor,
        world.acme,
        name="Everything",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "classify", "labels": ["plan"]},
    )
    url = f"/automation-rules/{saved['id']}/matches"

    # The admin reads the board, but the rule runs as the editor, who does not: not an example.
    admin = await world.admin.client.get(url)
    assert admin.status_code == 200, admin.text
    assert [item["title"] for item in admin.json()["items"]] == ["Plan"]
    # The editor does not know what the owner of a rule they cannot change reads.
    assert (await world.viewer.client.get(url)).status_code == 403
    hidden = await create_rule(
        world.owner,
        world.acme,
        name="Secret",
        project_id=world.secret,
        trigger={"type": "manual"},
        action={"type": "classify", "labels": ["plan"]},
    )
    assert (
        await world.editor.client.get(f"/automation-rules/{hidden['id']}/matches")
    ).status_code == 404
    token, _ = await api.token(world.editor)
    body = {
        "project_id": world.general,
        "trigger": {"type": "manual"},
        "action": {"type": "classify", "labels": ["plan"]},
    }
    refused = await token.post(f"/workspaces/{world.acme}/automation-rules/matches", json=body)
    assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")


async def test_examples_and_unsaved_previews_follow_the_conversations_option_of_a_token(
    api: Api, world: World, db: AsyncSession
) -> None:
    """Examples read memory: a token without the conversations option receives nothing a
    conversation contributed, and a rule that is not saved yet is never tried with a token."""
    await only_defaults(world.acme)
    await note(db, world.editor, world.general, "Plan", "OUTAGE drill planned.")
    channel = await create_channel(world.editor, world.general, "incidents")
    await post(world.editor, channel, "OUTAGE in the launch pipeline")
    await messaging_tasks.sync_memory.func(conversation_id=channel["id"])
    definition = {
        "project_id": world.general,
        "trigger": {"type": "manual"},
        "conditions": {"text_contains": "OUTAGE"},
        "action": {"type": "classify", "labels": ["incident"]},
    }
    saved = await create_rule(world.editor, world.acme, name="Outages", **definition)
    url = f"/automation-rules/{saved['id']}/matches"

    def sources(response) -> set[str]:
        assert response.status_code == 200, response.text
        return {item["source_type"] for item in response.json()["items"]}

    session = await world.editor.client.get(url)
    assert "messaging" in sources(session)
    assert len(session.json()["items"]) == 2
    without, _ = await api.token(world.editor)
    plain = await without.get(url)
    assert "messaging" not in sources(plain)
    assert [item["title"] for item in plain.json()["items"]] == ["Plan"]
    assert "launch pipeline" not in plain.text
    opted, _ = await api.token(world.editor, include_conversations=True)
    assert "messaging" in sources(await opted.get(url))

    unsaved = f"/workspaces/{world.acme}/automation-rules"
    for token in (without, opted):
        for path, body in (("matches", definition), ("dry-run", definition)):
            refused = await token.post(f"{unsaved}/{path}", json=body)
            assert (refused.status_code, refused.json()["code"]) == (
                403,
                "auth.session_required",
            ), refused.text


async def test_a_page_trigger_matches_the_mirrors_of_its_pages(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    await note(db, world.admin, world.general, "A note", "Plan.")
    first = await create(world.editor, world.general, "First")
    await create(world.editor, world.general, "Second")
    url = f"/workspaces/{world.acme}/automation-rules/matches"
    body = {
        "project_id": world.general,
        "trigger": {"type": "page"},
        "action": {"type": "classify", "labels": ["plan"]},
    }
    await run_due()
    everything = await world.editor.client.post(url, json=body)
    assert {item["kind"] for item in everything.json()["items"]} == {"page"}
    assert {item["title"] for item in everything.json()["items"]} == {"First", "Second"}
    one = await world.editor.client.post(
        url, json={**body, "trigger": {"type": "page", "page_id": first["id"]}}
    )
    assert [item["title"] for item in one.json()["items"]] == ["First"]


# --- Run history ------------------------------------------------------------------


async def history(
    actor, rule_id: str, rule_runs: list[tuple[RunStatus, uuid.UUID | None]]
) -> list[str]:
    """Runs of a rule written as rows, oldest first; returns their ids in that order."""
    ids = []
    async with SessionLocal() as session:
        for number, (status, target) in enumerate(rule_runs):
            run = AutomationRun(
                rule_id=uuid.UUID(rule_id),
                workspace_id=(await session.get(AutomationRule, uuid.UUID(rule_id))).workspace_id,
                trigger="manual" if target is None else "memory_item",
                dedupe_key=f"test:{number}",
                status=status,
                target_type=None if target is None else "memory_item",
                target_id=target,
                # A run on no single target that read nothing: anyone who edits the rule knows.
                input_ids=[] if target is None else None,
                created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=number),
            )
            session.add(run)
            await session.flush()
            ids.append(str(run.id))
        await session.commit()
    return ids


async def test_run_history_pages_by_cursor_and_filters_by_outcome(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Facts",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "summarise", "min_chars": 10},
    )
    pattern = [RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.SKIPPED] * 4
    ids = await history(world.editor, rule["id"], [(status, None) for status in pattern])
    newest_first = list(reversed(ids))
    url = f"/automation-rules/{rule['id']}/runs"

    first = await world.editor.client.get(url, params={"limit": 5})
    assert first.status_code == 200, first.text
    assert [run["id"] for run in first.json()["items"]] == newest_first[:5]
    pages = [first.json()]
    while pages[-1]["next_cursor"]:
        more = await world.editor.client.get(
            url, params={"limit": 5, "cursor": pages[-1]["next_cursor"]}
        )
        pages.append(more.json())
    assert [run["id"] for page in pages for run in page["items"]] == newest_first
    assert [len(page["items"]) for page in pages] == [5, 5, 2]

    for outcome, status in (("done", "succeeded"), ("skipped", "skipped"), ("failed", "failed")):
        shown = await world.editor.client.get(url, params={"outcome": outcome, "limit": 3})
        assert {run["status"] for run in shown.json()["items"]} == {status}, outcome
        assert len(shown.json()["items"]) == 3
        rest = await world.editor.client.get(
            url, params={"outcome": outcome, "limit": 3, "cursor": shown.json()["next_cursor"]}
        )
        assert len(rest.json()["items"]) == 1
        assert rest.json()["next_cursor"] is None
    assert (await world.editor.client.get(url, params={"outcome": "lost"})).status_code == 422
    assert (await world.editor.client.get(url, params={"cursor": "nonsense"})).status_code == 422


async def test_run_history_pages_hold_only_what_the_caller_may_know(
    world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Summaries",
        project_id=world.general,
        trigger={"type": "memory_item"},
        action={"type": "summarise", "min_chars": 10},
    )
    shown = [await note(db, world.owner, world.general, f"Plan {n}", LONG) for n in range(3)]
    hidden = [
        await note(db, world.owner, world.general, f"Board {n}", LONG, level_rank=30)
        for n in range(3)
    ]
    # Oldest first: the hidden ones sit between what the editor may see.
    order = [shown[0], hidden[0], hidden[1], shown[1], hidden[2], shown[2]]
    ids = await history(world.owner, rule["id"], [(RunStatus.SUCCEEDED, item.id) for item in order])
    url = f"/automation-rules/{rule['id']}/runs"

    seen = []
    cursor = None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = (await world.editor.client.get(url, params=params)).json()
        assert len(page["items"]) <= 2
        seen += [run["id"] for run in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [ids[5], ids[3], ids[0]]
    # The owner sees every run.
    everything = (await world.owner.client.get(url, params={"limit": 50})).json()["items"]
    assert [run["id"] for run in everything] == list(reversed(ids))


# --- The time zone of schedules ---------------------------------------------------


async def test_members_read_the_time_zone_their_schedules_follow(world: World) -> None:
    assert (await world.editor.client.get(f"/workspaces/{world.acme}")).json()["time_zone"] == "UTC"
    changed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    assert changed.status_code == 200, changed.text

    for actor in (world.editor, world.viewer):
        one = await actor.client.get(f"/workspaces/{world.acme}")
        assert one.json()["time_zone"] == "Europe/Rome"
        listed = await actor.client.get("/workspaces")
        assert {entry["id"]: entry["time_zone"] for entry in listed.json()}[world.acme] == (
            "Europe/Rome"
        )
    # The admin settings stay for admins.
    assert (await world.editor.client.get(f"/workspaces/{world.acme}/settings")).status_code == 403


# --- Placing a living block ------------------------------------------------------


def layout(snapshot: dict) -> list[str]:
    """The top-level blocks of a page: their text, or `living` for a living block."""
    [group] = snapshot["content"]
    found = []
    for container in group["content"]:
        first = container["content"][0]
        if first["type"] == "livingBlock":
            found.append("living")
        else:
            found.append("".join(part["text"] for part in first.get("content", [])))
    return found


def block_ids(snapshot: dict) -> list[str]:
    [group] = snapshot["content"]
    return [container["attrs"]["id"] for container in group["content"]]


async def stored(actor, page: dict) -> dict:
    response = await actor.client.get(f"/pages/{page['id']}/content")
    assert response.status_code == 200, response.text
    return response.json()["content"]


async def place(actor, page: dict, **position) -> object:
    return await actor.client.post(
        f"/pages/{page['id']}/living-blocks",
        json={"instruction": "vendor risk", "trigger": {"type": "manual"}, **position},
    )


async def test_a_living_block_goes_where_the_editor_puts_it(world: World, model: FakeModel) -> None:
    page = await create(world.editor, world.general, "Risks")
    await write(world.editor, page, "One\nTwo\nThree")
    one, two, three = block_ids(await stored(world.editor, page))

    after = await place(world.editor, page, after_block_id=two)
    assert after.status_code == 201, after.text
    assert layout(await stored(world.editor, page)) == ["One", "Two", "living", "Three"]
    start = await place(world.editor, page, at_start=True)
    assert start.status_code == 201, start.text
    assert layout(await stored(world.editor, page)) == ["living", "One", "Two", "living", "Three"]
    # Without a place it still goes to the end.
    end = await place(world.editor, page)
    assert end.status_code == 201, end.text
    assert layout(await stored(world.editor, page))[-1] == "living"
    assert layout(await stored(world.editor, page))[:-1] == [
        "living",
        "One",
        "Two",
        "living",
        "Three",
    ]
    # After another living block is fine: the block itself is a block of the page.
    first_living = block_ids(await stored(world.editor, page))[0]
    again = await place(world.editor, page, after_block_id=first_living)
    assert again.status_code == 201, again.text
    assert layout(await stored(world.editor, page))[:3] == ["living", "living", "One"]
    assert one != three


async def test_a_place_that_is_not_in_the_page_creates_nothing(
    world: World, model: FakeModel
) -> None:
    page = await create(world.editor, world.general, "Risks")
    await write(world.editor, page, "One\nTwo")
    other = await create(world.editor, world.general, "Other")
    await write(world.editor, other, "Elsewhere")
    [elsewhere] = block_ids(await stored(world.editor, other))
    [one, _] = block_ids(await stored(world.editor, page))
    before = len(await rules(world.editor, world.acme))

    for position in (
        {"after_block_id": str(uuid.uuid4())},
        {"after_block_id": elsewhere},
        {"after_block_id": one, "at_start": True},
        {"after_block_id": ""},
    ):
        refused = await place(world.editor, page, **position)
        assert refused.status_code == 422, (position, refused.text)
    assert len(await rules(world.editor, world.acme)) == before
    assert layout(await stored(world.editor, page)) == ["One", "Two"]

    # What a rule generated is replaced at every refresh: nothing goes inside it.
    placed = await place(world.editor, page, after_block_id=one)
    assert placed.status_code == 201, placed.text
    snapshot = await stored(world.editor, page)
    [group] = snapshot["content"]
    living_container = group["content"][1]
    generated = living_container["content"][1]["content"][0]["attrs"]["id"]
    inside = await place(world.editor, page, after_block_id=generated)
    assert inside.status_code == 422, inside.text
    # Only editors of the page place blocks in it.
    assert (await place(world.viewer, page, at_start=True)).status_code == 404


# --- Labels: the filter and who put them there ---------------------------------------


async def get_item(actor, item_id) -> dict:
    response = await actor.client.get(f"/memory/items/{item_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_the_memory_list_filters_by_label(world: World, db: AsyncSession) -> None:
    team = await world.editor.client.post(
        "/memory/items",
        json={"project_id": world.general, "title": "Standup", "body": "x", "labels": ["team"]},
    )
    await world.editor.client.post(
        "/memory/items",
        json={"project_id": world.general, "title": "Lunch", "body": "x", "labels": ["food"]},
    )
    await world.editor.client.post(
        "/memory/items", json={"project_id": world.general, "title": "Bare", "body": "x"}
    )
    # A label only items the viewer cannot read carry matches nothing for them.
    board = await world.owner.client.post(
        "/memory/items",
        json={
            "project_id": world.general,
            "title": "Board",
            "body": "x",
            "labels": ["team"],
            "level_rank": 30,
        },
    )
    assert board.status_code == 201, board.text

    async def titles(actor, **params) -> list[str]:
        response = await actor.client.get(
            "/memory/items", params={"workspace_id": world.acme, **params}
        )
        assert response.status_code == 200, response.text
        return [item["title"] for item in response.json()["items"]]

    assert await titles(world.editor, label="team") == ["Standup"]
    assert await titles(world.owner, label="team") == ["Board", "Standup"]
    assert await titles(world.editor, label="food") == ["Lunch"]
    assert await titles(world.editor, label="unknown") == []
    assert await titles(world.editor, label="Team") == []
    assert sorted(await titles(world.editor)) == ["Bare", "Lunch", "Standup"]
    assert team.json()["labels"] == ["team"]


async def test_each_label_says_whether_a_rule_or_a_person_put_it_there(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    created = await world.editor.client.post(
        "/memory/items",
        json={
            "project_id": world.general,
            "title": "Plan",
            "body": "The launch plan.",
            "labels": ["team"],
            "level_rank": 0,
        },
    )
    item_id = created.json()["id"]
    assert created.json()["label_origins"] == {
        "team": {
            "kind": "person",
            "user_id": str(world.editor.id),
            "rule_id": None,
            "rule_name": None,
        }
    }
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Label plans",
        project_id=world.general,
        trigger={"type": "memory_item", "debounce_seconds": 0},
        action={"type": "classify", "labels": ["plan", "other"]},
    )
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()

    detail = await get_item(world.viewer, item_id)
    assert detail["labels"] == ["team", "plan"]
    assert detail["label_origins"]["team"]["kind"] == "person"
    # Everyone who reads the item sees which rule labelled it: the rule is theirs to read.
    assert detail["label_origins"]["plan"] == {
        "kind": "rule",
        "user_id": None,
        "rule_id": rule["id"],
        "rule_name": "Label plans",
    }
    listed = await world.viewer.client.get("/memory/items", params={"workspace_id": world.acme})
    assert listed.json()["items"][0]["label_origins"] == detail["label_origins"]

    # The editor's own change: new labels are theirs, the rule's label is gone with its entry.
    edited = await world.editor.client.patch(
        f"/memory/items/{item_id}", json={"labels": ["team", "risk"]}
    )
    assert edited.status_code == 200, edited.text
    assert {label: origin["kind"] for label, origin in edited.json()["label_origins"].items()} == {
        "team": "person",
        "risk": "person",
    }

    # The rule labels it again; once it is deleted nobody learns which rule it was.
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    assert (await get_item(world.viewer, item_id))["label_origins"]["plan"]["kind"] == "rule"
    assert (await world.editor.client.delete(f"/automation-rules/{rule['id']}")).status_code == 204
    gone = (await get_item(world.viewer, item_id))["label_origins"]["plan"]
    assert gone == {"kind": "rule", "user_id": None, "rule_id": None, "rule_name": None}


async def test_a_rule_is_named_only_to_people_who_can_read_it(
    world: World, db: AsyncSession
) -> None:
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Label plans",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "classify", "labels": ["plan"]},
    )
    rule_id = uuid.UUID(rule["id"])
    editor = Principal(user_id=world.editor.id)
    # A token limited to another project does not reach the rule's project.
    narrow = Principal(
        user_id=world.editor.id,
        project_ids=frozenset({uuid.UUID(world.secret)}),
        token_id=uuid.uuid4(),
    )
    outsider = Principal(user_id=world.outsider.id)

    assert await service.readable_rule_names(db, editor, [rule_id]) == {rule_id: "Label plans"}
    assert await service.readable_rule_names(db, narrow, [rule_id]) == {}
    assert await service.readable_rule_names(db, outsider, [rule_id]) == {}
    assert await service.readable_rule_names(db, editor, []) == {}


async def test_a_change_in_the_source_replaces_the_labels_and_their_origins(
    world: World, db: AsyncSession
) -> None:
    connection_id = uuid.uuid4()
    fields = {"external_id": "issue-1", "connection_id": connection_id}
    item = await imported(db, world.general, "Outage", "Down.", labels=["p1"], **fields)
    await memory.set_labels(db, item.id, add=["incident"], rule_id=uuid.uuid4())
    await db.commit()
    shown = (await get_item(world.owner, item.id))["label_origins"]
    assert {label: origin["kind"] for label, origin in shown.items()} == {
        "p1": "unknown",
        "incident": "rule",
    }

    await imported(db, world.general, "Outage", "Back up.", labels=["p2"], **fields)
    changed = await get_item(world.owner, item.id)
    assert changed["labels"] == ["p2"]
    assert {label: origin["kind"] for label, origin in changed["label_origins"].items()} == {
        "p2": "unknown"
    }


# --- The state of a living block -----------------------------------------------------


def block_state(snapshot: dict) -> str:
    [block] = [
        container["content"][0]["attrs"]
        for container in _containers(snapshot)
        if container["content"][0]["type"] == "livingBlock"
    ]
    return block["state"]


def _containers(snapshot: dict) -> list[dict]:
    [group] = snapshot["content"]
    return group["content"]


async def api_states(actor, page: dict) -> list[str]:
    response = await actor.client.get(f"/pages/{page['id']}/living-blocks")
    assert response.status_code == 200, response.text
    return [block["content_state"] for block in response.json()]


async def test_a_living_block_carries_a_state_clients_can_translate(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract ends")
    page = await create(world.editor, world.general, "Risks")
    created = await place(world.editor, page)
    assert created.status_code == 201, created.text
    rule = created.json()

    # Waiting for its first refresh: the text says so for readers of text, the state for the app.
    assert block_state(await stored(world.editor, page)) == "preparing"
    assert await api_states(world.editor, page) == ["preparing"]
    await run_due()
    assert block_state(await stored(world.editor, page)) == "ready"
    assert await api_states(world.editor, page) == ["ready"]

    # A refresh that fails leaves what was there and says it failed.
    model.status = 400
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    assert (await runs_of(rule["id"]))[-1].status is RunStatus.FAILED
    assert block_state(await stored(world.editor, page)) == "failed"
    assert "Everything is on track." in json.dumps(await stored(world.editor, page))
    assert await api_states(world.editor, page) == ["failed"]

    # The same content again (nothing changed) still ends the failure.
    model.status = 200
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    assert block_state(await stored(world.editor, page)) == "ready"
    assert await api_states(world.editor, page) == ["ready"]

    # When what it cited leaves the page's scope it waits for a refresh again.
    [item] = (await db.scalars(select(MemoryItem).where(MemoryItem.title == "Contract"))).all()
    await world.owner.client.put(f"/memory/items/{item.id}/level", json={"level_rank": 20})
    assert block_state(await stored(world.editor, page)) == "pending"
    assert await api_states(world.editor, page) == ["pending"]
    await run_due()
    assert await api_states(world.editor, page) == ["empty"]
    assert block_state(await stored(world.editor, page)) == "empty"


# --- A refresh that changes nothing --------------------------------------------------


async def test_a_refresh_that_produced_the_same_block_says_so(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract ends")
    page = await create(world.editor, world.general, "Risks")
    rule = (await place(world.editor, page)).json()
    await run_due()
    version = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()["version"]
    revisions = (await world.editor.client.get(f"/pages/{page['id']}/revisions")).json()

    # What the refresh would do, before it is done: the same.
    dry = f"/automation-rules/{rule['id']}/dry-run"
    same = (await world.editor.client.post(dry, json={})).json()
    assert (same["status"], same["unchanged"], same["skipped"]) == (
        "skipped",
        True,
        {"unchanged": 1},
    )
    assert same["statements"]

    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    first, second = await runs_of(rule["id"])
    assert (first.written_count, first.skipped) == (1, {})
    assert (second.written_count, second.skipped) == (0, {"unchanged": 1})
    listed = (await world.editor.client.get(f"/automation-rules/{rule['id']}/runs")).json()
    assert [(run["unchanged"], run["written_count"]) for run in listed["items"]] == [
        (True, 0),
        (False, 1),
    ]
    # The page was not written again: same version, no new revision.
    after = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()
    assert after["version"] == version
    assert (await world.editor.client.get(f"/pages/{page['id']}/revisions")).json() == revisions

    # Once the sources differ the preview says the block would change.
    await note(db, world.editor, world.general, "Backups", f"{INSTRUCTION}: no backups")
    model.replies.append(
        lambda body: {
            "statements": [{"text": "Two risks.", "source_ids": FakeModel.source_ids(body)}]
        }
    )
    changed = (await world.editor.client.post(dry, json={})).json()
    assert (changed["status"], changed["unchanged"]) == ("would_write", False)


async def test_an_item_rule_that_would_write_what_is_there_says_so(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Summaries",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "summarise", "min_chars": 10},
    )
    item = await note(db, world.editor, world.general, "Plan", LONG)
    dry = f"/automation-rules/{rule['id']}/dry-run"

    first = (await world.editor.client.post(dry, json={"item_id": str(item.id)})).json()
    assert (first["status"], first["unchanged"]) == ("would_write", False)
    await memory.set_summary(db, item.id, first["summary"])
    await db.commit()
    again = (await world.editor.client.post(dry, json={"item_id": str(item.id)})).json()
    assert (again["status"], again["unchanged"], again["skipped"]) == (
        "skipped",
        True,
        {"unchanged": 1},
    )


# --- Rules are for people at a browser -------------------------------------------------


async def test_a_token_creates_and_takes_over_no_rule(
    api: Api, world: World, model: FakeModel
) -> None:
    await only_defaults(world.acme)
    token, _ = await api.token(world.editor)
    manual = {"type": "manual"}
    action = {"type": "summarise", "min_chars": 10}
    page = await create(world.editor, world.general, "Risks")
    saved = await create_rule(
        world.editor,
        world.acme,
        name="Mine",
        project_id=world.general,
        trigger=manual,
        action=action,
    )
    admin_token, _ = await api.token(world.admin)
    known = len(await rules(world.editor, world.acme))

    refused = [
        await token.post(
            f"/workspaces/{world.acme}/automation-rules",
            json={"name": "x", "project_id": world.general, "trigger": manual, "action": action},
        ),
        await token.patch(f"/automation-rules/{saved['id']}", json={"action": action}),
        await token.post(f"/pages/{page['id']}/living-blocks", json={"instruction": "vendor risk"}),
        await admin_token.post(f"/automation-rules/{saved['id']}/take-ownership"),
        await admin_token.post(f"/automation-rules/{saved['id']}/restore-default"),
    ]
    for response in refused:
        assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")
    assert len(await rules(world.editor, world.acme)) == known
    # Reading and running what exists stays open to a token.
    assert (await token.get(f"/automation-rules/{saved['id']}")).status_code == 200
