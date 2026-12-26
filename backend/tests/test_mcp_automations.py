"""Automation rules through the MCP server: read with their runs, written and run by agents
within the limits of the token that wrote them, and those limits on every run."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.auth.service import revoke_credentials
from syna.automations.models import AutomationRule, AutomationWebhookDelivery, RunStatus
from syna.db import SessionLocal
from syna.mcp.server import rate_limit

from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    load_rule,
    only_defaults,
    run_due,
    runs_of,
)
from .conftest import Actor, Api, World
from .connection_fakes import Scenario, install
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok
from .search_support import note
from .test_automations_database_rows import action as row_action
from .test_automations_living import add_block
from .test_automations_webhooks import Receiver, create_webhook, public_dns, receiver  # noqa: F401
from .test_connections_api import activate
from .test_connections_api import create as create_connection
from .test_mcp_conversations import revoke
from .test_pages import create

WRITE_TOOLS = {"create_automation", "update_automation", "resume_automation", "run_automation"}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


async def token(api: Api, actor: Actor, **fields) -> dict:
    _, created = await api.token(actor, **fields)
    return created


def digest(page: dict, **fields) -> dict:
    return {
        "name": "Weekly",
        "trigger": {"type": "manual"},
        "action": {"type": "digest", "page_id": page["id"]},
        **fields,
    }


async def rule_out(actor: Actor, rule_id: str) -> dict:
    response = await actor.client.get(f"/automation-rules/{rule_id}")
    assert response.status_code == 200, response.text
    return response.json()


# --- The catalogue --------------------------------------------------------------------


async def test_read_only_tokens_read_rules_and_write_none(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Weekly")
    async with connect((await token(api, world.editor, read_only=True))["token"]) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        refused = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    assert "get_automation" in names
    assert not names & WRITE_TOOLS
    assert refused.error["code"] == "tool.not_found"
    async with connect((await token(api, world.editor))["token"]) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names >= WRITE_TOOLS | {"get_automation"}
    # Removing the limits of an agent stays with a person.
    assert not any("limit" in name for name in names)


# --- Writing, reading, running ---------------------------------------------------------


async def test_an_agent_creates_reads_changes_and_runs_a_rule(
    api: Api, world: World, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Weekly")
    await note(db, world.editor, world.general, "Roadmap", "Q3 roadmap.")
    created_token = await token(api, world.editor, name="Planner")
    async with connect(created_token["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
        rule_id = created.data["automation"]["id"]
        renamed = await ok(client, "update_automation", id=rule_id, name="Monday digest")
        ran = await ok(client, "run_automation", id=rule_id)
        await run_due()
        read = await ok(client, "get_automation", id=rule_id)

    automation = created.data["automation"]
    assert automation["owner_id"] == str(world.editor.id)
    assert automation["agent_limits"] == {
        "token_name": "Planner",
        "project_ids": None,
        "max_level_rank": None,
        "include_conversations": False,
    }
    assert "within the limits of the token “Planner”" in created.text
    assert renamed.data["automation"]["name"] == "Monday digest"
    assert ran.data["queued"] is True
    [run] = read.data["runs"]
    assert run["status"] == "succeeded"
    assert run["written"] == 1
    assert "Last runs (UTC):" in read.text
    stored = await load_rule(rule_id)
    assert stored.envelope is not None
    assert stored.envelope["token_id"] == created_token["id"]
    # The REST answer shows the limits too, for the note of the interface.
    assert (await rule_out(world.editor, rule_id))["agent_limits"]["token_name"] == "Planner"
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert sorted(e["metadata"]["tool"] for e in events) == [
        "create_automation",
        "run_automation",
        "update_automation",
    ]
    assert {e["target_id"] for e in events} == {rule_id}


async def test_an_invalid_rule_and_a_living_block_are_refused(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Weekly")
    async with connect((await token(api, world.editor))["token"]) as client:
        invalid = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            name="Broken",
            trigger={"type": "schedule", "every": "daily"},
            action={"type": "digest", "page_id": page["id"]},
        )
        living = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            name="Block",
            trigger={"type": "manual"},
            action={"type": "living_block", "page_id": page["id"], "instruction": "risks"},
        )
    assert invalid.error["code"] == "automation_rule.invalid"
    assert "HH:MM" in invalid.error["message"]
    assert living.error["code"] == "automation_rule.living_block_page"


async def test_an_agent_changes_the_shape_of_a_living_block_on_its_page(
    api: Api, world: World
) -> None:
    page = await create(world.editor, world.general, "Weekly")
    other = await create(world.editor, world.general, "Other")
    block = await add_block(world.editor, page)
    async with connect((await token(api, world.editor))["token"]) as client:
        read = await ok(client, "get_automation", id=block["id"])
        action = read.data["automation"]["action"]
        changed = await ok(
            client, "update_automation", id=block["id"], action={**action, "shape": "table"}
        )
        unknown = await call(
            client, "update_automation", id=block["id"], action={**action, "shape": "iframe"}
        )
        moved = await call(
            client, "update_automation", id=block["id"], action={**action, "page_id": other["id"]}
        )
    assert action["shape"] == "auto"
    assert changed.data["automation"]["action"] == {**action, "shape": "table"}
    assert '"shape":"table"' in changed.text
    # What an agent changed runs within the limits of its token.
    assert changed.data["automation"]["agent_limits"] is not None
    assert unknown.error["code"] == "automation_rule.invalid"
    assert "auto|list|headings|callouts|table|todos|columns|numbers" in unknown.error["message"]
    assert moved.error["code"] == "automation_rule.living_block_page"
    [listed] = (await world.editor.client.get(f"/pages/{page['id']}/living-blocks")).json()
    assert listed["shape"] == "table"


async def test_an_agent_changes_a_part_of_a_living_block_and_leaves_the_rest(
    api: Api, world: World
) -> None:
    page = await create(world.editor, world.general, "Weekly")
    block = await add_block(world.editor, page)
    async with connect((await token(api, world.editor))["token"]) as client:
        await ok(client, "update_automation", id=block["id"], action={"shape": "table"})
        changed = await ok(
            client,
            "update_automation",
            id=block["id"],
            action={"type": "living_block", "instruction": "late vendors"},
        )
        unknown = await call(client, "update_automation", id=block["id"], action={"colour": "red"})
    assert changed.data["automation"]["action"] == {
        **block["action"], "shape": "table", "instruction": "late vendors"
    }  # fmt: skip
    assert unknown.error["code"] == "automation_rule.invalid"


async def test_rules_writing_back_to_an_external_system_stay_with_a_person(
    api: Api, world: World
) -> None:
    page = await create(world.editor, world.general, "Weekly")
    rule = await create_rule(world.editor, world.acme, project_id=world.general, **digest(page))
    write_back = {
        "type": "connection_action",
        "connection_id": str(uuid.uuid4()),
        "action": "create_issue",
        "inputs": {"title": "{{item.title}}"},
    }
    # A rule a person set up to write back, as far as the agent can tell.
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationRule)
            .where(AutomationRule.id == uuid.UUID(rule["id"]))
            .values(action=write_back)
        )
        await session.commit()
    async with connect((await token(api, world.editor))["token"]) as client:
        created = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            name="To the tracker",
            trigger={"type": "memory_item"},
            action=write_back,
        )
        changed = await call(client, "update_automation", id=rule["id"], name="Renamed")
        resumed = await call(client, "resume_automation", id=rule["id"])
        ran = await call(client, "run_automation", id=rule["id"])
    for refused in (created, changed, resumed, ran):
        assert refused.error["code"] == "automation_rule.connection_action"
    assert (await load_rule(rule["id"])).envelope is None
    assert await runs_of(rule["id"]) == []


async def test_a_database_rule_writing_back_in_a_step_stays_with_a_person(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    scenario = install(monkeypatch, Scenario())
    connection = await activate(
        world.owner, await create_connection(world.owner, world.acme, level_rank=10)
    )
    database = await create_database(world.owner, world.general)
    title = (await add_property(world.owner, database, "External title", "text"))["id"]
    write_back = row_action(
        database,
        {
            "type": "connection_action",
            "connection_id": connection["id"],
            "action": "create_note",
            "inputs": {},
            "property_inputs": {"title": title},
        },
    )
    # The same rule a person sets up in Syna.
    person_rule = await create_rule(
        world.owner,
        world.acme,
        project_id=database["project_id"],
        name="By hand",
        enabled=False,
        trigger={"type": "row_created"},
        action=write_back,
    )
    async with connect((await token(api, world.owner))["token"]) as client:
        created = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=database["project_id"],
            name="Write back",
            trigger={"type": "row_created"},
            action=write_back,
        )
        changed = await call(client, "update_automation", id=person_rule["id"], enabled=True)
        resumed = await call(client, "resume_automation", id=person_rule["id"])
        ran = await call(client, "run_automation", id=person_rule["id"])
    for refused in (created, changed, resumed, ran):
        assert refused.error["code"] == "automation_rule.connection_action", refused.error
    stored = await load_rule(person_rule["id"])
    assert stored.envelope is None
    assert stored.enabled is False
    await create_row(world.owner, database, "Internal", values={title: "Sent outside"})
    await run_due()
    await run_due()
    assert scenario.actions_run == []


async def test_targets_beyond_the_token_are_refused(api: Api, world: World) -> None:
    ops = await api.create_project(world.owner, world.acme, "Ops")
    general_page = await create(world.owner, world.general, "Weekly", level_rank=0)
    internal = await create(world.owner, world.general, "Internal", level_rank=10)
    ops_page = await create(world.owner, ops["id"], "Ops weekly", level_rank=0)
    limited = await token(api, world.owner, project_ids=[world.general], max_level_rank=0)
    async with connect(limited["token"]) as client:
        other_project = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=ops["id"],
            **digest(ops_page),
        )
        filtered = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(general_page, conditions={"project_ids": [ops["id"]]}),
        )
        above = await call(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(internal),
        )
        workspace_wide = await call(
            client, "create_automation", workspace_id=world.acme, **digest(general_page)
        )
        fine = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(general_page),
        )
    assert other_project.error["code"] == "project.not_found"
    assert filtered.error["code"] == "automation_rule.unknown_project"
    # Nothing says whether a page above the token's level exists.
    assert above.error["code"] == "automation_rule.not_found"
    assert workspace_wide.error["code"] == "permission.role_required"
    assert fine.data["automation"]["agent_limits"]["project_ids"] == [world.general]
    assert fine.data["automation"]["agent_limits"]["max_level_rank"] == 0


async def test_an_agent_changing_a_persons_rule_limits_it_to_its_token(
    api: Api, world: World
) -> None:
    ops = await api.create_project(world.owner, world.acme, "Ops")
    page = await create(world.owner, world.general, "Weekly")
    ops_page = await create(world.owner, ops["id"], "Ops weekly")
    rule = await create_rule(world.owner, world.acme, project_id=world.general, **digest(page))
    elsewhere = await create_rule(world.owner, world.acme, project_id=ops["id"], **digest(ops_page))
    assert rule["agent_limits"] is None
    limited = await token(api, world.owner, project_ids=[world.general], name="Scoped")
    async with connect(limited["token"]) as client:
        renamed = await ok(client, "update_automation", id=rule["id"], name="Renamed")
        hidden = await call(client, "update_automation", id=elsewhere["id"], name="Renamed")
    assert renamed.data["automation"]["agent_limits"]["project_ids"] == [world.general]
    assert "only within this token's limits" in tool_description("update_automation")
    assert hidden.error["code"] == "automation_rule.not_found"
    assert (await load_rule(rule["id"])).envelope["token_name"] == "Scoped"
    assert (await load_rule(elsewhere["id"])).envelope is None


async def test_another_persons_agent_changing_a_rule_makes_it_theirs(
    api: Api, world: World
) -> None:
    page = await create(world.owner, world.general, "Weekly", level_rank=0)
    narrow = await token(api, world.owner, project_ids=[world.general], max_level_rank=0)
    async with connect(narrow["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    rule_id = created.data["automation"]["id"]
    wide = await token(api, world.admin, name="Admin agent")
    async with connect(wide["token"]) as client:
        renamed = await ok(client, "update_automation", id=rule_id, name="Renamed")
    stored = await load_rule(rule_id)
    # The wider limits of the admin's token now go with the admin's own access, never the
    # owner's: the rule runs as the person whose agent changed it.
    assert stored.owner_id == world.admin.id
    assert renamed.data["automation"]["owner_id"] == str(world.admin.id)
    assert stored.envelope is not None
    assert stored.envelope["token_id"] == wide["id"]
    assert stored.envelope["project_ids"] is None
    [event] = await api.audit(world.owner, world.acme, action="automation_rule.update")
    assert event["metadata"]["previous_owner_id"] == str(world.owner.id)
    assert "becomes your own" in tool_description("update_automation")


async def test_an_agent_whose_person_could_not_own_the_rule_changes_nothing(
    api: Api, world: World
) -> None:
    page = await create(world.owner, world.general, "Weekly", level_rank=0)
    rule = await create_rule(
        world.owner,
        world.acme,
        project_id=world.general,
        **digest(page, conditions={"project_ids": [world.general, world.secret]}),
    )
    # The editor changes the project's rules, but does not reach the private project the
    # rule also reads: the rule cannot become theirs.
    async with connect((await token(api, world.editor))["token"]) as client:
        refused = await call(client, "update_automation", id=rule["id"], name="Mine now")
    assert refused.error["code"] == "automation_rule.unknown_project"
    stored = await load_rule(rule["id"])
    assert stored.owner_id == world.owner.id
    assert stored.name == "Weekly"
    assert stored.envelope is None


async def test_no_agent_resumes_a_rule_paused_for_a_revoked_token_nor_anothers_rule(
    api: Api, world: World
) -> None:
    page = await create(world.owner, world.general, "Weekly", level_rank=0)
    own = await token(api, world.owner, project_ids=[world.general])
    async with connect(own["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    rule_id = created.data["automation"]["id"]
    revoked = await world.owner.client.delete(
        f"/auth/tokens/{own['id']}", params={"stop_automations": True}
    )
    assert revoked.status_code == 204, revoked.text
    assert (await load_rule(rule_id)).pause_code == "agent_token_revoked"
    answers = []
    for actor in (world.admin, world.owner):
        async with connect((await token(api, actor))["token"]) as client:
            answers.append(await call(client, "resume_automation", id=rule_id))
            answers.append(await call(client, "update_automation", id=rule_id, name="Back"))
    for refused in answers:
        assert refused.error["code"] == "automation_rule.agent_token_revoked", refused.error
    stored = await load_rule(rule_id)
    assert stored.paused_at is not None
    assert stored.owner_id == world.owner.id
    assert stored.envelope["token_id"] == own["id"]
    assert "resume it in Syna" in stored.pause_reason

    # Paused for another reason, a rule resumes from its owner's agent only.
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationRule)
            .where(AutomationRule.id == uuid.UUID(rule_id))
            .values(envelope=None, pause_code="repeated_failures", pause_reason="Failed")
        )
        await session.commit()
    async with connect((await token(api, world.admin))["token"]) as client:
        other = await call(client, "resume_automation", id=rule_id)
    assert other.error["code"] == "automation_rule.owner_required"
    assert (await load_rule(rule_id)).paused_at is not None
    async with connect((await token(api, world.owner))["token"]) as client:
        resumed = await ok(client, "resume_automation", id=rule_id)
    assert resumed.data["automation"]["state"] == "active"
    assert (await load_rule(rule_id)).owner_id == world.owner.id


def tool_description(name: str) -> str:
    from syna.mcp import tools

    return tools.TOOLS[name].description


async def test_only_the_tokens_person_runs_a_rule(api: Api, world: World) -> None:
    page = await create(world.admin, world.general, "Weekly")
    rule = await create_rule(world.admin, world.acme, project_id=world.general, **digest(page))
    async with connect((await token(api, world.owner))["token"]) as client:
        refused = await call(client, "run_automation", id=rule["id"])
        read = await ok(client, "get_automation", id=rule["id"])
    assert refused.error["code"] == "automation_rule.owner_required"
    assert read.data["automation"]["id"] == rule["id"]


async def test_a_token_runs_only_rules_within_its_own_limits(api: Api, world: World) -> None:
    ops = await api.create_project(world.owner, world.acme, "Ops")
    page = await create(world.owner, world.general, "Weekly", level_rank=0)
    # A person's rule reaches everything its owner does.
    person_rule = await create_rule(
        world.owner, world.acme, project_id=world.general, **digest(page)
    )
    narrow = await token(api, world.owner, project_ids=[world.general], max_level_rank=10)
    async with connect(narrow["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    agent_rule = created.data["automation"]["id"]
    unlimited = await token(api, world.owner)
    async with connect(unlimited["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    every_project_rule = created.data["automation"]["id"]

    async def run(rule_id: str, **limits) -> str | None:
        async with connect((await token(api, world.owner, **limits))["token"]) as client:
            answer = await call(client, "run_automation", id=rule_id)
        return answer.error["code"] if answer.is_error else None

    beyond = "automation_rule.beyond_token"
    assert await run(person_rule["id"], project_ids=[world.general]) == beyond
    assert await run(person_rule["id"], max_level_rank=10) == beyond
    assert await run(person_rule["id"]) is None
    assert await run(agent_rule, project_ids=[world.general], max_level_rank=10) is None
    assert await run(agent_rule, project_ids=[world.general, ops["id"]]) is None
    assert await run(agent_rule, project_ids=[world.general], max_level_rank=0) == beyond
    assert await run(every_project_rule, project_ids=[world.general]) == beyond
    assert await run(every_project_rule, max_level_rank=0) == beyond
    assert "reaches more than this token" in tool_description("run_automation")


async def test_the_signing_secret_of_a_webhook_never_comes_through(
    api: Api,
    world: World,
    receiver: Receiver,  # noqa: F811
) -> None:
    webhook = await create_webhook(world)
    async with connect((await token(api, world.admin))["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            name="To n8n",
            trigger={"type": "memory_item", "debounce_seconds": 0},
            action={"type": "webhook", "webhook_id": webhook["id"], "fields": ["title"]},
        )
        read = await ok(client, "get_automation", id=created.data["automation"]["id"])
    for answer in (created, read):
        assert webhook["secret"] not in answer.dump()
        assert "secret" not in json.dumps(answer.data)
        assert "reveals or rotates it in Syna" in answer.text


# --- The limits on every run --------------------------------------------------------------


async def test_a_rule_an_agent_wrote_reads_only_within_its_token_projects(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    ops = await api.create_project(world.owner, world.acme, "Ops")
    page = await create(world.owner, world.general, "Risks", level_rank=0)
    inside = await note(
        db, world.owner, world.general, "Contract", "vendor risk: ends", level_rank=0
    )
    outside = await note(db, world.owner, ops["id"], "Supplier", "vendor risk: one", level_rank=0)
    # The owner's own block reads both projects: Ops is open to the whole workspace.
    rule = await add_block(world.owner, page, "vendor risk")
    await run_due()
    assert set(FakeModel.source_ids(model.bodies[-1])) == {str(inside.id), str(outside.id)}

    limited = await token(api, world.owner, project_ids=[world.general])
    async with connect(limited["token"]) as client:
        await ok(client, "update_automation", id=rule["id"], name="Vendor risk")
        await ok(client, "run_automation", id=rule["id"])
    await run_due()

    sent = model.prompts[-1]
    assert FakeModel.source_ids(model.bodies[-1]) == [str(inside.id)]
    assert str(outside.id) not in sent
    assert "Supplier" not in sent
    assert (await runs_of(rule["id"]))[-1].status is RunStatus.SUCCEEDED


async def test_a_webhook_rule_an_agent_wrote_sends_nothing_above_its_token_level(
    api: Api,
    world: World,
    receiver: Receiver,  # noqa: F811
    db: AsyncSession,
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world)
    capped = await token(api, world.admin, max_level_rank=0)
    async with connect(capped["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            name="To n8n",
            trigger={"type": "memory_item", "debounce_seconds": 0},
            conditions={"text_contains": "deploy"},
            action={"type": "webhook", "webhook_id": webhook["id"], "fields": ["title"]},
        )
    rule_id = created.data["automation"]["id"]
    public = await note(db, world.editor, world.general, "Release", "We deploy.", level_rank=0)
    # The admin reads it and the webhook may carry it: the token may not.
    internal = await note(db, world.admin, world.general, "Plan", "Deploy plan.", level_rank=10)
    await run_due()

    delivered = await deliveries_of(webhook["id"])
    assert [delivery.item_id for delivery in delivered] == [public.id]
    runs = {run.target_id: run for run in await runs_of(rule_id)}
    assert runs[public.id].written_count == 1
    assert internal.id not in runs or runs[internal.id].written_count == 0


async def deliveries_of(webhook_id: str) -> list[AutomationWebhookDelivery]:
    async with SessionLocal() as session:
        return list(
            await session.scalars(
                select(AutomationWebhookDelivery).where(
                    AutomationWebhookDelivery.webhook_id == uuid.UUID(webhook_id)
                )
            )
        )


# --- Tokens, people and the limits ------------------------------------------------------


async def test_revoking_a_token_stops_its_rules_only_when_asked(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Weekly")
    rules, tokens = [], []
    for name in ("Planner", "Leaked"):
        created_token = await token(api, world.editor, name=name)
        async with connect(created_token["token"]) as client:
            created = await ok(
                client,
                "create_automation",
                workspace_id=world.acme,
                project_id=world.general,
                **digest(page),
            )
        rules.append(created.data["automation"]["id"])
        tokens.append(created_token["id"])
    listed = {item["id"]: item for item in (await world.editor.client.get("/auth/tokens")).json()}
    assert [listed[token_id]["automations"] for token_id in tokens] == [1, 1]

    planner, leaked = rules
    for token_id, stop in zip(tokens, (False, True), strict=True):
        revoked = await world.editor.client.delete(
            f"/auth/tokens/{token_id}", params={"stop_automations": stop}
        )
        assert revoked.status_code == 204, revoked.text
    kept = await rule_out(world.editor, planner)
    assert kept["state"] == "active"
    assert kept["agent_limits"]["token_name"] == "Planner"

    paused = await rule_out(world.editor, leaked)
    assert paused["state"] == "paused"
    assert paused["pause_code"] == "agent_token_revoked"
    assert "“Leaked”" in paused["pause_reason"]
    # Whoever owns it hears that it stopped, with the way to it; nobody else does.
    heard = (
        await world.editor.client.get("/notifications", params={"workspace_id": world.acme})
    ).json()
    [notice] = [item for item in heard["items"] if item["kind"] == "automation_paused"]
    assert notice["place"] == paused["name"]
    assert notice["path"].endswith(f"/automations/{leaked}")
    others = await world.owner.client.get("/notifications", params={"workspace_id": world.acme})
    assert "automation_paused" not in others.text
    resumed = await world.editor.client.post(f"/automation-rules/{leaked}/resume")
    assert resumed.status_code == 200, resumed.text
    assert (resumed.json()["state"], resumed.json()["agent_limits"]["token_name"]) == (
        "active",
        "Leaked",
    )
    removed = await world.editor.client.post(f"/automation-rules/{leaked}/remove-agent-limits")
    assert removed.status_code == 200, removed.text
    assert (await load_rule(leaked)).envelope is None


async def test_a_rule_runs_within_its_limits_once_its_token_is_gone_or_expired(
    api: Api, world: World
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Weekly")
    rules = []
    for _ in range(2):
        created_token = await token(api, world.editor)
        async with connect(created_token["token"]) as client:
            created = await ok(
                client,
                "create_automation",
                workspace_id=world.acme,
                project_id=world.general,
                **digest(page),
            )
        rules.append((created.data["automation"]["id"], created_token["id"]))
    (gone_rule, gone_token), (expired_rule, expired_token) = rules
    await revoke(gone_token)
    async with SessionLocal() as session:
        await session.execute(
            update(PersonalAccessToken)
            .where(PersonalAccessToken.id == uuid.UUID(expired_token))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()
    for rule_id in (gone_rule, expired_rule):
        queued = await world.editor.client.post(f"/automation-rules/{rule_id}/run")
        assert queued.status_code == 202, queued.text
    await run_due()

    for rule_id in (gone_rule, expired_rule):
        stored = await load_rule(rule_id)
        assert stored.pause_code is None
        assert stored.envelope is not None
        [run] = await runs_of(rule_id)
        assert run.error is None


async def test_a_person_editing_the_rule_keeps_the_limits(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Weekly")
    other = await create(world.editor, world.general, "Other")
    limited = await token(api, world.editor, project_ids=[world.general])
    async with connect(limited["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    rule_id = created.data["automation"]["id"]
    before = (await load_rule(rule_id)).envelope
    changed = await world.editor.client.patch(
        f"/automation-rules/{rule_id}",
        json={"name": "By hand", "action": {"type": "digest", "page_id": other["id"]}},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["agent_limits"]["project_ids"] == [world.general]
    assert (await load_rule(rule_id)).envelope == before


async def test_only_the_owner_at_a_browser_removes_the_limits(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Weekly")
    created_token = await token(api, world.editor)
    async with connect(created_token["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    rule_id = created.data["automation"]["id"]
    path = f"/automation-rules/{rule_id}/remove-agent-limits"
    rest, _ = await api.token(world.editor)
    with_token = await rest.post(path)
    assert with_token.status_code == 403
    assert with_token.json()["code"] == "auth.session_required"
    not_owner = await world.admin.client.post(path)
    assert not_owner.status_code == 403
    assert not_owner.json()["code"] == "automation_rule.owner_required"
    assert (await load_rule(rule_id)).envelope is not None

    removed = await world.editor.client.post(path)
    assert removed.status_code == 200, removed.text
    assert (await load_rule(rule_id)).envelope is None
    events = await api.audit(world.owner, world.acme, action="automation_rule.remove_agent_limits")
    assert [event["target_id"] for event in events] == [rule_id]


async def test_changing_who_a_rule_runs_as_moves_its_revision_on(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Weekly")
    rule = await create_rule(world.editor, world.acme, project_id=world.general, **digest(page))
    before = (await load_rule(rule["id"])).definition_revision
    async with connect((await token(api, world.editor))["token"]) as client:
        await ok(client, "update_automation", id=rule["id"], name="Same rule")
    after = await load_rule(rule["id"])
    assert after.definition_revision == before + 1
    async with SessionLocal() as session:
        stored = await session.get(AutomationRule, uuid.UUID(rule["id"]))
        assert stored is not None
        assert stored.envelope is not None


async def test_revoking_every_credential_stops_the_rules_of_tokens_long_gone(
    api: Api, world: World
) -> None:
    page = await create(world.editor, world.general, "Weekly")
    made = await token(api, world.editor)
    async with connect(made["token"]) as client:
        created = await ok(
            client,
            "create_automation",
            workspace_id=world.acme,
            project_id=world.general,
            **digest(page),
        )
    rule_id = created.data["automation"]["id"]
    assert (await world.editor.client.delete(f"/auth/tokens/{made['id']}")).status_code == 204
    assert (await load_rule(rule_id)).paused_at is None
    async with SessionLocal() as session:
        await revoke_credentials(session, world.editor.id)
        await session.commit()
    assert (await load_rule(rule_id)).pause_code == "agent_token_revoked"
