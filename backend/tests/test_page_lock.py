"""Locked pages: nobody changes them until an editor unlocks them."""

import pytest

from syna.mcp.server import rate_limit

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .test_pages import write
from .test_whiteboards_nesting import page


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def test_a_locked_page_refuses_changes_and_keeps_the_rest(world: World) -> None:
    editor = world.editor.client
    sample = await page(world.editor, world.general, "Handbook", level_rank=0)
    url = f"/pages/{sample['id']}"
    await write(world.editor, sample, "Final")
    assert (await world.viewer.client.put(f"{url}/lock", json={"locked": True})).status_code == 403

    locked = await editor.put(f"{url}/lock", json={"locked": True})
    assert locked.status_code == 200, locked.text
    assert locked.json()["locked_at"]
    assert locked.json()["locked_by_id"] == str(world.editor.id)

    current = (await editor.get(f"{url}/content")).json()
    for refused in (
        await editor.patch(url, json={"title": "Other"}),
        await editor.patch(url, json={"icon": "📄"}),
        await editor.put(
            f"{url}/content", json={"text": "Other", "base_version": current["version"]}
        ),
    ):
        assert (refused.status_code, refused.json()["code"]) == (409, "page.locked")
    assert (await editor.get(f"{url}/content")).json()["text"] == "Final"

    assert (await editor.post(f"{url}/revisions", json={"label": "Signed"})).status_code == 201
    assert (await editor.delete(url)).status_code in (200, 204)
    assert (await editor.post(f"{url}/restore")).status_code == 200

    opened = await world.admin.client.put(f"{url}/lock", json={"locked": False})
    assert opened.json()["locked_at"] is None
    assert opened.json()["locked_by_id"] is None
    assert (await editor.patch(url, json={"title": "Other"})).json()["title"] == "Other"


async def test_a_database_is_not_locked_as_a_page(world: World) -> None:
    base = await world.editor.client.post(
        f"/projects/{world.general}/databases", json={"title": "Tasks", "level_rank": 0}
    )
    assert base.status_code == 201, base.text
    url = f"/pages/{base.json()['id']}/lock"
    refused = await world.editor.client.put(url, json={"locked": True})
    assert (refused.status_code, refused.json()["code"]) == (409, "page.lock_unsupported")


async def test_an_agent_locks_a_page_and_cannot_write_in_a_locked_one(
    api: Api, world: World
) -> None:
    sample = await page(world.editor, world.general, "Handbook", level_rank=0)
    _, created = await api.token(world.editor)
    async with connect(created["token"]) as client:
        read = await ok(client, "get_page", id=sample["id"])
        assert (await ok(client, "lock_page", id=sample["id"])).data["locked"] is True
        refused = await call(
            client,
            "update_page",
            id=sample["id"],
            markdown="Other",
            base_version=read.data["page"]["version"],
        )
        assert refused.error["code"] == "page.locked"
        assert (await ok(client, "get_page", id=sample["id"])).data["page"]["locked"] is True
        assert (await ok(client, "lock_page", id=sample["id"], locked=False)).data[
            "locked"
        ] is False
        assert "locked" not in (await ok(client, "get_page", id=sample["id"])).data["page"]
