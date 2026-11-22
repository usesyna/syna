"""A whiteboard icon follows the live access and metadata of its board."""

import json
import uuid

import pytest
from pydantic import TypeAdapter
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.icons import Icon, StandardIcon
from syna.whiteboards.models import Whiteboard

from .conftest import BACKEND_DIR, World
from .search_support import install_embeddings, run_jobs, search
from .test_page_memory import create as create_page
from .test_page_memory import settle
from .test_whiteboards import create


@pytest.mark.parametrize("language", ["en", "it"])
def test_the_icon_validator_accepts_the_entire_picker(language: str) -> None:
    data = BACKEND_DIR.parent / "frontend" / "node_modules" / "emojibase-data"
    if not data.is_dir():
        pytest.skip("Install the frontend dependencies to test the picker data.")

    path = data / language / "compact.json"
    standard = TypeAdapter(StandardIcon)
    permissive = TypeAdapter(Icon)
    # Match the groups offered by loadStandard in the frontend's emoji data loader.
    entries = [
        entry
        for entry in json.loads(path.read_text(encoding="utf-8"))
        if entry.get("group") not in (None, 2)
    ]
    assert entries
    for entry in entries:
        icon = entry["unicode"]
        canonical = standard.validate_python(icon)
        assert permissive.validate_python(icon) == canonical, entry["hexcode"]
        assert standard.validate_python(canonical) == canonical, entry["hexcode"]


async def test_an_icon_can_be_set_removed_and_read_without_changing_the_scene(
    world: World, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Roadmap", level_rank=0)
    url = f"/whiteboards/{board['id']}"
    assert board["icon"] is None

    changed = await world.editor.client.patch(url, json={"icon": "1\u20e3"})
    assert changed.status_code == 200, changed.text
    assert (changed.json()["title"], changed.json()["version"], changed.json()["icon"]) == (
        "Roadmap",
        board["version"],
        "1️⃣",
    )
    assert (await world.viewer.client.get(url)).json()["icon"] == "1️⃣"
    assert (await world.viewer.client.patch(url, json={"icon": None})).status_code == 403
    renamed = await world.editor.client.patch(url, json={"title": "  Updated roadmap  "})
    assert (renamed.json()["title"], renamed.json()["icon"]) == ("Updated roadmap", "1️⃣")

    removed = await world.editor.client.patch(url, json={"icon": None})
    assert removed.status_code == 200, removed.text
    assert removed.json()["icon"] is None
    events = list(
        await db.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "whiteboard.change_icon", AuditEvent.target_id == board["id"]
            )
        )
    )
    assert len(events) == 2
    assert all(not event.details for event in events)


async def test_picker_icons_are_stored_in_canonical_form(world: World) -> None:
    board = await create(world.owner, world.general, "Roadmap", icon="👍\ufe0f")
    assert board["icon"] == "👍"
    page = await create_page(world.owner, world.general, "Handbook", level_rank=0)
    client = world.owner.client
    for url, icon, canonical in (
        (f"/whiteboards/{board['id']}", "✌\ufe0e", "✌️"),
        (f"/pages/{page['id']}", "☀\ufe0e", "☀️"),
        (f"/projects/{world.general}", "🏳‍🌈", "🏳️‍🌈"),
        (f"/workspaces/{world.acme}", "✅\ufe0f", "✅"),
    ):
        changed = await client.patch(url, json={"icon": icon})
        assert changed.status_code == 200, changed.text
        assert changed.json()["icon"] == canonical
        assert (await client.get(url)).json()["icon"] == canonical


@pytest.mark.parametrize("icon", ["Roadmap", ":rocket:", "📄🚀", "€", "📄 text", ""])
async def test_create_and_update_validate_the_icon(world: World, icon: str) -> None:
    board = await create(world.editor, world.general, "Roadmap", icon="🧭")
    client = world.editor.client
    url = f"/whiteboards/{board['id']}"
    assert (
        await client.post(f"/projects/{world.general}/whiteboards", json={"icon": icon})
    ).status_code == 422
    assert (await client.patch(url, json={"icon": icon})).status_code == 422
    assert (await client.get(url)).json()["icon"] == "🧭"


async def test_search_and_suggestions_check_the_live_board_before_returning_its_icon(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_embeddings(monkeypatch)
    board = await create(world.owner, world.general, "Falcon roadmap", level_rank=0, icon="🦅")
    page = await create_page(world.owner, world.general, "Falcon handbook", level_rank=0, icon="📘")
    await settle(page["id"], ["Falcon handbook"])
    await run_jobs()
    viewer = world.viewer.client

    async def icons():
        hits = (await search(viewer, "falcon"))["hits"]
        suggested = (await search(viewer, "falcon", path="/search/suggest"))["items"]
        result = []
        for items in (hits, suggested):
            visible = {item["page_id"] or item["whiteboard_id"]: item["icon"] for item in items}
            assert visible[page["id"]] == "📘"
            result.append(visible.get(board["id"]))
        return result

    assert await icons() == ["🦅", "🦅"]

    # The next read must check the board itself, even when the mirror still has the old level.
    await db.execute(
        update(Whiteboard)
        .where(Whiteboard.id == uuid.UUID(board["id"]))
        .values(
            level_rank=30,
            icon="🔐",
        )
    )
    await db.commit()
    assert await icons() == [None, None]


async def test_trash_and_inactive_tenancy_hide_icons_from_regular_listings(world: World) -> None:
    client = world.owner.client
    board = await create(world.owner, world.general, "Roadmap", level_rank=0, icon="🗺️")
    url = f"/whiteboards/{board['id']}"
    listing = f"/projects/{world.general}/whiteboards"
    favourites = f"/workspaces/{world.acme}/favourites"
    assert (
        await client.post(favourites, json={"kind": "whiteboard", "target_id": board["id"]})
    ).status_code == 201
    assert (await client.get(favourites)).json()["items"][0]["icon"] == "🗺️"
    assert (await client.delete(url)).status_code == 204
    assert (await client.get(listing)).json() == []
    assert (await client.get(favourites)).json()["items"] == []
    assert (await client.patch(url, json={"icon": None})).status_code == 409

    assert (await client.post(f"{url}/restore")).json()["icon"] == "🗺️"
    assert (
        await client.post(f"/trash/project/{world.general}", json={"name": "General"})
    ).is_success
    assert (await client.get(url)).status_code == 404
    assert (await client.get(favourites)).json()["items"] == []
