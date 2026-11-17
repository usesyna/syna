"""What rules reach since databases and connections: rows, page regions, connection targets."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import RunStatus
from syna.databases import access as database_access
from syna.databases import rows
from syna.db import SessionLocal
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import document
from syna.pages.realtime import rooms

from .automation_support import (
    FakeModel,
    create_rule,
    install_model,
    only_defaults,
    run_due,
    runs_of,
)
from .conftest import World
from .connection_fakes import Scenario, install
from .database_support import add_property, create_database

BODY = "Acme Farms delivers watercress and basil every Tuesday morning before nine."


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


@pytest.fixture
def scenario(monkeypatch: pytest.MonkeyPatch) -> Scenario:
    return install(monkeypatch)


@pytest.fixture
async def suppliers(db: AsyncSession, world: World) -> dict:
    database = await create_database(world.editor, world.general, "Suppliers", level_rank=0)
    notes = await add_property(world.editor, database, "Notes", "text")
    found = await database_access.get_database(
        db, world.editor.principal, uuid.UUID(database["id"])
    )
    row_id = await rows.create_row(
        db,
        world.editor.principal,
        found,
        title="Acme Farms",
        values={notes["id"]: "organic watercress"},
        body=BODY,
    )
    await db.commit()
    return {"database": database, "row_id": row_id}


async def mirror_of(page_id: uuid.UUID) -> MemoryItem | None:
    async with SessionLocal() as session:
        return await session.scalar(
            select(MemoryItem).where(
                MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(page_id)
            )
        )


async def test_summaries_and_labels_reach_rows_through_their_mirror(
    world: World, model: FakeModel, suppliers: dict
) -> None:
    await only_defaults(world.acme)
    common = {
        "project_id": world.general,
        "trigger": {"type": "page", "debounce_seconds": 10},
    }
    summary = await create_rule(
        world.editor,
        world.acme,
        name="Summaries",
        action={"type": "summarise", "min_chars": 10},
        **common,
    )
    labels = await create_rule(
        world.editor,
        world.acme,
        name="Kinds",
        action={"type": "classify", "labels": ["supplier", "customer"]},
        **common,
    )

    # A change of the row's body is a page change.
    def add(doc) -> bool:
        document.append_content(doc, document.from_text("Ask for the spring prices."))
        return True

    await rooms.write(suppliers["row_id"], add, editor_id=world.editor.id)
    await run_due()

    mirror = await mirror_of(suppliers["row_id"])
    assert mirror is not None
    assert mirror.summary == "A short summary of the source."
    assert mirror.labels == ["supplier"]
    for rule in (summary, labels):
        runs = await runs_of(rule["id"])
        assert [run.status for run in runs] == [RunStatus.SUCCEEDED], rule["name"]


async def test_page_rules_never_write_into_a_database_or_a_row(
    world: World, model: FakeModel, suppliers: dict
) -> None:
    database_id, row_id = suppliers["database"]["id"], str(suppliers["row_id"])
    for page_id in (database_id, row_id):
        block = await world.editor.client.post(
            f"/pages/{page_id}/living-blocks",
            json={"instruction": "vendor risk", "trigger": {"type": "manual"}},
        )
        assert (block.status_code, block.json()["code"]) == (
            422,
            "automation_rule.living_block_page",
        )
        digest = await world.editor.client.post(
            f"/workspaces/{world.acme}/automation-rules",
            json={
                "name": "Digest",
                "project_id": world.general,
                "trigger": {"type": "manual"},
                "action": {"type": "digest", "page_id": page_id},
            },
        )
        assert (digest.status_code, digest.json()["code"]) == (422, "automation_rule.digest_page")
    assert model.bodies == []


async def test_connection_actions_target_only_connections_of_the_workspace(
    world: World, scenario: Scenario
) -> None:
    from .test_connections_api import activate
    from .test_connections_api import create as create_connection

    elsewhere = await activate(world.owner, await create_connection(world.owner, world.other))
    here = await activate(world.admin, await create_connection(world.admin, world.acme))
    url = f"/workspaces/{world.acme}/automation-rules"

    async def attempt(**action) -> dict:
        # The owner reaches both workspaces and their connections.
        response = await world.owner.client.post(
            url,
            json={
                "name": "Follow up",
                "project_id": world.general,
                "trigger": {"type": "memory_item", "debounce_seconds": 0},
                "action": {
                    "type": "connection_action",
                    "action": "create_note",
                    "inputs": {"title": "{{item.title}}"},
                    **action,
                },
            },
        )
        return response

    other_workspace = await attempt(connection_id=elsewhere["id"])
    assert (other_workspace.status_code, other_workspace.json()["code"]) == (
        422,
        "automation_rule.unknown_connection",
    )
    unknown = await attempt(connection_id=str(uuid.uuid4()))
    assert unknown.status_code == 404
    # A rule names a connection and one of its actions: never an address, such as /mcp.
    for extra in ({"url": "https://syna.example/mcp"}, {"tool": "create_page"}):
        addressed = await attempt(connection_id=here["id"], **extra)
        assert addressed.status_code == 422, extra
    assert scenario.actions_run == []
