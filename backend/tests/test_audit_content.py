"""An audit entry never tells its reader more than they could read directly."""

import json

import pytest

from syna.mcp.server import rate_limit

from .conftest import Api, World
from .database_support import create_database, create_row
from .mcp_support import connect, ok
from .test_whiteboards_nesting import page


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


def mentions(event: dict, ids: set[str]) -> bool:
    return event["target_id"] in ids or any(value in json.dumps(event["metadata"]) for value in ids)


async def test_entries_about_content_follow_what_the_reader_can_read(
    api: Api, world: World
) -> None:
    """The admin (clearance 20) reads the log; the owner works on content at level 30."""
    suppliers = await create_database(world.owner, world.general, "Suppliers", level_rank=0)
    plain = (await create_row(world.owner, suppliers, "Plain", level_rank=0))["id"]
    vault = (await create_row(world.owner, suppliers, "Vault", level_rank=30))["id"]
    ledger = await create_database(world.owner, world.general, "Ledger", level_rank=30)
    board = await world.owner.client.post(
        f"/projects/{world.general}/whiteboards", json={"title": "Plans", "level_rank": 30}
    )
    assert board.status_code == 201, board.text
    board_id = board.json()["id"]
    hidden = {vault, ledger["id"], board_id}

    _, created = await api.token(world.owner)
    async with connect(created["token"]) as client:
        await ok(client, "update_page", id=vault, markdown="Gold.", mode="append")
        await ok(client, "duplicate_row", row_id=vault)
        await ok(client, "trash_rows", database_id=suppliers["id"], row_ids=[plain, vault])
        await ok(client, "restore_rows", database_id=suppliers["id"], row_ids=[plain])
        await ok(client, "create_view", database_id=ledger["id"], name="Totals")
        await ok(client, "add_property", database_id=ledger["id"], name="Amount", type="number")
        await ok(client, "rename_whiteboard", whiteboard_id=board_id, title="Secret plans")
    bulk = await world.owner.client.post(
        f"/databases/{suppliers['id']}/rows/bulk-restore", json={"row_ids": [vault]}
    )
    assert bulk.status_code == 200, bulk.text

    everything = await api.audit(world.owner, world.acme)
    seen = await api.audit(world.admin, world.acme)

    tools = [e["metadata"]["tool"] for e in everything if e["action"] == "mcp.write"]
    assert sorted(tools) == sorted(
        [
            "trash_rows",
            "restore_rows",
            "update_page",
            "duplicate_row",
            "create_view",
            "add_property",
            "rename_whiteboard",
        ]
    )
    assert [e for e in everything if mentions(e, hidden)]
    # Nothing about the restricted row, database or board: no id, no count.
    assert [e for e in seen if mentions(e, hidden)] == []
    assert [e["metadata"]["tool"] for e in seen if e["action"] == "mcp.write"] == ["restore_rows"]
    [restored] = [e for e in seen if e["action"] == "database_row.bulk_restore"]
    assert restored["metadata"]["row_ids"] == [plain]
    assert [e for e in seen if e["action"] == "database_row.bulk_trash"] == []
    assert len([e for e in everything if e["action"] == "database_row.bulk_restore"]) == 2
    # What the admin reads is listed as before.
    assert any(e["action"] == "database.create" and e["target_id"] == suppliers["id"] for e in seen)


async def test_content_deleted_since_is_known_only_to_who_reads_everything(
    api: Api, world: World
) -> None:
    suppliers = await create_database(world.owner, world.general, "Suppliers", level_rank=0)
    plain = (await create_row(world.owner, suppliers, "Plain", level_rank=0))["id"]
    vault = (await create_row(world.owner, suppliers, "Vault", level_rank=30))["id"]
    for row in (plain, vault):
        assert (await world.owner.client.delete(f"/database-rows/{row}")).status_code == 204
        purged = await world.owner.client.post(f"/database-rows/{row}/purge")
        assert purged.status_code == 204, purged.text

    owner = await api.audit(world.owner, world.acme)
    admin = await api.audit(world.admin, world.acme)

    assert {plain, vault} <= {e["target_id"] for e in owner}
    # Nothing tells what a row deleted since was: the admin does not read every level.
    assert {plain, vault} & {e["target_id"] for e in admin} == set()
    assert any(e["action"] == "database.create" for e in admin)


async def test_the_pages_of_the_log_follow_the_same_rule(api: Api, world: World) -> None:
    suppliers = await create_database(world.owner, world.general, "Suppliers", level_rank=0)
    for rank in (0, 30, 0, 30, 0):
        await create_row(world.owner, suppliers, f"Row {rank}", level_rank=rank)
    vault = await create_row(world.owner, suppliers, "Vault", level_rank=30)
    await world.owner.client.post(
        f"/databases/{suppliers['id']}/rows/bulk-trash", json={"row_ids": [vault["id"]]}
    )
    expected = [e["id"] for e in await api.audit(world.admin, world.acme)]

    paged: list[str] = []
    cursor = None
    while True:
        params = {"limit": 1, **({"cursor": cursor} if cursor else {})}
        response = await world.admin.client.get(f"/workspaces/{world.acme}/audit", params=params)
        assert response.status_code == 200, response.text
        paged += [e["id"] for e in response.json()["items"]]
        cursor = response.json()["next_cursor"]
        if cursor is None:
            break

    assert paged == expected


async def test_moves_level_changes_and_attachments_follow_the_same_rule(
    api: Api, world: World
) -> None:
    """What an entry counts is content too: the pages a move took along, the sub-pages a
    level change raised, an attachment with its level and size. The admin (clearance 20)
    reads none of it once one of them is above them."""
    handbook = await page(world.owner, world.general, "Handbook", level_rank=0)
    under = {"parent_id": handbook["id"]}
    plain = await page(world.owner, world.general, "Plain", level_rank=0, **under)
    vault = await page(world.owner, world.general, "Vault", level_rank=30, **under)
    raised = await world.owner.client.put(f"/pages/{handbook['id']}/level", json={"level_rank": 10})
    assert raised.status_code == 200, raised.text
    labs = await api.create_project(world.owner, world.acme, "Labs")
    moved = await world.owner.client.post(
        f"/pages/{handbook['id']}/move",
        json={"project_id": labs["id"], "parent_id": None, "confirm_widening": True},
    )
    assert moved.status_code == 200, moved.text
    files = {}
    for name, level in (("plan.txt", 10), ("salaries.txt", 30)):
        uploaded = await world.owner.client.post(
            f"/projects/{world.general}/attachments",
            files={"file": (name, b"data", "text/plain")},
            data={"level_rank": str(level)},
        )
        assert uploaded.status_code == 201, uploaded.text
        files[name] = uploaded.json()["id"]

    def about(events: list[dict], target: str) -> set[str]:
        return {e["action"] for e in events if e["target_id"] == target}

    owner = await api.audit(world.owner, world.acme)
    admin = await api.audit(world.admin, world.acme)
    # The owner reads every level: the entries hold what an auditor needs.
    assert {"page.change_level", "page.move"} <= about(owner, handbook["id"])
    [move] = [e for e in owner if e["action"] == "page.move"]
    assert {handbook["id"], plain["id"], vault["id"]} == set(move["metadata"]["page_ids"])
    [level] = [e for e in owner if e["action"] == "page.change_level"]
    assert level["metadata"]["page_ids"] == [plain["id"]]
    assert about(owner, files["salaries.txt"]) == {"attachment.create"}
    # The move took a page the admin cannot read along: it says nothing to them.
    assert "page.move" not in about(admin, handbook["id"])
    assert "page.change_level" in about(admin, handbook["id"])
    assert about(admin, files["plan.txt"]) == {"attachment.create"}
    assert about(admin, files["salaries.txt"]) == set()
    assert not any(mentions(e, {vault["id"], files["salaries.txt"]}) for e in admin)

    # The sub-page the level change raised goes above the admin: its count goes with it.
    higher = await world.owner.client.put(f"/pages/{plain['id']}/level", json={"level_rank": 30})
    assert higher.status_code == 200, higher.text
    admin = await api.audit(world.admin, world.acme)
    assert about(admin, handbook["id"]) & {"page.change_level", "page.move"} == set()
