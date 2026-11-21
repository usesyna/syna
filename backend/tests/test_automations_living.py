"""Living blocks: page regions kept up to date by a rule, in their page's scope, live."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from pycrdt import Doc, XmlElement
from sqlalchemy import select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import llm as llm_module
from syna.audiences import service as audiences
from syna.automations import actions, engine, living, schedule, service, triggers
from syna.automations.models import AutomationPageBlock, AutomationRule, AutomationRun, RunStatus
from syna.automations.schemas import RuleScheduleTrigger
from syna.db import SessionLocal
from syna.llm import middleware
from syna.llm.types import LlmCall
from syna.memory import service as memory_service
from syna.memory.models import MemoryItem
from syna.pages import document
from syna.pages.models import Page
from syna.pages.realtime import RoomManager, rooms
from syna.whiteboards import tasks as board_tasks

from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    load_rule,
    only_defaults,
    run_due,
    runs_of,
    waiting_jobs,
)
from .conftest import Actor, Api, World, wait_for_waiters
from .database_support import create_database, create_row
from .search_support import imported, note, search
from .test_database_view_block import view_block
from .test_pages import create, write
from .test_pages_realtime import Collaborator, Server, eventually, server  # noqa: F401
from .test_whiteboards import create as create_board
from .test_whiteboards import label, put_scene
from .test_whiteboards_embedding import embed, paragraph, store

INSTRUCTION = "vendor risk"


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


async def add_block(actor: Actor, page: dict, instruction: str = INSTRUCTION, **fields) -> dict:
    response = await actor.client.post(
        f"/pages/{page['id']}/living-blocks",
        json={"instruction": instruction, "trigger": {"type": "manual"}, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def content(actor: Actor, page: dict) -> dict:
    response = await actor.client.get(f"/pages/{page['id']}/content")
    assert response.status_code == 200, response.text
    return response.json()


def living_blocks(snapshot: dict) -> list[dict]:
    """The living blocks of a ProseMirror snapshot: attributes and the text of their content."""
    found = []
    pending = [snapshot]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        children = node.get("content") or []
        if (
            node.get("type") == "blockContainer"
            and children
            and children[0]["type"] == "livingBlock"
        ):
            found.append({**children[0]["attrs"], "body": json.dumps(children[1:])})
        pending.extend(children)
    return found


def citations(value: object) -> set[str]:
    found: set[str] = set()
    pending = [value]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if node.get("type") == "memoryCitation":
                found.add(node["attrs"]["itemId"])
            pending.extend(node.get("content") or [])
        elif isinstance(node, list):
            pending.extend(node)
    return found


async def test_a_living_block_cites_only_what_every_reader_of_its_page_can_read(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    ops = await api.create_project(world.owner, world.acme, "Ops")
    dm = await audiences.create_audience(db, uuid.UUID(world.acme), [world.owner.id])
    await db.commit()
    page = await create(world.owner, world.general, "Risks")  # Internal (10)
    await write(world.owner, page, "Our risk register.")
    usable = {
        await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract ends"),
        await note(
            db, world.owner, world.general, "Backups", f"{INSTRUCTION}: no backups", level_rank=0
        ),
        await note(db, world.owner, ops["id"], "Ops", f"{INSTRUCTION}: one supplier"),
    }
    # The owner of the rule can read all of these; the page's readers cannot.
    hidden = {
        await note(
            db, world.owner, world.general, "CFO", f"{INSTRUCTION}: CFO resigns", level_rank=20
        ),
        await note(db, world.owner, world.secret, "Deal", f"{INSTRUCTION}: acquisition talks"),
        await imported(
            db, world.general, "DM", f"{INSTRUCTION}: gossip", level_rank=0, audience_id=dm.id
        ),
    }

    rule = await add_block(world.owner, page)
    assert (rule["action"]["type"], rule["project_id"]) == ("living_block", world.general)
    pending = living_blocks((await content(world.owner, page))["content"])
    assert [(block["ruleId"], block["status"]) for block in pending] == [(rule["id"], "pending")]
    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = model.prompts[0]
    assert INSTRUCTION in sent
    assert {str(item.id) for item in usable} == set(FakeModel.source_ids(model.bodies[0]))
    assert all(str(item.id) not in sent and item.title not in sent for item in hidden)
    stored = await content(world.owner, page)
    [block] = living_blocks(stored["content"])
    assert block["status"] == "ready"
    assert set(json.loads(block["sources"])) == {str(item.id) for item in usable}
    assert citations(stored["content"]) == {str(item.id) for item in usable}
    assert stored["text"].startswith("Our risk register.\nEverything is on track.")

    # Readers see when and from what it was made, as far as they may.
    listed = (await world.editor.client.get(f"/pages/{page['id']}/living-blocks")).json()
    assert listed[0]["generated_at"] is not None
    assert {source["title"] for source in listed[0]["sources"]} == {"Contract", "Backups", "Ops"}
    assert (await world.viewer.client.get(f"/pages/{page['id']}/living-blocks")).status_code == 404

    # The same result is not written again.
    version = stored["version"]
    await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    runs = await runs_of(rule["id"])
    # The direct message the owner can read came back from search and was left out.
    assert runs[-1].skipped == {"unchanged": 1, "outside_page_scope": 1}
    assert (await content(world.owner, page))["version"] == version


async def test_a_living_block_says_so_when_nothing_is_found(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Zebras")
    rule = await add_block(world.editor, page, "zebra migration routes")
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    assert block["status"] == "empty"
    assert "Nothing in the sources this block may use answers this yet." in block["body"]
    assert model.bodies == []
    [run] = await runs_of(rule["id"])
    assert run.written_count == 1


async def test_model_statements_citing_unknown_sources_are_dropped(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Risks")
    known = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(
        {
            "statements": [
                {"text": "The contract ends in May.", "source_ids": [str(known.id)]},
                {"text": "Salaries leak.", "source_ids": [str(uuid.uuid4())]},
                {"text": "Uncited claim.", "source_ids": []},
            ]
        }
    )
    rule = await add_block(world.editor, page)
    await run_due()

    [block] = living_blocks((await content(world.editor, page))["content"])
    assert "The contract ends in May." in block["body"]
    assert "Salaries" not in block["body"]
    assert "Uncited" not in block["body"]
    [run] = await runs_of(rule["id"])
    assert run.skipped == {"rejected_output": 2}


async def test_living_block_uses_workspace_time_to_answer_an_upcoming_event_question(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(actions, "datetime", FixedClock)
    await only_defaults(world.acme)
    settings = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    assert settings.status_code == 200, settings.text
    page = await create(world.owner, world.general, "Events")
    await note(db, world.owner, world.general, "Claude meetup", "Claude meetup: 1 January 2026.")
    upcoming = await note(
        db, world.owner, world.general, "Claude meetup", "Claude meetup: 5 January 2026."
    )
    model.replies.append(
        {
            "statements": [
                {"text": "Il prossimo evento è il 5 gennaio.", "source_ids": [str(upcoming.id)]}
            ]
        }
    )
    rule = await add_block(world.owner, page, "Parlami del prossimo evento di Claude meetup")
    await run_due()

    [prompt] = model.prompts
    assert "2026-01-02 00:30 +0100 (Friday, Europe/Rome)" in prompt.split("<source", 1)[0]
    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    stored = await content(world.owner, page)
    assert "Il prossimo evento è il 5 gennaio." in stored["text"]
    assert citations(stored["content"]) == {str(upcoming.id)}


async def test_living_block_cites_each_source_once_per_statement(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    first = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    second = await note(db, world.owner, world.general, "Backups", f"{INSTRUCTION}: backups")
    model.replies.append(
        {
            "statements": [
                {
                    "text": "The contract ends in May.",
                    "source_ids": [str(first.id), str(first.id)],
                },
                {
                    "text": "The contract ends in May.",
                    "source_ids": [str(second.id), str(first.id)],
                },
                {"text": "It renews in July.", "source_ids": [str(first.id)]},
            ]
        }
    )
    await add_block(world.owner, page)
    await run_due()

    [block] = living_blocks((await content(world.owner, page))["content"])
    [group] = json.loads(block["body"])
    bullets = [container["content"][0]["content"] for container in group["content"]]
    assert [bullet[0]["text"] for bullet in bullets] == [
        "The contract ends in May.",
        "It renews in July.",
    ]
    assert [[node["attrs"]["itemId"] for node in bullet[1:]] for bullet in bullets] == [
        [str(first.id), str(second.id)],
        [str(first.id)],
    ]


@pytest.mark.parametrize(
    "shared_field",
    [
        "title",
        "jira_id",
        "canonical_url",
        "url_path",
        "url_space",
        "url_unreserved",
        "relative_url",
        "different_relative_url",
        "url_encoded_separator",
        "url_encoded_backslash",
        "url_query",
        "url_anchor",
    ],
)
async def test_living_block_groups_citations_by_source_identity(
    world: World, model: FakeModel, db: AsyncSession, shared_field: str
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    first_fields = {"title": "Release checklist", "url": "https://one.example/browse/REL-1"}
    second_fields = {"title": "Contract copy", "url": "https://one.example/browse/REL-2"}
    if shared_field == "title":
        second_fields["title"] = first_fields["title"]
    elif shared_field == "jira_id":
        first_fields.update(source_type="jira", external_id="10000")
        second_fields.update(
            source_type="jira", external_id="10000", url="https://two.example/browse/REL-1"
        )
    elif shared_field == "canonical_url":
        second_fields["url"] = "HTTPS://ONE.EXAMPLE:443/browse/REL-1"
    elif shared_field == "url_path":
        second_fields["url"] = "https://one.example/import/a/../%2E%2e/browse/./REL-1"
    elif shared_field == "url_space":
        first_fields["url"] = "https://one.example/browse/release notes"
        second_fields["url"] = "https://one.example/browse/release%20notes"
    elif shared_field == "url_unreserved":
        second_fields["url"] = "https://one.example/browse/%52EL%2d1"
    elif shared_field in {"relative_url", "different_relative_url"}:
        first_fields["url"] = "/docs/releases"
        second_fields["url"] = (
            "/docs/releases" if shared_field == "relative_url" else "/docs/./releases"
        )
    elif shared_field == "url_encoded_separator":
        second_fields["url"] = "https://one.example/browse%2FREL-1"
    elif shared_field == "url_encoded_backslash":
        first_fields["url"] = "https://one.example/browse\\REL-1"
        second_fields["url"] = "https://one.example/browse%5CREL-1"
    elif shared_field == "url_query":
        first_fields["url"] = "https://one.example/browse/REL-1?version=two"
        second_fields["url"] = "https://one.example/browse/REL-1?version=%74wo"
    else:
        first_fields["url"] = "https://one.example/browse/REL-1#comment-2"
        second_fields["url"] = "https://one.example/browse/REL-1#%63omment-2"
    first = await imported(db, world.general, body=f"{INSTRUCTION}: contract", **first_fields)
    second = await imported(
        db, world.general, body=f"{INSTRUCTION}: contract copy", **second_fields
    )
    other = await note(db, world.owner, world.general, "Backups", f"{INSTRUCTION}: backups")

    def answer(body: dict) -> dict:
        assert set(FakeModel.source_ids(body)) == {str(item.id) for item in (first, second, other)}
        return {
            "statements": [
                {
                    "text": "The contract needs backups.",
                    "source_ids": [str(item.id) for item in (first, second, other)],
                },
                {"text": "The contract expires in May.", "source_ids": [str(second.id)]},
            ]
        }

    model.replies.append(answer)
    await add_block(world.owner, page)
    await run_due()

    [block] = living_blocks((await content(world.owner, page))["content"])
    [group] = json.loads(block["body"])
    bullets = [container["content"][0]["content"] for container in group["content"]]
    distinct = (
        (first, other)
        if shared_field
        in {"canonical_url", "url_path", "url_space", "url_unreserved", "relative_url"}
        else (first, second, other)
    )
    assert [[node["attrs"]["itemId"] for node in bullet[1:]] for bullet in bullets] == [
        [str(item.id) for item in distinct],
        [str(second.id)],
    ]


def test_external_id_groups_citations_only_with_the_same_connector_and_connection() -> None:
    connection = uuid.uuid4()
    jira = MemoryItem(
        id=uuid.uuid4(), source_type="jira", connection_id=connection, external_id="1"
    )
    moved = MemoryItem(
        id=uuid.uuid4(), source_type="jira", connection_id=connection, external_id="1"
    )
    github = MemoryItem(
        id=uuid.uuid4(), source_type="github", connection_id=connection, external_id="1"
    )
    unscoped = [
        MemoryItem(id=uuid.uuid4(), source_type="ingest", external_id="1") for _ in range(2)
    ]
    items = {item.id: item for item in (jira, moved, github, *unscoped)}

    assert actions._distinct_statement_sources(list(items), items) == [
        item.id for item in (jira, github, *unscoped)
    ]


async def test_living_blocks_default_to_daily_refresh_at_workspace_time(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    settings = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    assert settings.status_code == 200, settings.text
    page = await create(world.owner, world.general, "Risks")
    await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    response = await world.owner.client.post(
        f"/pages/{page['id']}/living-blocks", json={"instruction": INSTRUCTION}
    )
    assert response.status_code == 201, response.text
    rule = response.json()
    assert (rule["trigger"]["type"], rule["trigger"]["every"], rule["trigger"]["time"]) == (
        "schedule",
        "daily",
        "07:00",
    )
    slot = datetime.fromisoformat(rule["next_run_at"])
    local = slot.astimezone(ZoneInfo("Europe/Rome"))
    assert (local.hour, local.minute) == (7, 0)
    await run_due()

    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, slot - timedelta(minutes=1)) == 0
        assert await triggers.enqueue_due(session, slot) == 1
        assert await triggers.enqueue_due(session, slot) == 0
        await session.commit()
    await run_due()
    next_slot = (await load_rule(rule["id"])).next_run_at
    assert next_slot is not None
    assert next_slot.astimezone(local.tzinfo) == local + timedelta(days=1)
    assert [run.trigger for run in await runs_of(rule["id"])] == ["manual", "schedule"]


async def test_living_blocks_keep_explicit_manual_and_weekly_choices(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    settings = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    assert settings.status_code == 200, settings.text
    page = await create(world.owner, world.general, "Risks")
    await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    manual = await add_block(world.owner, page, "Vendor risk this week")
    weekly = await add_block(
        world.owner,
        page,
        "Vendor risk this week",
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "09:00"},
    )
    assert manual["trigger"]["type"] == "manual"
    assert manual["next_run_at"] is None
    assert weekly["trigger"]["every"] == "weekly"
    local = datetime.fromisoformat(weekly["next_run_at"]).astimezone(ZoneInfo("Europe/Rome"))
    assert (local.weekday(), local.hour, local.minute) == (4, 9, 0)
    await run_due()

    # Simulate daily slots persisted or queued by the previous scheduler.
    monday = datetime(2026, 1, 5, 8, tzinfo=UTC)
    friday = datetime(2026, 1, 9, 8, tzinfo=UTC)
    rule_ids = [uuid.UUID(rule["id"]) for rule in (manual, weekly)]
    async with SessionLocal() as session:
        await session.execute(
            sa_update(AutomationRule)
            .where(AutomationRule.id.in_(rule_ids))
            .values(next_run_at=monday)
        )
        assert await triggers.enqueue_due(session, monday - timedelta(minutes=1)) == 0
        await triggers.enqueue_due(session, monday)
        assert await triggers.enqueue_due(session, friday - timedelta(minutes=1)) == 0
        await session.commit()
    assert await waiting_jobs() == []
    assert (await load_rule(manual["id"])).next_run_at is None
    assert (await load_rule(weekly["id"])).next_run_at == friday
    for rule_id in rule_ids:
        await engine.run_rule(rule_id=rule_id, trigger="schedule", key=monday.isoformat())
        assert [run.trigger for run in await runs_of(rule_id)] == ["manual"]

    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, friday) == 1
        assert await triggers.enqueue_due(session, friday) == 0
        await session.commit()
    await run_due()
    assert (await load_rule(weekly["id"])).next_run_at == friday + timedelta(weeks=1)
    assert [run.trigger for run in await runs_of(weekly["id"])] == ["manual", "schedule"]


async def test_initial_manual_refresh_still_runs_after_the_block_is_renamed(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    source = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    created = await add_block(world.owner, page)
    rule_id = created["id"]
    [queued] = await waiting_jobs()
    renamed = await world.owner.client.patch(
        f"/automation-rules/{rule_id}", json={"name": "Vendor review"}
    )
    assert renamed.status_code == 200, renamed.text
    assert await waiting_jobs() == [queued]
    await run_due()

    [run] = await runs_of(rule_id)
    assert (run.trigger, run.status) == ("manual", RunStatus.SUCCEEDED)
    stored = await content(world.owner, page)
    [block] = living_blocks(stored["content"])
    assert block["state"] == "ready"
    assert citations(stored["content"]) == {str(source.id)}


@pytest.mark.parametrize("every", ["weekly", "daily"])
async def test_a_schedule_change_invalidates_queued_and_persisted_slots_on_the_same_day(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, every: str
) -> None:
    morning = datetime(2026, 1, 9, 8, tzinfo=UTC)
    evening = morning + timedelta(hours=8)

    class Friday(datetime):
        @classmethod
        def now(cls, tz=None):
            return (morning - timedelta(hours=1)).astimezone(tz)

    monkeypatch.setattr(service, "datetime", Friday)
    await only_defaults(world.acme)
    settings = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "Europe/Rome"}
    )
    assert settings.status_code == 200, settings.text
    page = await create(world.owner, world.general, "Risks")
    await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    trigger = {"type": "schedule", "every": "weekly", "weekday": "friday", "time": "09:00"}
    weekly = await add_block(world.owner, page, trigger=trigger)
    rule_id = uuid.UUID(weekly["id"])
    assert datetime.fromisoformat(weekly["next_run_at"]) == morning
    await run_due()

    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, morning) == 1
        await session.commit()
    [queued] = await waiting_jobs()
    assert datetime.fromisoformat(queued["args"]["key"]) == morning

    new_trigger = (
        {**trigger, "time": "17:00"}
        if every == "weekly"
        else {
            "type": "schedule",
            "every": "daily",
            "time": "17:00",
        }
    )
    changed = await world.owner.client.patch(
        f"/automation-rules/{rule_id}", json={"trigger": new_trigger}
    )
    assert changed.status_code == 200, changed.text
    assert datetime.fromisoformat(changed.json()["next_run_at"]) == evening
    await run_due()
    assert [run.trigger for run in await runs_of(rule_id)] == ["manual"]
    rule = await load_rule(rule_id)
    assert rule.next_run_at == evening

    async with SessionLocal() as session:
        rule = await session.get(AutomationRule, rule_id)
        assert rule is not None
        rule.next_run_at = morning
        await session.flush()
        assert await triggers.enqueue_due(session, morning) == 1
        await session.commit()
    assert await waiting_jobs() == []
    assert (await load_rule(rule_id)).next_run_at == evening

    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, evening) == 1
        await session.commit()
    await run_due()
    assert [run.trigger for run in await runs_of(rule_id)] == ["manual", "schedule"]
    assert (await load_rule(rule_id)).next_run_at == evening + timedelta(
        days=7 if every == "weekly" else 1
    )


async def test_queued_refresh_uses_the_current_instruction_at_the_same_slot(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    await note(db, world.owner, world.general, "Contract", "Renewal dates and vendor risk")
    refresh = await add_block(
        world.owner, page, trigger={"type": "schedule", "every": "daily", "time": "09:00"}
    )
    slot = datetime.fromisoformat(refresh["next_run_at"])
    await run_due()
    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, slot) == 1
        await session.commit()
    response = await world.owner.client.patch(
        f"/automation-rules/{refresh['id']}",
        json={"action": {**refresh["action"], "instruction": "Renewal dates"}},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["next_run_at"]) == slot + timedelta(days=1)
    await run_due()

    assert [run.trigger for run in await runs_of(refresh["id"])] == ["manual", "schedule"]
    assert "Instruction: Renewal dates" in model.prompts[-1]


async def test_an_in_flight_answer_is_discarded_after_the_rule_is_edited(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    source = await note(db, world.owner, world.general, "Contract", "Renewal dates and vendor risk")
    rule = await add_block(world.owner, page)
    await run_due()

    ask = actions.ask
    old_response = asyncio.Event()
    release_old_response = asyncio.Event()

    async def hold_old_answer(ctx, **kwargs):
        if ctx.action.instruction == INSTRUCTION:
            old_response.set()
            await release_old_response.wait()
            return {"statements": [{"text": "Old answer.", "source_ids": [str(source.id)]}]}
        return await ask(ctx, **kwargs)

    monkeypatch.setattr(actions, "ask", hold_old_answer)
    rule_id = uuid.UUID(rule["id"])
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(engine.run_rule(rule_id=rule_id, trigger="manual", key="before-edit"))
        try:
            await asyncio.wait_for(old_response.wait(), timeout=5)
            edited = await world.owner.client.patch(
                f"/automation-rules/{rule_id}",
                json={"action": {**rule["action"], "instruction": "Renewal dates"}},
            )
            assert edited.status_code == 200, edited.text
            model.replies.append(
                {"statements": [{"text": "New answer.", "source_ids": [str(source.id)]}]}
            )
            requested = await world.owner.client.post(f"/automation-rules/{rule_id}/run")
            assert requested.status_code == 202, requested.text
            await run_due()
        finally:
            release_old_response.set()

    [block] = living_blocks((await content(world.owner, page))["content"])
    assert "New answer." in block["body"]
    assert "Old answer." not in block["body"]
    _, stale_run, new_run = await runs_of(rule_id)
    assert (stale_run.written_count, stale_run.skipped) == (0, {"rule_changed": 1})
    assert new_run.written_count == 1


async def test_interval_refresh_keeps_its_phase_when_late_and_uses_the_new_interval_after_edits(
    world: World, model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 3, 2, 8, tzinfo=UTC)

    class Monday(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(service, "datetime", Monday)
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    trigger = {"type": "schedule", "every": "interval", "interval_minutes": 30}
    refresh = await add_block(world.owner, page, trigger=trigger)
    rule_id = refresh["id"]
    slot = datetime.fromisoformat(refresh["next_run_at"])
    await run_due()

    now = slot + timedelta(minutes=2)
    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, now) == 1
        await session.commit()
    await run_due()
    assert [run.trigger for run in await runs_of(rule_id)] == ["manual", "schedule"]

    now = slot + timedelta(minutes=30)
    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, now) == 1
        await session.commit()
    now += timedelta(minutes=1)
    edited = await world.owner.client.patch(
        f"/automation-rules/{rule_id}",
        json={"trigger": {**trigger, "interval_minutes": 60}},
    )
    assert edited.status_code == 200, edited.text
    await run_due()
    assert [run.trigger for run in await runs_of(rule_id)] == ["manual", "schedule"]

    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, now + timedelta(hours=1)) == 1
        await session.commit()
    await run_due()
    assert [run.trigger for run in await runs_of(rule_id)] == ["manual", "schedule", "schedule"]


async def test_time_zone_change_reschedules_the_same_week_and_invalidates_the_old_job(
    world: World, model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_slot = datetime(2026, 3, 2, 9, tzinfo=UTC)
    new_slot = old_slot + timedelta(hours=5)
    now = old_slot - timedelta(minutes=1)

    class Monday(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(service, "datetime", Monday)
    monkeypatch.setattr(triggers, "datetime", Monday)
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    refresh = await add_block(
        world.owner,
        page,
        trigger={"type": "schedule", "every": "weekly", "weekday": "monday", "time": "09:00"},
    )
    rule_id = refresh["id"]
    assert datetime.fromisoformat(refresh["next_run_at"]) == old_slot
    await run_due()
    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, old_slot) == 1
        await session.commit()
    before = await load_rule(rule_id)
    assert before.next_run_at == old_slot + timedelta(weeks=1)

    now = old_slot + timedelta(minutes=1)
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"time_zone": "America/New_York"}
    )
    assert response.status_code == 200, response.text
    assert (await load_rule(rule_id)).next_run_at == new_slot
    await run_due()
    assert [run.trigger for run in await runs_of(rule_id)] == ["manual"]

    async with SessionLocal() as session:
        assert await triggers.enqueue_due(session, new_slot - timedelta(minutes=1)) == 0
        assert await triggers.enqueue_due(session, new_slot) == 1
        await session.commit()
    await run_due()
    _, scheduled = await runs_of(rule_id)
    assert scheduled.dedupe_key == f"schedule:{new_slot.isoformat()}"


async def test_recovery_reuses_an_abandoned_scheduled_refresh_occurrence(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    refresh = await add_block(
        world.owner, page, trigger={"type": "schedule", "every": "daily", "time": "09:00"}
    )
    await run_due()
    rule_id = uuid.UUID(refresh["id"])
    slot = datetime.fromisoformat(refresh["next_run_at"])
    await db.execute(
        sa_update(AutomationRule)
        .where(AutomationRule.id == rule_id)
        .values(next_run_at=slot + timedelta(days=1))
    )
    abandoned = AutomationRun(
        rule_id=rule_id,
        workspace_id=uuid.UUID(world.acme),
        trigger="schedule",
        dedupe_key=f"schedule:{slot.isoformat()}",
        status=RunStatus.RUNNING,
        lease_until=datetime.now(UTC) - timedelta(seconds=1),
    )
    db.add(abandoned)
    await db.commit()
    assert await waiting_jobs() == []
    assert await engine.recover_abandoned(db) == 1
    await db.commit()
    await run_due()

    _, recovered = await runs_of(rule_id)
    assert (recovered.id, recovered.status, recovered.attempts) == (
        abandoned.id,
        RunStatus.SUCCEEDED,
        2,
    )


@pytest.mark.parametrize(
    ("slot", "zone", "weekday", "wall_time"),
    [
        (datetime(2026, 3, 29, 1, 30, tzinfo=UTC), "Europe/Rome", "sunday", "02:30"),
        (datetime(2026, 10, 25, 0, 30, tzinfo=UTC), "Europe/Rome", "sunday", "02:30"),
        (datetime(2026, 3, 29, 1, 30, tzinfo=UTC), "America/Nuuk", "saturday", "23:30"),
    ],
)
def test_weekly_slot_matches_the_scheduled_instant_across_clock_changes(
    slot: datetime, zone: str, weekday: str, wall_time: str
) -> None:
    rule = RuleScheduleTrigger(every="weekly", weekday=weekday, time=wall_time)
    assert schedule.next_run_at(rule, zone, slot - timedelta(minutes=1)) == slot
    assert schedule.matches_slot(rule, zone, slot)
    assert not schedule.matches_slot(rule, zone, slot + timedelta(hours=1))


async def test_a_living_block_is_written_live_without_touching_the_rest_of_the_page(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await write(world.editor, page, "Intro")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)
    await eventually(lambda: "This block is being prepared." in bob.text)
    await alice.type("Typed live")
    await eventually(lambda: "Typed live" in bob.text)
    before = living.strip_living(document.to_json(bob.doc))

    await run_due()  # the rule runs in this process, where the page is open

    await eventually(lambda: "Everything is on track." in alice.text)
    await eventually(lambda: "Everything is on track." in bob.text)
    assert living.strip_living(document.to_json(bob.doc)) == before
    assert alice.text == bob.text
    assert alice.text.split("\n") == ["Intro", "Everything is on track.", "Typed live"]

    # Another process (the worker) writes the stored document while the page is open here:
    # the room merges it and its clients receive it; nobody's edit is lost.
    model.replies.append(
        lambda body: {
            "statements": [{"text": "Now at risk.", "source_ids": FakeModel.source_ids(body)}]
        }
    )
    original = living.rooms
    living.rooms = RoomManager()
    try:
        await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
        await run_due()
    finally:
        living.rooms = original
    await eventually(lambda: "Now at risk." in alice.text)
    await alice.type("After the merge")
    await eventually(lambda: "After the merge" in bob.text)
    await rooms.flush(uuid.UUID(page["id"]))
    await alice.leave()
    await bob.leave()
    stored = (await content(world.editor, page))["text"].split("\n")
    assert stored == ["Intro", "Now at risk.", "Typed live", "After the merge"]


async def test_the_state_of_a_living_block_is_the_servers(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    # The next refresh fails for good: the block keeps its text and says so.
    model.status = 400
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)

    def states(doc: Doc) -> list[str]:
        return [block.attributes["state"] for block in document.living_block_elements(doc)]

    await eventually(lambda: states(bob.doc) == ["failed"])

    def forge(doc: Doc) -> None:
        with doc.transaction():
            document.living_block_elements(doc)[0].attributes["state"] = "ready"

    await alice.edit(forge)
    await rooms.flush(uuid.UUID(page["id"]))

    # Put back for everyone, and never believed.
    await eventually(lambda: states(alice.doc) == states(bob.doc) == ["failed"])
    listed = await world.admin.client.get(f"/pages/{page['id']}/living-blocks")
    assert [block["content_state"] for block in listed.json()] == ["failed"]
    [block] = living_blocks((await content(world.admin, page))["content"])
    assert block["state"] == "failed"
    await alice.leave()
    await bob.leave()


async def test_detaching_turns_the_block_into_ordinary_content(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    source = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    alice = await Collaborator.join(server, world.editor, page)
    await eventually(lambda: "Everything is on track." in alice.text)

    viewer = await world.viewer.client.post(
        f"/pages/{page['id']}/living-blocks/{rule['id']}/detach"
    )
    assert viewer.status_code == 404
    detached = await world.editor.client.post(
        f"/pages/{page['id']}/living-blocks/{rule['id']}/detach"
    )
    assert detached.status_code == 204

    await eventually(lambda: living_blocks(document.to_json(alice.doc)) == [])
    assert alice.text == "Everything is on track."
    await alice.leave()
    stored = await content(world.editor, page)
    assert living_blocks(stored["content"]) == []
    assert citations(stored["content"]) == {str(source.id)}
    assert (await world.editor.client.get(f"/automation-rules/{rule['id']}")).status_code == 404
    assert (await world.editor.client.get(f"/pages/{page['id']}/living-blocks")).json() == []


async def test_a_rule_whose_block_was_removed_pauses(
    world: World,
    model: FakeModel,
    db: AsyncSession,
    server: Server,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    alice = await Collaborator.join(server, world.editor, page)
    await eventually(lambda: "Everything is on track." in alice.text)

    def remove(doc: Doc) -> None:
        group = alice.fragment.children[0]
        with doc.transaction():
            for index, child in enumerate(group.children):
                if isinstance(child, XmlElement) and child.children[0].tag == "livingBlock":
                    del group.children[index]
                    return

    await alice.edit(remove)
    await alice.leave()
    await world.editor.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()

    paused = await load_rule(rule["id"])
    assert paused.pause_code == "block_removed"
    assert (await runs_of(rule["id"]))[-1].status is RunStatus.FAILED


async def test_changes_written_by_rules_do_not_trigger_page_rules(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    await write(world.editor, page, "Intro")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    watcher = await create_rule(
        world.editor,
        world.acme,
        name="Summarise edited pages",
        project_id=world.general,
        trigger={"type": "page", "page_id": page["id"]},
        action={"type": "summarise", "min_chars": 1},
    )
    await add_block(world.editor, page)
    await run_due()

    # The block was written, and nothing waits for the page rule.
    assert "Everything is on track." in (await content(world.editor, page))["text"]
    assert [job for job in await waiting_jobs() if watcher["id"] in job["queueing_lock"]] == []
    first_runs = await runs_of(watcher["id"])

    await write(world.editor, page, "Intro, edited by a person")
    [job] = await waiting_jobs()
    assert job["queueing_lock"] == f"automation:{watcher['id']}:page:{page['id']}"
    await run_due()
    runs = await runs_of(watcher["id"])
    assert len(runs) == len(first_runs) + 1
    assert (runs[-1].trigger, runs[-1].target_id) == ("page", uuid.UUID(page["id"]))


async def test_a_digest_page_never_cites_what_its_readers_cannot_read(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Weekly")
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "17:00"},
        action={"type": "digest", "page_id": page["id"]},
    )
    visible = await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    above = await note(db, world.admin, world.general, "Salaries", "Raises.", level_rank=20)
    await world.admin.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = " ".join(model.prompts)
    assert str(visible.id) in sent
    assert str(above.id) not in sent
    assert "Raises" not in sent
    stored = await content(world.admin, page)
    assert citations(stored["content"]) == {str(visible.id)}
    async with SessionLocal() as session:
        binding = await session.scalar(
            select(AutomationPageBlock).where(AutomationPageBlock.rule_id == uuid.UUID(rule["id"]))
        )
        assert binding is not None
        assert binding.source_ids == [visible.id]
        assert await session.get(AutomationRule, uuid.UUID(rule["id"])) is not None
        assert (await session.get(Page, uuid.UUID(page["id"]))).title == "Weekly"


async def test_a_living_block_sends_only_passages_within_the_ceiling(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[LlmCall] = []

    class Recorder:
        async def before(self, call: LlmCall) -> None:
            calls.append(call)

        async def after(self, call: LlmCall, usage) -> None:
            return None

    chain = middleware.chain
    monkeypatch.setattr(middleware, "chain", lambda: [*chain(), Recorder()])
    await only_defaults(world.acme)
    ceiling = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert ceiling.status_code == 200, ceiling.text
    page = await create(world.owner, world.general, "Board risks", level_rank=20)
    sendable = {
        await note(db, world.owner, world.general, "Lease", f"{INSTRUCTION}: lease", level_rank=0),
        await note(db, world.owner, world.general, "Audit", f"{INSTRUCTION}: audit", level_rank=10),
    }
    held = await note(
        db, world.owner, world.general, "Merger", f"{INSTRUCTION}: merger talks", level_rank=20
    )
    rule = await add_block(world.owner, page)

    await run_due()

    [run] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    [body] = model.bodies
    assert set(FakeModel.source_ids(body)) == {str(item.id) for item in sendable}
    assert "merger talks" not in json.dumps(body)
    assert str(held.id) not in json.dumps(body)
    [call] = [call for call in calls if call.feature == "automation.living_block"]
    assert call.max_level_rank == max(item.level_rank for item in sendable) == 10
    assert call.ceiling_rank == 10


def now_at_risk(body: dict) -> dict:
    return {"statements": [{"text": "Now at risk.", "source_ids": FakeModel.source_ids(body)}]}


async def test_a_rule_writes_only_pages_its_owner_can_still_edit(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    raised = await create(world.editor, world.general, "Raised")
    moved = await create(world.editor, world.general, "Moved")
    await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    blocks = [await add_block(world.editor, raised), await add_block(world.editor, moved)]
    await run_due()
    for page in (raised, moved):
        assert "Everything is on track." in (await content(world.owner, page))["text"]

    # Above the owner's clearance, and into a private project they are not a member of.
    level = await world.owner.client.put(f"/pages/{raised['id']}/level", json={"level_rank": 20})
    assert level.status_code == 200, level.text
    move = await world.owner.client.post(
        f"/pages/{moved['id']}/move", json={"project_id": world.secret, "parent_id": None}
    )
    assert move.status_code == 200, move.text
    model.replies += [now_at_risk] * 2
    for rule in blocks:
        assert (await world.owner.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()

    for page, rule in zip((raised, moved), blocks, strict=True):
        assert "Now at risk." not in (await content(world.owner, page))["text"]
        last = (await runs_of(rule["id"]))[-1]
        assert (last.written_count, last.skipped) == (0, {"page_unavailable": 1})


async def test_a_digest_keeps_no_page_its_owner_can_no_longer_edit(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.admin, world.general, "Weekly")
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "manual"},
        action={"type": "digest", "page_id": page["id"]},
    )
    await note(db, world.admin, world.general, "Roadmap", "Q3 roadmap.")
    await world.admin.client.post(f"/automation-rules/{rule['id']}/run")
    await run_due()
    first = await content(world.owner, page)
    assert living_blocks(first["content"])[0]["status"] == "ready"

    level = await world.owner.client.put(f"/pages/{page['id']}/level", json={"level_rank": 30})
    assert level.status_code == 200, level.text
    await note(db, world.owner, world.general, "Hiring", "Two new hires.")
    model.replies.append(now_at_risk)
    again = await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    assert again.is_success, again.text
    await run_due()

    assert "Now at risk." not in (await content(world.owner, page))["text"]
    last = (await runs_of(rule["id"]))[-1]
    assert (last.written_count, last.skipped) == (0, {"page_unavailable": 1})


async def test_generated_text_does_not_outlive_the_access_of_its_sources(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    kept = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    raised = await note(db, world.owner, world.general, "Supplier", f"{INSTRUCTION}: supplier")
    await add_block(world.owner, page)
    await run_due()
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    kept_version = await world.owner.client.post(
        f"/pages/{page['id']}/revisions", json={"label": "v1"}
    )
    assert kept_version.status_code == 201, kept_version.text

    change = await world.owner.client.put(
        f"/memory/items/{raised.id}/level", json={"level_rank": 20}
    )
    assert change.status_code == 200, change.text

    # At once, before any job runs: the block holds nothing generated and waits for a refresh.
    stored = await content(world.editor, page)
    [block] = living_blocks(stored["content"])
    assert (block["status"], json.loads(block["sources"])) == ("pending", [])
    assert "on track" not in json.dumps(stored)
    # A revision never serves a block's generated content, nor brings it back.
    url = f"/pages/{page['id']}/revisions/{kept_version.json()['id']}"
    assert "on track" not in json.dumps((await world.owner.client.get(url)).json())
    restored = await world.owner.client.post(f"{url}/restore")
    assert restored.status_code == 201, restored.text
    assert "on track" not in json.dumps(await content(world.owner, page))

    # The refresh writes it again from what the page's readers can still read.
    await run_due()
    stored = await content(world.editor, page)
    assert "Everything is on track." in stored["text"]
    assert citations(stored["content"]) == {str(kept.id)}


async def test_blanked_text_leaves_the_memory_of_its_page_at_once(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    raised = await note(db, world.owner, world.general, "Supplier", f"{INSTRUCTION}: supplier")
    await add_block(world.owner, page)
    await run_due()
    mirror = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == page["id"]))
    assert mirror is not None
    assert "on track" in mirror.body
    # A summary written from the mirror, then indexed with it.
    await memory_service.set_summary(db, mirror.id, "The supplier is on track.")
    await db.commit()
    await run_due()
    assert (await search(world.editor.client, "track"))["hits"]

    change = await world.owner.client.put(
        f"/memory/items/{raised.id}/level", json={"level_rank": 20}
    )
    assert change.status_code == 200, change.text

    # At once, before any job runs: neither the mirror, its summary nor its index serve it.
    assert (await search(world.editor.client, "track"))["hits"] == []
    item = await world.editor.client.get(f"/memory/items/{mirror.id}")
    assert "on track" not in item.text
    db.expire_all()
    left = await db.scalars(select(MemoryItem).where(MemoryItem.external_id == page["id"]))
    assert all("on track" not in f"{row.body} {row.summary}" for row in left), (
        "the mirror keeps the blanked text"
    )

    # The mirror comes back with what the page holds now, without the old summary.
    await run_due()
    db.expire_all()
    mirror = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == page["id"]))
    assert mirror is not None
    assert mirror.summary is None


async def test_a_source_raised_after_retrieval_is_not_sent_at_its_old_level(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await only_defaults(world.acme)
    ceiling = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert ceiling.status_code == 200, ceiling.text
    page = await create(world.owner, world.general, "Board risks", level_rank=20)
    raised = await note(
        db, world.owner, world.general, "Merger", f"{INSTRUCTION}: merger talks", level_rank=10
    )
    rule = await add_block(world.owner, page)
    await run_due()
    model.bodies.clear()
    original, done = actions.reserve_model_call, []

    # Right before the provider call: what was retrieved and loaded is about to be sent.
    async def reserve_model_call(*args, **kwargs):
        if not done:
            done.append(True)
            async with SessionLocal() as session:
                await memory_service.raise_level(session, world.owner.principal, raised.id, 20)
                await session.commit()
        return await original(*args, **kwargs)

    monkeypatch.setattr(actions, "reserve_model_call", reserve_model_call)
    refresh = await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    assert refresh.status_code in (200, 202), refresh.text
    await run_due()

    assert done
    assert "merger talks" not in json.dumps(model.bodies)


@pytest.mark.parametrize("change", ["raise", "private"])
async def test_a_source_withdrawn_during_the_first_generation_is_not_written(
    world: World, model: FakeModel, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Risks")
    source = await imported(
        db, world.general, "Supplier", f"{INSTRUCTION}: supplier", level_rank=10
    )
    original, done = llm_module.complete, []

    async def complete(*args, **kwargs):
        if kwargs.get("feature") == "automation.living_block" and not done:
            done.append(True)
            async with SessionLocal() as session:
                if change == "raise":
                    await memory_service.raise_level(session, world.owner.principal, source.id, 20)
                else:
                    dm = await audiences.create_audience(
                        session, uuid.UUID(world.acme), [world.owner.id]
                    )
                    await memory_service.set_audience(session, [source.id], dm.id)
                await session.commit()
        return await original(*args, **kwargs)

    monkeypatch.setattr(llm_module, "complete", complete)
    await add_block(world.owner, page)
    await run_due()

    assert done
    stored = await content(world.owner, page)
    assert "on track" not in json.dumps(stored)
    [block] = living_blocks(stored["content"])
    assert json.loads(block["sources"]) == []


@pytest.mark.parametrize("change", ["raise", "trash", "move"])
async def test_generated_text_does_not_outlive_a_whiteboard_that_followed_its_page(
    world: World, model: FakeModel, db: AsyncSession, change: str
) -> None:
    """A whiteboard kept under a page is raised, trashed and moved with it: a block made
    from the whiteboard is emptied in the transaction of the change of the page."""
    await only_defaults(world.acme)
    owner = world.owner
    plans = await create(owner, world.general, "Plans")
    board = await create_board(owner, world.general, "Sketch", parent_page_id=plans["id"])
    scene = [label("t1", f"{INSTRUCTION}: the supplier leaves")]
    assert (await put_scene(owner, board, scene)).status_code == 200
    await board_tasks.mirror.func(whiteboard_id=board["id"])
    mirror = await db.scalar(select(MemoryItem.id).where(MemoryItem.external_id == board["id"]))
    page = await create(owner, world.general, "Risks")
    await add_block(owner, page)
    await run_due()
    stored = await content(world.editor, page)
    assert "Everything is on track." in stored["text"]
    assert citations(stored["content"]) == {str(mirror)}

    if change == "raise":
        done = await owner.client.put(f"/pages/{plans['id']}/level", json={"level_rank": 20})
    elif change == "trash":
        done = await owner.client.delete(f"/pages/{plans['id']}")
    else:
        done = await owner.client.post(
            f"/pages/{plans['id']}/move", json={"project_id": world.secret, "parent_id": None}
        )
    assert done.status_code < 300, done.text

    # At once, before any job runs.
    stored = await content(world.editor, page)
    [block] = living_blocks(stored["content"])
    assert (block["status"], json.loads(block["sources"])) == ("pending", [])
    assert "on track" not in json.dumps(stored)


async def test_widening_a_page_blanks_what_its_new_readers_may_not_read(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    board = await create(world.owner, world.general, "Board", level_rank=20)
    await note(db, world.owner, world.general, "Merger", f"{INSTRUCTION}: merger", level_rank=20)
    hidden = await create(world.owner, world.secret, "Deals")
    await note(db, world.owner, world.secret, "Deal", f"{INSTRUCTION}: acquisition")
    await add_block(world.owner, board)
    await add_block(world.owner, hidden)
    await run_due()
    for page in (board, hidden):
        assert "Everything is on track." in (await content(world.owner, page))["text"]

    lowered = await world.owner.client.put(
        f"/pages/{board['id']}/level", json={"level_rank": 10, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    moved = await world.owner.client.post(
        f"/pages/{hidden['id']}/move",
        json={"project_id": world.general, "parent_id": None, "confirm_widening": True},
    )
    assert moved.status_code == 200, moved.text

    for page in (board, hidden):
        stored = await content(world.editor, page)
        assert "on track" not in json.dumps(stored)
        assert [block["status"] for block in living_blocks(stored["content"])] == ["pending"]


@pytest.mark.parametrize("first", ["blanking", "write"])
async def test_a_blanking_and_a_server_write_of_the_same_page_never_cross(
    world: World, model: FakeModel, db: AsyncSession, first: str
) -> None:
    """Two real sessions wait for the row of the page, in either order: both end, the
    block is blank and the written text is there."""
    await only_defaults(world.acme)
    page = await create(world.owner, world.general, "Status")
    source = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    await add_block(world.owner, page)
    await run_due()
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    page_id = uuid.UUID(page["id"])
    added = {"type": "paragraph", "content": [{"type": "text", "text": "Added by the server."}]}

    def append(doc: Doc) -> bool:
        document.append_content(doc, {"type": "doc", "content": [added]})
        return True

    async def blank():
        # Raising the source above the page takes its text out of the block.
        return await world.owner.client.put(
            f"/memory/items/{source.id}/level", json={"level_rank": 30}
        )

    async def write_page():
        return await rooms.write(page_id, append)

    await db.execute(select(Page.id).where(Page.id == page_id).with_for_update())
    started = []
    for number, start in enumerate(
        (blank, write_page) if first == "blanking" else (write_page, blank)
    ):
        started.append(asyncio.create_task(start()))
        await wait_for_waiters(number + 1)
    await db.commit()
    results = await asyncio.wait_for(asyncio.gather(*started), timeout=20)

    raised = results[0 if first == "blanking" else 1]
    assert raised.status_code == 200, raised.text
    stored = await content(world.editor, page)
    assert "on track" not in json.dumps(stored)
    assert [block["status"] for block in living_blocks(stored["content"])] == ["pending"]
    assert "Added by the server." in stored["text"]
    # The open room agrees with what is stored.
    async with rooms.open(page_id) as room:
        await eventually(lambda: "on track" not in document.derive(room.doc)[0])
        assert "Added by the server." in document.derive(room.doc)[0]


@pytest.mark.parametrize("first", ["move", "write"])
async def test_a_rule_write_and_a_move_of_a_page_with_whiteboards_never_cross(
    world: World, model: FakeModel, db: AsyncSession, first: str
) -> None:
    """A move locks the whiteboards under the page besides the page; a rule locks the page
    alone. Both wait for the row of the page, in either order, and both end."""
    await only_defaults(world.acme)
    folder = await create(world.owner, world.general, "Folder")
    page = await create(world.owner, world.general, "Status")
    board = await create_board(world.owner, world.general, "Sketch", parent_page_id=page["id"])
    await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.owner, page)
    await run_due()
    assert "Everything is on track." in (await content(world.owner, page))["text"]
    model.replies.append(
        lambda body: {
            "statements": [{"text": "Now at risk.", "source_ids": FakeModel.source_ids(body)}]
        }
    )
    response = await world.owner.client.post(f"/automation-rules/{rule['id']}/run")
    assert response.status_code < 300, response.text

    async def move():
        return await world.owner.client.post(
            f"/pages/{page['id']}/move", json={"parent_id": folder["id"]}
        )

    await db.execute(select(Page.id).where(Page.id == uuid.UUID(page["id"])).with_for_update())
    started = []
    for number, start in enumerate((move, run_due) if first == "move" else (run_due, move)):
        started.append(asyncio.create_task(start()))
        await wait_for_waiters(number + 1)
    await db.commit()
    results = await asyncio.wait_for(asyncio.gather(*started), timeout=30)

    moved = results[0 if first == "move" else 1]
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_id"] == folder["id"]
    [run, _] = await runs_of(rule["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert "Now at risk." in (await content(world.owner, page))["text"]
    children = await world.owner.client.get(f"/pages/{page['id']}/children")
    assert [node["id"] for node in children.json()] == [board["id"]]


async def test_a_model_never_receives_what_a_page_embeds(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    """A whiteboard or a database shown in a page is a reference: the text of the page
    that rules send to a model holds nothing of them, not even a title."""
    await only_defaults(world.acme)
    owner = world.owner
    board = await create_board(owner, world.general, "Reorg-board", level_rank=20)
    scene = [label("t1", f"{INSTRUCTION}: who leaves")]
    assert (await put_scene(owner, board, scene)).status_code == 200
    payroll = await create_database(owner, world.general, "Payroll-db", level_rank=20)
    await create_row(owner, payroll, f"{INSTRUCTION}: salary of Ada")
    suppliers = await create(owner, world.general, "Suppliers")
    await store(
        suppliers["id"],
        paragraph(f"{INSTRUCTION}: contract renewal due"),
        embed(board["id"]),
        view_block(payroll["id"]),
    )
    risks = await create(owner, world.general, "Risks")
    await add_block(owner, risks)
    weekly = await create(owner, world.general, "Weekly")
    digest = await create_rule(
        owner,
        world.acme,
        name="Weekly",
        project_id=world.general,
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "17:00"},
        action={"type": "digest", "page_id": weekly["id"]},
    )
    await owner.client.post(f"/automation-rules/{digest['id']}/run")
    await run_due()

    [run] = await runs_of(digest["id"])
    assert run.status is RunStatus.SUCCEEDED, run.error
    sent = " ".join(model.prompts)
    assert sent.count("contract renewal due") >= 2  # the living block and the digest
    for hidden in ("who leaves", "salary of Ada", "Reorg-board", "Payroll-db"):
        assert hidden not in sent
    assert board["id"] not in sent
    assert payroll["id"] not in sent


async def test_only_who_reads_every_source_detaches_a_block(
    world: World, model: FakeModel, db: AsyncSession
) -> None:
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Status")
    source = await note(db, world.editor, world.general, "Contract", f"{INSTRUCTION}: contract")
    rule = await add_block(world.editor, page)
    await run_due()
    # The source became unreadable to the editor in a way that told nobody.
    await db.execute(sa_update(MemoryItem).where(MemoryItem.id == source.id).values(level_rank=20))
    await db.commit()

    url = f"/pages/{page['id']}/living-blocks/{rule['id']}/detach"
    refused = await world.editor.client.post(url)
    assert refused.status_code == 403
    assert refused.json()["code"] == "living_block.sources_unreadable"
    assert (await world.admin.client.post(url)).status_code == 204


async def test_a_public_link_serves_nothing_a_rule_generated(
    world: World, model: FakeModel, db: AsyncSession, anonymous: AsyncClient
) -> None:
    from .test_sharing import allow, paragraph, person, placeholders, publish, read, store, t

    await only_defaults(world.acme)
    await allow(world)
    page = await create(world.owner, world.general, "Status")
    await store(page["id"], paragraph(t("Written by hand, ask "), person(world.editor)))
    source = await note(db, world.owner, world.general, "Contract", f"{INSTRUCTION}: contract")
    model.replies.append(
        lambda body: {
            "statements": [
                {"text": "Editor owns the vendor risk.", "source_ids": FakeModel.source_ids(body)}
            ]
        }
    )
    rule = await add_block(world.owner, page)
    await run_due()
    assert "Editor owns the vendor risk." in (await content(world.owner, page))["text"]

    token = (await publish(world.owner, page["id"]))["link"]["token"]
    served = await read(anonymous, token)
    assert served.status_code == 200, served.text
    body = json.dumps(served.json())
    assert "Written by hand" in body
    for hidden in ("livingBlock", "vendor risk", str(source.id), rule["id"], "sources"):
        assert hidden not in body
    # The name written only by the rule does not make a mention readable either.
    assert "Editor" not in body
    assert placeholders(served.json()["content"])["personPlaceholder"] == 1
