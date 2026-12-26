"""First imports of many files: their text is read, and no rule spends on them unasked."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_google_common.testing import add_token, service_account_key
from syna_connector_sdk.testing import MockSource

from syna.automations import actions, engine, gradual, triggers
from syna.automations.models import AutomationRule, AutomationRun, RunStatus
from syna.memory.models import MemoryItem

from .automation_support import (
    default_rule,
    due_now,
    install_model,
    only_defaults,
    runs_of,
    waiting_jobs,
)
from .conftest import World
from .connection_fakes import install, item, items_of
from .documents import encrypt_pdf, make_docx, make_pdf
from .search_support import imported, run_jobs
from .test_connections_engine import connect, sync

LONG = "The office moves to Lyon in May, as the board decided. " * 40


def files(first: int, last: int, body: str = LONG) -> list:
    return [item(n, type="document", body=f"{n}. {body}") for n in range(first, last)]


@pytest.fixture
async def summaries(world: World, monkeypatch):
    """A workspace where only long items are summarised, with a model to do it."""
    model = install_model(monkeypatch)
    rule = await default_rule(world.admin, world.acme, "summarise_long_items")
    await only_defaults(world.acme, "summarise_long_items")
    return model, rule


async def rule_now(world: World, rule: dict) -> dict:
    return (await world.admin.client.get(f"/automation-rules/{rule['id']}")).json()


async def waiting_of(world: World, rule: dict) -> tuple[int, int] | None:
    found = (await rule_now(world, rule))["waiting"]
    return (found["held"], found["asked"]) if found else None


async def ask(world: World, rule: dict, latest: int):
    return await world.admin.client.put(
        f"/automation-rules/{rule['id']}/waiting-items", json={"latest": latest}
    )


async def minutes(db: AsyncSession, count: int) -> None:
    """What the worker does in as many minutes, for the items someone asked for."""
    for _ in range(count):
        await gradual.release(db)
        await db.commit()
        await run_jobs()


async def test_the_first_import_waits_for_someone_to_ask(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, rule = summaries
    scenario = install(monkeypatch)
    # The short one is not for this rule: it is not counted.
    scenario.pages = [files(0, 3), files(3, 5), [item(9, type="document", body="Short")]]
    connection_id = await connect(db, world)
    await sync(connection_id)
    assert await waiting_jobs() == []
    assert await waiting_of(world, rule) == (5, 0)

    # Neither the minutes going by nor "Run now" spend anything on them.
    await minutes(db, 2)
    run = await world.admin.client.post(f"/automation-rules/{rule['id']}/run")
    assert run.status_code == 202, run.text
    await due_now()
    await run_jobs()
    assert model.bodies == []
    assert await waiting_of(world, rule) == (5, 0)

    # The latest two, one a minute; then the others are still there to ask for.
    asked = await ask(world, rule, 2)
    assert asked.status_code == 200, asked.text
    assert asked.json()["waiting"] == {"held": 3, "asked": 2, "per_day": gradual.ASKED_PER_DAY}
    await minutes(db, 1)
    assert await waiting_of(world, rule) == (3, 1)
    await minutes(db, 3)
    assert await waiting_of(world, rule) == (3, 0)
    assert len(model.bodies) == 2
    await ask(world, rule, 1000)
    # Stopped before it began.
    await ask(world, rule, 0)
    await minutes(db, 1)
    assert await waiting_of(world, rule) == (3, 0)

    dropped = await world.admin.client.delete(f"/automation-rules/{rule['id']}/waiting-items")
    assert dropped.json()["waiting"] is None
    await minutes(db, 1)
    assert len(await runs_of(uuid.UUID(rule["id"]))) == 3  # The run asked by hand, and two.


async def test_an_imported_item_that_changes_is_worked_on_at_once_and_waits_no_more(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    _, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2)]
    connection_id = await connect(db, world)
    await sync(connection_id)

    changed = item(
        1, type="document", body=f"New. {LONG}", updated_at=datetime(2026, 4, 1, tzinfo=UTC)
    )
    scenario.pages.append([changed])
    await sync(connection_id)
    await due_now()
    await run_jobs()
    items = await items_of(db, connection_id)
    assert [run.target_id for run in await runs_of(rule["id"])] == [items["1"].id]
    assert await waiting_of(world, rule) == (1, 0)


async def test_a_later_sync_starts_rules_at_once_for_its_first_items_only(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    _, rule = summaries
    monkeypatch.setattr(gradual, "AT_ONCE", 2)
    scenario = install(monkeypatch)
    scenario.pages = [[]]
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages.append(files(0, 4))
    await sync(connection_id)
    assert len(await waiting_jobs()) == 2
    assert await waiting_of(world, rule) == (2, 0)


async def test_what_was_asked_leaves_part_of_the_budget_and_what_it_ends_on_is_not_lost(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 3)]
    await sync(await connect(db, world))
    await ask(world, rule, 1000)
    monkeypatch.setattr(gradual, "ASKED_PER_DAY", 1)
    await minutes(db, 3)
    assert len(model.bodies) == 1
    assert await waiting_of(world, rule) == (0, 2)

    # The budget ends while one is on its way: it goes back to its place, and is done later.
    monkeypatch.setattr(gradual, "ASKED_PER_DAY", 100)
    with monkeypatch.context() as patch:
        patch.setattr(engine, "DAILY_MODEL_CALLS", 1)
        await minutes(db, 1)
    assert len(model.bodies) == 1
    assert await waiting_of(world, rule) == (0, 2)
    await minutes(db, 2)
    assert len(model.bodies) == 3
    assert await waiting_of(world, rule) is None


async def test_news_the_budget_could_not_pay_for_waits_too(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    _, rule = summaries
    monkeypatch.setattr(engine, "DAILY_MODEL_CALLS", 0)
    response = await world.editor.client.post(
        "/memory/items", json={"project_id": world.general, "title": "Move", "body": LONG}
    )
    assert response.status_code == 201, response.text
    await due_now()
    await run_jobs()
    [run] = await runs_of(uuid.UUID(rule["id"]))
    assert run.skipped == {"budget": 1}
    assert await waiting_of(world, rule) == (1, 0)


async def test_a_scheduled_rule_and_a_paused_one_do_not_spend_on_what_waits(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, rule = summaries
    url = f"/automation-rules/{rule['id']}"
    daily = {"type": "schedule", "every": "daily", "time": "08:00"}
    changed = await world.admin.client.patch(url, json={"trigger": daily})
    assert changed.status_code == 200, changed.text
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 3)]
    await sync(await connect(db, world))
    assert await waiting_of(world, rule) == (3, 0)
    await world.admin.client.post(f"{url}/run")
    await due_now()
    await run_jobs()
    assert model.bodies == []

    await ask(world, rule, 1000)
    assert (await world.admin.client.patch(url, json={"enabled": False})).status_code == 200
    await minutes(db, 2)
    assert model.bodies == []
    assert await waiting_of(world, rule) == (0, 3)
    assert (await world.admin.client.patch(url, json={"enabled": True})).status_code == 200
    await minutes(db, 3)
    assert len(model.bodies) == 3


async def leave(world: World, rule: dict) -> None:
    left = await world.admin.client.delete(f"/automation-rules/{rule['id']}/waiting-items")
    assert left.status_code == 200, left.text


async def run_all(world: World, rule: dict) -> None:
    """The rule asked to run by hand, and what follows."""
    run = await world.admin.client.post(f"/automation-rules/{rule['id']}/run")
    assert run.status_code == 202, run.text
    for _ in range(3):
        await due_now()
        await run_jobs()


@pytest.mark.parametrize("scheduled", [False, True])
async def test_what_was_left_alone_is_never_worked_on_until_its_text_changes(
    db: AsyncSession, world: World, monkeypatch, summaries, scheduled: bool
) -> None:
    model, rule = summaries
    if scheduled:
        daily = {"type": "schedule", "every": "daily", "time": "08:00"}
        url = f"/automation-rules/{rule['id']}"
        assert (await world.admin.client.patch(url, json={"trigger": daily})).is_success
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 3)]
    connection_id = await connect(db, world)
    await sync(connection_id)
    await leave(world, rule)
    await run_all(world, rule)
    if scheduled:
        await db.execute(
            update(AutomationRule).values(next_run_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()
        await triggers.enqueue_due(db)
        await db.commit()
        await due_now()
        await run_jobs()
    # Labels are not another version of it: other rules put them.
    items = await items_of(db, connection_id)
    await db.execute(
        update(MemoryItem).where(MemoryItem.id == items["0"].id).values(labels=["contract"])
    )
    await db.commit()
    await run_all(world, rule)
    assert model.bodies == []
    assert await waiting_of(world, rule) is None

    changed = item(
        1, type="document", body=f"New. {LONG}", updated_at=datetime(2026, 4, 1, tzinfo=UTC)
    )
    scenario.pages.append([changed])
    await sync(connection_id)
    await due_now()
    await run_jobs()
    if scheduled:
        await run_all(world, rule)
    assert model.bodies
    assert all("New. " in json.dumps(body) for body in model.bodies)


async def test_what_was_left_alone_waits_again_when_another_large_import_changes_it(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    _, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 3)]
    connection_id = await connect(db, world)
    await sync(connection_id)
    await leave(world, rule)
    monkeypatch.setattr(gradual, "AT_ONCE", 0)
    at = datetime(2026, 4, 1, tzinfo=UTC)
    scenario.pages.append(
        [item(1, type="document", body=f"New. {LONG}", updated_at=at), *files(2, 3)]
    )
    await sync(connection_id)
    assert await waiting_of(world, rule) == (1, 0)


async def test_no_more_than_the_number_shown_is_ever_asked_for(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    _, rule = summaries
    monkeypatch.setattr(gradual, "AT_ONCE", 0)
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2)]
    connection_id = await connect(db, world)
    await sync(connection_id)
    # The person sees two; three more come before they confirm.
    scenario.pages.append(files(2, 5))
    await sync(connection_id)
    assert (await ask(world, rule, 2)).json()["waiting"]["asked"] == 2
    url = f"/automation-rules/{rule['id']}/waiting-items"
    # "All of them, however many" cannot be asked for.
    assert (await world.admin.client.put(url, json={"latest": None})).status_code == 422
    assert await waiting_of(world, rule) == (3, 2)


async def test_the_share_of_the_day_counts_when_a_call_is_made(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, rule = summaries
    monkeypatch.setattr(gradual, "ASKED_PER_DAY", 1)
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 3)]
    await sync(await connect(db, world))
    await ask(world, rule, 1000)
    # Started, and queued behind other work, which spends meanwhile.
    for _ in range(3):
        await gradual.release(db)
        await db.commit()
    assert len(await waiting_jobs()) == 1
    assert await actions.reserve_model_call(uuid.UUID(world.acme), engine.DAILY_MODEL_CALLS)
    await run_jobs()
    assert model.bodies == []
    assert await waiting_of(world, rule) == (0, 3)
    # What is new still has the rest of the budget.
    response = await world.editor.client.post(
        "/memory/items", json={"project_id": world.general, "title": "Move", "body": LONG}
    )
    assert response.status_code == 201, response.text
    await due_now()
    await run_jobs()
    assert len(model.bodies) == 1


async def test_stopping_also_stops_what_was_on_its_way(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2)]
    await sync(await connect(db, world))
    await ask(world, rule, 1000)
    await gradual.release(db)
    await db.commit()
    await ask(world, rule, 0)
    await run_jobs()
    assert model.bodies == []
    assert await waiting_of(world, rule) == (2, 0)


async def test_an_asked_item_whose_worker_died_keeps_to_its_share(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 1)]
    connection_id = await connect(db, world)
    await sync(connection_id)
    await ask(world, rule, 1)
    [found] = (await items_of(db, connection_id)).values()
    db.add(
        AutomationRun(
            rule_id=uuid.UUID(rule["id"]),
            workspace_id=uuid.UUID(world.acme),
            trigger="memory_item",
            dedupe_key=f"item:{found.id}:{found.content_hash}",
            status=RunStatus.RUNNING,
            target_type="memory_item",
            target_id=found.id,
            lease_until=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    await db.commit()
    monkeypatch.setattr(gradual, "ASKED_PER_DAY", 0)
    assert await engine.recover_abandoned(db) == 1
    await db.commit()
    await run_jobs()
    assert model.bodies == []
    assert await waiting_of(world, rule) == (0, 1)


async def page_rule(world: World, action: dict, **conditions) -> dict:
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/automation-rules",
        json={
            "name": "News of the folder",
            "project_id": world.general,
            "trigger": {"type": "memory_item"},
            "conditions": conditions,
            "action": action,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_a_page_is_refreshed_for_the_item_that_matches_whichever_came_first(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    rule = await page_rule(world, {"type": "digest", "title": "Invoices"}, text_contains="invoice")
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2, "A brochure."), files(2, 4, "The invoice of March.")]
    connection_id = await connect(db, world)
    await sync(connection_id)
    assert len(await waiting_jobs()) == 1
    # The one that started it is gone by then: the others still count.
    items = await items_of(db, connection_id)
    await world.admin.client.delete(f"/memory/items/{items['2'].id}")
    await due_now()
    await run_jobs()
    assert len(await runs_of(uuid.UUID(rule["id"]))) == 1


async def test_a_digest_started_by_items_is_written_once_for_a_large_import(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    rule = await page_rule(world, {"type": "digest", "title": "What is new"})
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2), files(2, 4)]
    await sync(await connect(db, world))
    [job] = await waiting_jobs()
    assert job["args"]["rule_id"] == rule["id"]
    assert job["scheduled_at"] > datetime.now(UTC) + timedelta(minutes=50)


async def test_a_refresh_that_waits_is_only_for_the_rule_as_it_was(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, _ = summaries
    await imported(db, world.general, "Old", "It was there before.")
    rule = await page_rule(world, {"type": "digest", "title": "What is new"})
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2)]
    await sync(await connect(db, world))
    changed = await world.admin.client.patch(
        f"/automation-rules/{rule['id']}", json={"action": {"type": "summarise", "min_chars": 0}}
    )
    assert changed.status_code == 200, changed.text
    await due_now()
    await run_jobs()
    assert model.bodies == []


async def test_only_who_can_change_the_rule_decides_and_only_on_what_they_read(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    _, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2)]
    connection_id = await connect(db, world)
    await sync(connection_id)
    url = f"/automation-rules/{rule['id']}/waiting-items"
    for response in (
        await world.editor.client.put(url, json={"latest": 1}),
        await world.editor.client.delete(url),
    ):
        assert response.status_code == 403
    assert (await world.outsider.client.put(url, json={"latest": 1})).status_code == 404

    # An item in the trash is not counted, nor worked on.
    items = await items_of(db, connection_id)
    await world.admin.client.delete(f"/memory/items/{items['0'].id}")
    assert await waiting_of(world, rule) == (1, 0)
    # Who reads none of them is told nothing.
    seen = await world.viewer.client.get(f"/automation-rules/{rule['id']}")
    assert seen.status_code == 404 or seen.json()["waiting"] is None


# --- The text of the PDF and Word files of Google Drive --------------------------------------


API = "https://www.googleapis.com/drive/v3"
FOLDER = "1HandbookRootFolder"
WORD = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def drive_with(**documents: tuple[str, str, bytes]) -> MockSource:
    """A Drive folder of documents: id to name, type and content."""
    source = MockSource()
    add_token(source)
    root = {"id": FOLDER, "name": "Handbook", "mimeType": "application/vnd.google-apps.folder"}
    source.add("GET", f"{API}/files/{FOLDER}", json=root)
    source.add("GET", f"{API}/about", json={"user": {"emailAddress": "reader@acme.example"}})
    source.add("GET", f"{API}/changes/startPageToken", json={"startPageToken": "t1"})
    source.add("GET", f"{API}/changes", json={"changes": [], "newStartPageToken": "t1"})
    listed = []
    for file_id, (name, mime_type, data) in documents.items():
        listed.append(
            {
                "id": file_id,
                "name": name,
                "mimeType": mime_type,
                "parents": [FOLDER],
                "size": str(len(data)),
                "createdTime": "2026-01-10T09:00:00.000Z",
                "modifiedTime": "2026-02-01T10:00:00.000Z",
            }
        )
        source.add(
            "GET",
            f"{API}/files/{file_id}",
            params={"alt": "media"},
            handler=lambda request, data=data: httpx.Response(206, content=data),
        )
    source.add("GET", f"{API}/files", json={"files": listed})
    return source


async def test_drive_documents_are_read_and_the_others_say_why(
    db: AsyncSession, world: World
) -> None:
    pdf = make_pdf(["The contract ends on 31 May."])
    source = drive_with(
        contract=("Contract.pdf", "application/pdf", pdf),
        offer=("Offer.docx", WORD, make_docx()),
        locked=("Locked.pdf", "application/pdf", encrypt_pdf(pdf, "secret")),
        broken=("Broken.pdf", "application/pdf", b"%PDF-1.7 nothing else"),
        empty=("Empty.pdf", "application/pdf", b""),
    )
    connection_id = await connect(
        db,
        world,
        connector="google_drive",
        config={"auth": "service_account", "folders": [FOLDER]},
        secrets={"service_account_json": service_account_key()},
        transport=source.transport,
    )
    run = await sync(connection_id, transport=source.transport)
    assert (run.created, run.failed) == (5, 0)

    items = await items_of(db, connection_id)
    assert "ends on 31 May" in items["contract"].body
    assert "ship the importer in March" in items["offer"].body
    states = {key: value.meta["content"] for key, value in items.items()}
    assert states["contract"] == states["offer"] == "full"
    assert "password" in items["locked"].body
    assert states["broken"] == "failed"
    assert "is empty" in items["empty"].body
