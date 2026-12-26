"""First imports of many files: their text is read, and they do not start a wave of model calls."""

import uuid
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_google_common.testing import add_token, service_account_key
from syna_connector_sdk.testing import MockSource

from syna.automations import gradual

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
from .search_support import run_jobs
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


async def test_the_first_import_spreads_its_rules_over_the_following_days(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    model, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 3), files(3, 5)]
    connection_id = await connect(db, world)
    await sync(connection_id)

    jobs = await waiting_jobs()
    assert len(jobs) == 5
    due = [job["scheduled_at"] for job in jobs]
    gaps = [later - earlier for earlier, later in pairwise(due)]
    assert all(abs(gap - gradual.SPACING) < timedelta(seconds=5) for gap in gaps)
    assert due[0] < datetime.now(UTC) + timedelta(minutes=10)
    assert model.bodies == []

    # A second import waits its turn after the first one.
    scenario.pages = [files(10, 11)]
    other = await connect(db, world)
    await sync(other)
    last = (await waiting_jobs())[-1]["scheduled_at"]
    assert abs(last - due[-1] - gradual.SPACING) < timedelta(seconds=5)

    await due_now()
    await run_jobs()
    assert len(await runs_of(rule["id"])) == 6


async def test_an_imported_item_that_changes_is_worked_on_at_once_and_only_once(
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
    items = await items_of(db, connection_id)
    keys = [job["queueing_lock"] for job in await waiting_jobs()]
    assert keys[-1] == f"automation:{rule['id']}:item:{items['1'].id}"

    await due_now()
    await run_jobs()
    runs = await runs_of(rule["id"])
    assert sorted(run.target_id for run in runs) == sorted([items["0"].id, items["1"].id])


async def test_a_later_sync_starts_rules_at_once_for_its_first_items_only(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    monkeypatch.setattr(gradual, "AT_ONCE", 2)
    scenario = install(monkeypatch)
    scenario.pages = [[]]
    connection_id = await connect(db, world)
    await sync(connection_id)
    scenario.pages.append(files(0, 4))
    await sync(connection_id)
    later = [":later:" in job["queueing_lock"] for job in await waiting_jobs()]
    assert later == [False, False, True, True]


async def test_editing_a_rule_does_not_lose_the_items_still_waiting(
    db: AsyncSession, world: World, monkeypatch, summaries
) -> None:
    _, rule = summaries
    scenario = install(monkeypatch)
    scenario.pages = [files(0, 2)]
    await sync(await connect(db, world))
    response = await world.admin.client.patch(
        f"/automation-rules/{rule['id']}", json={"conditions": {"kinds": ["source"]}}
    )
    assert response.status_code == 200, response.text
    await due_now()
    await run_jobs()
    assert len(await runs_of(uuid.UUID(rule["id"]))) == 2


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
