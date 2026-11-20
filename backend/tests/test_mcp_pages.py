"""Organising pages and reading their history through the MCP server, exactly as far as the
pages API lets the same token go."""

import uuid

import pytest

from syna.mcp.server import rate_limit

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .test_whiteboards_nesting import page

READ_TOOLS: set[str] = set()
WRITE_TOOLS = {"set_page_icon"}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def token(api: Api, actor: Actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


# --- The catalogue ------------------------------------------------------------


async def test_read_only_tokens_get_the_reading_tools_only(api: Api, world: World) -> None:
    sample = await page(world.editor, world.general, "Handbook", level_rank=0)
    async with connect(await token(api, world.editor, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        refused = await call(client, "set_page_icon", id=sample["id"], icon="📄")
    assert names >= READ_TOOLS
    assert not names & WRITE_TOOLS
    assert refused.error["code"] == "tool.not_found"
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names >= READ_TOOLS | WRITE_TOOLS
    # No purge, no restoring of a revision, no change of who reads a page.
    assert not any("purge" in name or "level" in name or "share" in name for name in names)


# --- Icons and order ----------------------------------------------------------


async def test_an_icon_is_set_listed_and_removed(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    other = await page(world.editor, world.general, "Notes", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        created = await ok(
            client, "create_page", project_id=world.general, title="Runbook", icon="🚀"
        )
        set_icon = await ok(client, "set_page_icon", id=handbook["id"], icon="📚")
        listed = await ok(client, "list_pages", project_id=world.general)
        removed = await ok(client, "set_page_icon", id=handbook["id"])
        read = await ok(client, "get_page", id=handbook["id"])
    assert created.data["page"]["icon"] == "🚀"
    assert set_icon.data["page"]["icon"] == "📚"
    # The tree in its order, with icons: what an agent needs to see the result of a change.
    nodes = listed.data["pages"]
    assert [(n["title"], n["icon"], n["order"]) for n in nodes] == [
        ("Handbook", "📚", 0),
        ("Notes", None, 1),
        ("Runbook", "🚀", 2),
    ]
    assert removed.data["page"]["icon"] is None
    assert read.data["page"]["icon"] is None
    stored = (await world.editor.client.get(f"/pages/{handbook['id']}")).json()
    assert stored["icon"] is None
    assert (await world.editor.client.get(f"/pages/{other['id']}")).json()["icon"] is None
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_id"]) for e in reversed(events)] == [
        ("create_page", created.data["page"]["id"]),
        ("set_page_icon", handbook["id"]),
        ("set_page_icon", handbook["id"]),
    ]
    assert all(e["metadata"]["token_id"] for e in events)


@pytest.mark.parametrize("icon", ["star", ":party-parrot:", "A🙂", "1", "📄 📄", "é", "x" * 65])
async def test_only_a_standard_emoji_is_an_icon(api: Api, world: World, icon: str) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        refused = await call(client, "set_page_icon", id=handbook["id"], icon=icon)
        on_create = await call(
            client, "create_page", project_id=world.general, title="x", icon=icon
        )
    assert refused.error["code"] == on_create.error["code"] == "request.invalid"
    stored = (await world.editor.client.get(f"/pages/{handbook['id']}")).json()
    assert stored["icon"] is None


@pytest.mark.parametrize("icon", ["📄", "👩‍💻", "🇮🇹", "👍🏽", "1️⃣", "🗂️"])
async def test_the_emoji_of_the_picker_are_accepted(api: Api, world: World, icon: str) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        done = await ok(client, "set_page_icon", id=handbook["id"], icon=icon)
    assert done.data["page"]["icon"] == icon


# --- Scope --------------------------------------------------------------------


async def test_what_is_out_of_reach_cannot_be_changed(api: Api, world: World) -> None:
    """A page of a project the token is not limited to, one above its level cap, and one that
    does not exist all answer alike."""
    internal = await page(world.owner, world.general, "Roadmap", level_rank=10)
    secret = await page(world.owner, world.secret, "Payroll", level_rank=0)
    missing = str(uuid.uuid4())
    capped = await token(api, world.editor, max_level_rank=0)
    limited = await token(api, world.owner, project_ids=[world.secret])
    async with connect(await token(api, world.editor)) as client:
        baseline = (await call(client, "set_page_icon", id=missing, icon="📄")).error
        hidden = await call(client, "set_page_icon", id=secret["id"], icon="📄")
    async with connect(capped) as client:
        above_cap = await call(client, "set_page_icon", id=internal["id"], icon="📄")
    async with connect(limited) as client:
        outside = await call(client, "set_page_icon", id=internal["id"], icon="📄")
        inside = await ok(client, "set_page_icon", id=secret["id"], icon="📄")
    assert baseline["code"] == "page.not_found"
    assert hidden.error == above_cap.error == outside.error == baseline
    assert inside.data["page"]["icon"] == "📄"
    assert (await world.owner.client.get(f"/pages/{internal['id']}")).json()["icon"] is None


async def test_a_viewer_is_refused_like_the_api_refuses_them(api: Api, world: World) -> None:
    sample = await page(world.owner, world.general, "Handbook", level_rank=0)
    rest, created = await api.token(world.viewer)
    response = await rest.patch(f"/pages/{sample['id']}", json={"icon": "📄"})
    async with connect(created["token"]) as client:
        refused = await call(client, "set_page_icon", id=sample["id"], icon="📄")
    assert response.status_code == 403
    assert refused.error["code"] == response.json()["code"] == "permission.role_required"
    assert (await world.owner.client.get(f"/pages/{sample['id']}")).json()["icon"] is None
