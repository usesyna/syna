"""Synced blocks: read through their original page, never copied into the pages showing them."""

import asyncio
import uuid
from pathlib import Path

import psycopg
import pytest
from pycrdt import Doc, XmlFragment
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import UserSession
from syna.config import Settings, get_settings
from syna.db import SessionLocal, engine
from syna.mcp import content as mcp_content
from syna.pages import document
from syna.pages.markdown import page_content_to_markdown
from syna.pages.models import ContentDependency, Page, PageReference, ReferenceTarget
from syna.pages.realtime import rooms
from syna.sharing.limits import public_limiter
from syna.synced_blocks import service
from syna.synced_blocks.models import SyncedBlock, SyncedBlockRevision
from syna.workspaces.models import Project

from .conftest import Actor, Api, World
from .database_support import create_database, create_row
from .mcp_support import call as call_tool
from .mcp_support import connect, ok
from .test_ask_proposals import _apply, _conversation, _propose
from .test_exports import build, download, request
from .test_page_memory import mirror_of, run_job
from .test_pages import create
from .test_sharing import allow, level, read, store
from .test_sharing import publish as share
from .test_sites import PUBLIC
from .test_sites import publish as publish_site
from .test_two_step_domains import require_two_step

SECRET = "Launch moves to May"


@pytest.fixture
def disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "synced_blocks_enabled", False)


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(get_settings(), "synced_blocks_enabled", True)
    service.changes.clear()
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


def shown(block_id: str, container_id: str = "synced") -> dict:
    return {
        "type": "blockContainer",
        "attrs": {"id": container_id},
        "content": [{"type": "syncedBlock", "attrs": {"syncedBlockId": block_id}}],
    }


def nested(text: str) -> dict:
    return {
        "type": "blockGroup",
        "content": [
            {
                "type": "blockContainer",
                "attrs": {"id": "child"},
                "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
            }
        ],
    }


async def settle(page_id: str, block_id: str, *children: dict) -> None:
    """Store a page showing the block, then let the job that follows run."""
    container = shown(block_id)
    container["content"].extend(children)
    await store(page_id, container)
    await run_job(page_id)


async def make(actor: Actor, page_id: str, title: str = "Status", lines=None) -> dict:
    response = await actor.client.post(
        f"/pages/{page_id}/synced-blocks",
        json={"title": title, "lines": lines if lines is not None else [SECRET]},
    )
    assert response.status_code == 201, response.text
    return response.json()["block"]


async def test_synced_blocks_are_on_unless_turned_off(world: World) -> None:
    assert Settings.model_fields["synced_blocks_enabled"].default is True


async def test_an_instance_can_turn_synced_blocks_off(
    world: World, api: Api, disabled: None
) -> None:
    page = await create(world.editor, world.general, "Origin")
    client = world.editor.client
    response = await client.post(f"/pages/{page['id']}/synced-blocks", json={"title": "Status"})
    assert response.status_code == 404
    assert response.json()["code"] == "synced_block.not_found"
    listed = await client.get(f"/workspaces/{world.acme}/synced-blocks")
    assert listed.status_code == 404
    instance = await client.get("/instance")
    assert "synced_blocks" not in instance.json()["capabilities"]
    # The same answer before anything else is looked at: credentials, ids, the body.
    anonymous = api.client()
    for method, path in (
        ("get", f"/synced-blocks/{uuid.uuid4()}"),
        ("get", "/synced-blocks/not-an-id"),
        ("put", "/synced-blocks/not-an-id"),
        ("post", f"/pages/{page['id']}/synced-blocks"),
    ):
        for caller in (anonymous, client):
            answer = await getattr(caller, method)(path)
            assert answer.status_code == 404, (method, path, answer.text)
            assert answer.json()["code"] == "synced_block.not_found"
            assert answer.headers["cache-control"] == "private, no-store"


async def test_while_off_nothing_makes_or_lists_a_synced_block(
    world: World, db: AsyncSession, disabled: None
) -> None:
    host = await create(world.editor, world.general, "Plan")
    target = str(uuid.uuid4())
    written = mcp_content.from_markdown(f"[synced block](syna://synced-block/{target})")
    assert document.embedded_synced_blocks(written) == []
    await settle(host["id"], target)
    listed = await db.scalars(
        select(PageReference.target_id).where(
            PageReference.page_id == host["id"],
            PageReference.target_type == ReferenceTarget.SYNCED_BLOCK,
        )
    )
    assert listed.all() == []


async def test_readers_of_the_original_read_it_and_its_editors_change_it(
    world: World, api: Api, enabled: None
) -> None:
    instance = await world.editor.client.get("/instance")
    assert "synced_blocks" in instance.json()["capabilities"]
    # Level 10: the editor (clearance 10) and the admin reach it, the viewer (0) does not.
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    assert block["source"] == {"page_id": origin["id"], "title": "Launch status", "level_rank": 10}
    assert block["can_edit"] is True
    url = f"/synced-blocks/{block['id']}"

    for outsider in (world.viewer, world.outsider):
        hidden = await outsider.client.get(url)
        assert hidden.status_code == 404
        assert hidden.headers["cache-control"] == "private, no-store"
        assert SECRET not in hidden.text
        assert (await outsider.client.get(f"{url}/revisions")).status_code == 404
    assert (await world.viewer.client.get(f"/workspaces/{world.acme}/synced-blocks")).json() == []
    assert (await world.admin.client.get(url)).json()["lines"] == [SECRET]

    found = await world.editor.client.get(
        f"/workspaces/{world.acme}/synced-blocks", params={"q": "launch"}
    )
    assert [choice["id"] for choice in found.json()] == [block["id"]]
    missing = await world.editor.client.get(
        f"/workspaces/{world.acme}/synced-blocks", params={"q": "nothing like it"}
    )
    assert missing.json() == []

    # A reader who may not edit the original reads it and cannot change it.
    open_origin = await create(world.editor, world.general, "Open", level_rank=0)
    open_block = await make(world.editor, open_origin["id"], lines=["Visible"])
    open_url = f"/synced-blocks/{open_block['id']}"
    read_only = await world.viewer.client.get(open_url)
    assert (read_only.status_code, read_only.json()["can_edit"]) == (200, False)
    refused = await world.viewer.client.put(
        open_url, json={"title": "Mine", "lines": [], "base_version": 1}
    )
    assert refused.status_code == 403

    changed = await world.editor.client.put(
        url, json={"title": "Status", "lines": ["One\nTwo", "  ", "Three"], "base_version": 1}
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["lines"], changed.json()["version"]) == (["One", "Two", "Three"], 2)
    stale = await world.editor.client.put(
        url, json={"title": "Status", "lines": [], "base_version": 1}
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "synced_block.version_conflict"
    invalid = await world.editor.client.put(url, json={"title": "Status"})
    assert invalid.status_code == 422
    signed_out = await api.client().get(url)
    assert signed_out.status_code == 401
    # Nor is any refusal kept: the same request may be answered otherwise later.
    for answer in (stale, invalid, signed_out):
        assert answer.headers["cache-control"] == "private, no-store"

    listed_revisions = await world.editor.client.get(f"{url}/revisions")
    revisions = listed_revisions.json()["revisions"]
    assert [revision["lines"] for revision in revisions] == [["One", "Two", "Three"], [SECRET]]
    # Nothing a reader is answered is kept for later, or for someone else.
    for answer in (listed_revisions, found, await world.editor.client.get(url)):
        assert answer.headers["cache-control"] == "private, no-store"
    # A restore names the version it was chosen from: a stale one changes nothing.
    stale_restore = await world.editor.client.post(
        f"{url}/revisions/{revisions[1]['id']}/restore", json={"base_version": 1}
    )
    assert stale_restore.status_code == 409
    assert stale_restore.json()["code"] == "synced_block.version_conflict"
    restored = await world.editor.client.post(
        f"{url}/revisions/{revisions[1]['id']}/restore", json={"base_version": 2}
    )
    assert (restored.json()["lines"], restored.json()["version"]) == ([SECRET], 3)
    # Newest first by the version each one is, whatever time their transactions began.
    listed = (await world.editor.client.get(f"{url}/revisions")).json()["revisions"]
    assert [revision["version"] for revision in listed] == [3, 2, 1]

    # In the trash, the original takes the block with it.
    assert (await world.editor.client.delete(f"/pages/{origin['id']}")).status_code == 204
    assert (await world.editor.client.get(url)).status_code == 404


async def test_a_page_showing_a_synced_block_never_holds_its_content(
    world: World, api: Api, db: AsyncSession, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    host = await create(world.editor, world.general, "Plan", level_rank=0)
    await settle(host["id"], block["id"], nested("Written on the host"))

    stored = await db.scalar(
        select(Page).where(Page.id == host["id"]).execution_options(populate_existing=True)
    )
    await db.refresh(stored, ["content_text", "content_json"])
    assert SECRET not in stored.content_text
    assert document.embedded_synced_blocks(stored.content_json) == [uuid.UUID(block["id"])]
    assert SECRET not in page_content_to_markdown(stored.content_json)
    mirror = await mirror_of(db, host["id"])
    assert mirror is None or SECRET not in (mirror.body or "")

    # Shown in: the pages the reader can open.
    shown_in = (await world.editor.client.get(f"/synced-blocks/{block['id']}")).json()
    assert [place["title"] for place in shown_in["shown_in"]] == ["Plan"]

    # Agents read and write back only its address.
    markdown = mcp_content.to_markdown(stored.content_json, {}, {})
    assert f"syna://synced-block/{block['id']}" in markdown
    assert SECRET not in markdown
    back = mcp_content.from_markdown(markdown)
    assert document.embedded_synced_blocks(back) == document.embedded_synced_blocks(
        stored.content_json
    )

    # An export of the workspace holds the host page without the block.
    archive = await download(world.admin, await build(await request(world.admin, world.acme)))
    assert SECRET not in archive.read("pages/general/Plan.md").decode()

    # The public of a link gets nothing of it.
    public_limiter.clear()
    await allow(world)
    link = await share(world.editor, host["id"])
    served = await read(api.client(), link["link"]["token"])
    assert served.status_code == 200, served.text
    assert SECRET not in served.text
    assert "syncedBlock" not in served.text
    assert block["id"] not in served.text
    # In its place, a placeholder with nothing of it; what the host wrote under it stays.
    [container] = served.json()["content"]["content"][0]["content"]
    assert container["content"][0] == {"type": "siteEmbed"}
    assert "Written on the host" in str(container["content"][1])
    public_limiter.clear()


async def test_a_site_shows_a_placeholder_for_a_synced_block(
    world: World, api: Api, enabled: None
) -> None:
    public_limiter.clear()
    await allow(world)
    origin = await create(world.editor, world.general, "Launch status", level_rank=0)
    block = await make(world.editor, origin["id"])
    home = await create(world.editor, world.general, "Home", level_rank=0)
    await settle(home["id"], block["id"])
    await publish_site(world, root_id=home["id"])
    public = await api.client().get(f"{PUBLIC}/items/{home['id']}")
    assert public.status_code == 200, public.text
    assert public.json()["content"]["content"][0]["content"][0]["content"] == [
        {"type": "siteEmbed"}
    ]
    assert SECRET not in public.text
    assert block["id"] not in public.text
    public_limiter.clear()


async def test_detaching_needs_every_reader_of_the_page_to_read_the_original(
    world: World, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}/detach"

    async def check(page: dict, actor: Actor = world.editor) -> dict:
        response = await actor.client.get(url, params={"page_id": page["id"]})
        assert response.status_code == 200, response.text
        return response.json()

    same = await create(world.editor, world.general, "Same level", level_rank=10)
    assert await check(same) == {"allowed": True, "reason": None}
    wider = await create(world.editor, world.general, "Everyone", level_rank=0)
    assert await check(wider) == {"allowed": False, "reason": "audience"}

    public_limiter.clear()
    await allow(world)
    await share(world.editor, same["id"])
    assert await check(same) == {"allowed": False, "reason": "public"}
    public_limiter.clear()

    # Who cannot read the block learns nothing; who cannot edit the page may not detach.
    decided = await world.editor.client.get(url, params={"page_id": wider["id"]})
    assert decided.headers["cache-control"] == "private, no-store"
    hidden = await world.viewer.client.get(url, params={"page_id": wider["id"]})
    assert hidden.status_code == 404
    open_origin = await create(world.editor, world.general, "Open", level_rank=0)
    open_block = await make(world.editor, open_origin["id"])
    refused = await world.viewer.client.get(
        f"/synced-blocks/{open_block['id']}/detach", params={"page_id": wider["id"]}
    )
    assert refused.status_code == 403


async def test_revisions_keep_the_level_they_were_written_at(world: World, enabled: None) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}"
    await level(world.editor, origin["id"], 0)
    changed = await world.editor.client.put(
        url, json={"title": "Status", "lines": ["Open to all"], "base_version": 1}
    )
    assert changed.status_code == 200, changed.text

    # A reader below the former level reads the block and only what was written since.
    seen = await world.viewer.client.get(f"{url}/revisions")
    assert [revision["lines"] for revision in seen.json()["revisions"]] == [["Open to all"]]
    assert SECRET not in seen.text

    # The earlier content is not written back below the level it was written at.
    revisions = (await world.editor.client.get(f"{url}/revisions")).json()["revisions"]
    assert [revision["version"] for revision in revisions] == [2, 1]
    refused = await world.editor.client.post(
        f"{url}/revisions/{revisions[1]['id']}/restore", json={"base_version": 2}
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "synced_block.revision_level"
    assert (await world.viewer.client.get(url)).json()["lines"] == ["Open to all"]
    hidden = await world.viewer.client.post(
        f"{url}/revisions/{revisions[1]['id']}/restore", json={"base_version": 2}
    )
    assert hidden.status_code in (403, 404)


async def test_history_tells_the_version_now_when_the_newest_is_out_of_reach(
    world: World, enabled: None
) -> None:
    origin = await create(world.admin, world.general, "Launch status", level_rank=10)
    block = await make(world.admin, origin["id"], lines=["Open"])
    url = f"/synced-blocks/{block['id']}"
    await level(world.admin, origin["id"], 20)
    changed = await world.admin.client.put(
        url, json={"title": "Status", "lines": [SECRET], "base_version": 1}
    )
    assert changed.status_code == 200, changed.text
    await level(world.admin, origin["id"], 10)

    # The editor reads the block now, not the change written above their clearance.
    history = (await world.editor.client.get(f"{url}/revisions")).json()
    assert history["version"] == 2
    assert [revision["version"] for revision in history["revisions"]] == [1]
    assert SECRET not in str(history)
    restored = await world.editor.client.post(
        f"{url}/revisions/{history['revisions'][0]['id']}/restore",
        json={"base_version": history["version"]},
    )
    assert restored.status_code == 200, restored.text
    assert (restored.json()["lines"], restored.json()["version"]) == (["Open"], 3)


async def test_a_change_waits_for_a_move_or_trash_of_the_original_and_sees_it(
    world: World, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}"
    async with SessionLocal() as other:
        # What a trash of the page holds while it commits: the lock of its project's tree.
        await other.execute(
            select(Project.id).where(Project.id == world.general).with_for_update(key_share=True)
        )
        await other.execute(
            update(Page).where(Page.id == origin["id"]).values(trashed_at=func.now())
        )
        save = asyncio.create_task(
            world.editor.client.put(
                url, json={"title": "Status", "lines": ["Late"], "base_version": 1}
            )
        )
        await asyncio.sleep(0.5)
        assert not save.done()
        await other.commit()
    response = await save
    assert response.status_code == 404
    async with SessionLocal() as session:
        await session.execute(update(Page).where(Page.id == origin["id"]).values(trashed_at=None))
        await session.commit()
    assert (await world.editor.client.get(url)).json()["lines"] == [SECRET]


async def test_a_database_row_holds_synced_blocks_like_a_document(
    world: World, enabled: None
) -> None:
    database = await create_database(world.editor, world.general)
    row = await create_row(world.editor, database)
    block = await make(world.editor, row["id"])
    assert block["source"]["page_id"] == row["id"]
    refused = await world.editor.client.post(
        f"/pages/{database['id']}/synced-blocks", json={"title": "Status"}
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "synced_block.not_a_document"


async def test_detaching_follows_where_the_pages_are_not_who_is_a_member(
    world: World, api: Api, enabled: None
) -> None:
    # Every member of Other reads level 10: the text still keeps its level.
    origin = await create(world.owner, world.other_general, "Launch status", level_rank=10)
    block = await make(world.owner, origin["id"])
    lower = await create(world.owner, world.other_general, "Everyone", level_rank=0)
    url = f"/synced-blocks/{block['id']}/detach"
    checked = await world.owner.client.get(url, params={"page_id": lower["id"]})
    assert checked.json() == {"allowed": False, "reason": "audience"}

    # A private project's text stays out of a project the whole workspace reads.
    hidden = await create(world.owner, world.secret, "Private plan", level_rank=0)
    private_block = await make(world.owner, hidden["id"])
    general = await create(world.owner, world.general, "Plan", level_rank=0)
    checked = await world.owner.client.get(
        f"/synced-blocks/{private_block['id']}/detach", params={"page_id": general["id"]}
    )
    assert checked.json() == {"allowed": False, "reason": "audience"}


async def test_detached_text_stays_in_the_project_of_its_original(
    world: World, api: Api, enabled: None
) -> None:
    # Everyone reads both projects: the text still stays where its original decides.
    elsewhere = (await api.create_project(world.owner, world.acme, "Elsewhere"))["id"]
    origin = await create(world.owner, world.general, "Launch status", level_rank=0)
    block = await make(world.owner, origin["id"])
    host = await create(world.owner, elsewhere, "Plan", level_rank=0)
    await settle(host["id"], block["id"])
    url = f"/synced-blocks/{block['id']}/detach"
    checked = await world.owner.client.get(url, params={"page_id": host["id"]})
    assert checked.json() == {"allowed": False, "reason": "audience"}
    refused = await world.owner.client.post(
        url, json={"page_id": host["id"], "container_id": "synced", "base_version": 1}
    )
    assert (refused.status_code, refused.json()["params"]) == (409, {"reason": "audience"})


async def test_detaching_looks_at_what_is_really_published(world: World, enabled: None) -> None:
    public_limiter.clear()
    await allow(world)
    origin = await create(world.editor, world.general, "Launch status", level_rank=0)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}/detach"

    async def check(page: dict) -> dict:
        response = await world.editor.client.get(url, params={"page_id": page["id"]})
        assert response.status_code == 200, response.text
        return response.json()

    # A site of the project serves its root and what is under it, not the rest.
    home = await create(world.editor, world.general, "Home", level_rank=0)
    beside = await create(world.editor, world.general, "Beside", level_rank=0)
    under = await create(world.editor, world.general, "Under", level_rank=0, parent_id=home["id"])
    await publish_site(world, root_id=home["id"])
    assert await check(home) == {"allowed": False, "reason": "public"}
    assert await check(under) == {"allowed": False, "reason": "public"}
    assert await check(beside) == {"allowed": True, "reason": None}
    # Moved out from under the root since, the page is no longer served there.
    moved = await world.editor.client.post(f"/pages/{under['id']}/move", json={"parent_id": None})
    assert moved.status_code == 200, moved.text
    assert await check(under) == {"allowed": True, "reason": None}

    public_limiter.clear()


async def test_the_original_never_turns_its_block_into_text(
    world: World, db: AsyncSession, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=0)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}/detach"
    checked = await world.editor.client.get(url, params={"page_id": origin["id"]})
    assert checked.json() == {"allowed": False, "reason": "original"}
    container = document.top_level_nodes(await stored_json(db, origin["id"]))[-1]
    refused = await world.editor.client.post(
        url,
        json={"page_id": origin["id"], "container_id": container["attrs"]["id"], "base_version": 1},
    )
    assert (refused.status_code, refused.json()["params"]) == (409, {"reason": "original"})
    assert document.embedded_synced_blocks(await stored_json(db, origin["id"])) == [
        uuid.UUID(block["id"])
    ]


async def stored_json(db: AsyncSession, page_id: str) -> dict:
    page = await db.scalar(
        select(Page).where(Page.id == page_id).execution_options(populate_existing=True)
    )
    await db.refresh(page, ["content_json"])
    return page.content_json


async def test_detaching_writes_the_text_in_place_and_keeps_where_it_came_from(
    world: World, db: AsyncSession, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"], lines=["Owner: Sara"])
    host = await create(world.editor, world.general, "Plan", level_rank=10)
    await settle(host["id"], block["id"], nested("Written on the host"))
    url = f"/synced-blocks/{block['id']}/detach"
    body = {"page_id": host["id"], "container_id": "synced", "base_version": 1}
    changed = await world.editor.client.put(
        f"/synced-blocks/{block['id']}",
        json={"title": "Status", "lines": ["Owner: Sara", SECRET], "base_version": 1},
    )
    assert changed.status_code == 200, changed.text

    # What the caller saw is what may be written: a newer content refuses it.
    stale = await world.editor.client.post(url, json=body)
    assert (stale.status_code, stale.json()["code"]) == (409, "synced_block.version_conflict")
    elsewhere = await world.editor.client.post(
        url, json={**body, "base_version": 2, "container_id": "child"}
    )
    assert elsewhere.status_code == 409
    assert elsewhere.json()["code"] == "synced_block.placement_missing"
    assert document.embedded_synced_blocks(await stored_json(db, host["id"])) == [
        uuid.UUID(block["id"])
    ]

    done = await world.editor.client.post(url, json={**body, "base_version": 2})
    assert done.status_code == 200, done.text
    blocks = document.top_level_nodes(await stored_json(db, host["id"]))
    assert [node["content"][0]["type"] for node in blocks] == [
        "paragraph",
        "bulletListItem",
        "bulletListItem",
    ]
    assert blocks[0]["content"][0]["content"] == [
        {"type": "text", "text": "Status", "marks": [{"type": "bold"}]}
    ]
    assert blocks[1]["content"][0]["content"][0]["text"] == "Owner:"
    # What the host wrote under the synced block stays, after the text and in order.
    assert "Written on the host" in str(blocks[2]["content"][1])
    assert SECRET in str(blocks[2]["content"][0])

    # The page keeps the original as the source of the text, as a copy would.
    sources = await db.scalars(
        select(ContentDependency.source_ids).where(ContentDependency.target_id == host["id"])
    )
    assert sources.all() == [[uuid.UUID(origin["id"])]]
    lowered = await world.editor.client.put(
        f"/pages/{host['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert (lowered.status_code, lowered.json()["code"]) == (409, "content.source_audience")
    public_limiter.clear()
    await allow(world)
    published = await world.editor.client.post(
        f"/pages/{host['id']}/public-link", json={"confirm": True}
    )
    assert (published.status_code, published.json()["code"]) == (
        403,
        "public_link.source_audience",
    )
    public_limiter.clear()


async def test_detaching_rechecks_who_reads_the_page_at_the_change(
    world: World, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    host = await create(world.editor, world.general, "Everyone", level_rank=0)
    await settle(host["id"], block["id"])
    refused = await world.editor.client.post(
        f"/synced-blocks/{block['id']}/detach",
        json={"page_id": host["id"], "container_id": "synced", "base_version": 1},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "synced_block.detach_refused"
    assert refused.json()["params"] == {"reason": "audience"}


def text_block(container_id: str, kind: str, text: str, *children: dict, bold=False) -> dict:
    node: dict = {"type": kind, "attrs": {"level": 2} if kind == "heading" else {}}
    if text:
        run: dict = {"type": "text", "text": text}
        if bold:
            run["marks"] = [{"type": "bold"}]
        node["content"] = [run]
    return {"type": "blockContainer", "attrs": {"id": container_id}, "content": [node, *children]}


async def count_blocks(db: AsyncSession) -> int:
    return await db.scalar(select(func.count()).select_from(SyncedBlock))


async def test_a_new_synced_block_is_shown_where_it_was_asked_for(
    world: World, db: AsyncSession, enabled: None
) -> None:
    page = await create(world.editor, world.general, "Plan")
    await store(
        page["id"], text_block("intro", "paragraph", "Intro"), text_block("empty", "paragraph", "")
    )
    url = f"/pages/{page['id']}/synced-blocks"

    # In place of an empty line.
    made = await world.editor.client.post(url, json={"anchor_id": "empty"})
    assert made.status_code == 201, made.text
    first = made.json()
    blocks = document.top_level_nodes(await stored_json(db, page["id"]))
    assert [node["attrs"]["id"] for node in blocks] == ["intro", first["container_id"]]
    assert blocks[1]["content"][0]["attrs"] == {"syncedBlockId": first["block"]["id"]}

    # Right after a line of text.
    made = await world.editor.client.post(url, json={"anchor_id": "intro"})
    second = made.json()
    blocks = document.top_level_nodes(await stored_json(db, page["id"]))
    assert [node["attrs"]["id"] for node in blocks] == [
        "intro",
        second["container_id"],
        first["container_id"],
    ]

    # Nowhere to show it: nothing is made.
    before = await count_blocks(db)
    missing = await world.editor.client.post(url, json={"anchor_id": "gone"})
    assert (missing.status_code, missing.json()["code"]) == (409, "synced_block.blocks_missing")
    assert await count_blocks(db) == before


async def test_blocks_of_text_become_a_synced_block_in_their_place(
    world: World, db: AsyncSession, enabled: None
) -> None:
    page = await create(world.editor, world.general, "Plan")
    await store(
        page["id"],
        text_block("before", "paragraph", "Before"),
        text_block("title", "paragraph", "Status", bold=True),
        text_block("owner", "paragraph", "Owner: Sara"),
        text_block(
            "list",
            "bulletListItem",
            "Ship it",
            {"type": "blockGroup", "content": [text_block("later", "paragraph", "Later")]},
        ),
        text_block("after", "paragraph", "After"),
    )
    url = f"/pages/{page['id']}/synced-blocks"
    seen = {"title": "Status", "lines": ["Owner: Sara", "Ship it", "Later"]}

    # Not one run of blocks: the one between them would move.
    apart = await world.editor.client.post(url, json={**seen, "replace_ids": ["title", "list"]})
    assert (apart.status_code, apart.json()["code"]) == (409, "synced_block.blocks_missing")
    # Not the text the caller saw: an edit of theirs has not arrived yet.
    stale = await world.editor.client.post(
        url, json={**seen, "lines": ["Owner: Sar"], "replace_ids": ["owner", "title", "list"]}
    )
    assert (stale.status_code, stale.json()["code"]) == (409, "synced_block.blocks_changed")
    assert await count_blocks(db) == 0

    made = await world.editor.client.post(
        url, json={**seen, "replace_ids": ["owner", "title", "list"]}
    )
    assert made.status_code == 201, made.text
    created = made.json()
    assert (created["block"]["title"], created["block"]["lines"]) == (
        "Status",
        ["Owner: Sara", "Ship it", "Later"],
    )
    blocks = document.top_level_nodes(await stored_json(db, page["id"]))
    assert [node["attrs"]["id"] for node in blocks] == ["before", created["container_id"], "after"]
    revisions = await world.editor.client.get(f"/synced-blocks/{created['block']['id']}/revisions")
    assert [revision["version"] for revision in revisions.json()["revisions"]] == [1]

    # A paragraph leading into a list is its title, without the colon.
    await store(
        page["id"],
        text_block("lead", "paragraph", "Before the release:"),
        text_block("item", "bulletListItem", "Build signed"),
    )
    led = await world.editor.client.post(
        url,
        json={
            "title": "Before the release",
            "lines": ["Build signed"],
            "replace_ids": ["lead", "item"],
        },
    )
    assert led.status_code == 201, led.text
    assert (led.json()["block"]["title"], led.json()["block"]["lines"]) == (
        "Before the release",
        ["Build signed"],
    )
    # Read as before, with the paragraph as a line, it is taken as it was seen.
    await store(
        page["id"],
        text_block("lead", "paragraph", "Before the release:"),
        text_block("item", "bulletListItem", "Build signed"),
    )
    legacy = await world.editor.client.post(
        url,
        json={"lines": ["Before the release:", "Build signed"], "replace_ids": ["lead", "item"]},
    )
    assert legacy.status_code == 201, legacy.text
    assert (legacy.json()["block"]["title"], legacy.json()["block"]["lines"]) == (
        "",
        ["Before the release:", "Build signed"],
    )
    # A lead of 200 characters and its colon is a title, over 100 lines below it too.
    lead = "x" * 200
    nested = [text_block(f"n{n}", "paragraph", f"Item {n}") for n in range(1, 100)]
    await store(
        page["id"],
        text_block("lead", "paragraph", f"{lead}:"),
        text_block("list", "bulletListItem", "Item 0", {"type": "blockGroup", "content": nested}),
    )
    full = await world.editor.client.post(
        url,
        json={
            "title": lead,
            "lines": [f"Item {n}" for n in range(100)],
            "replace_ids": ["lead", "list"],
        },
    )
    assert full.status_code == 201, full.text
    assert full.json()["block"]["title"] == lead

    # Too long for a title, it stays a line.
    long = "x" * 201
    await store(
        page["id"],
        text_block("lead", "paragraph", long),
        text_block("item", "bulletListItem", "Build signed"),
    )
    lined = await world.editor.client.post(
        url, json={"lines": [long, "Build signed"], "replace_ids": ["lead", "item"]}
    )
    assert lined.status_code == 201, lined.text
    assert lined.json()["block"]["lines"] == [long, "Build signed"]

    # Anything but text stays a block of the page.
    image = {
        "type": "blockContainer",
        "attrs": {"id": "image"},
        "content": [{"type": "image", "attrs": {"url": "https://example.com/a.png"}}],
    }
    await store(page["id"], text_block("one", "paragraph", "One"), image)
    before = await count_blocks(db)
    refused = await world.editor.client.post(url, json={"replace_ids": ["one", "image"]})
    assert (refused.status_code, refused.json()["code"]) == (422, "synced_block.not_text")
    assert await count_blocks(db) == before

    # Nor does text holding what a synced block cannot keep: a mention, a link.
    mention = text_block("mention", "paragraph", "See ")
    mention["content"][0]["content"].append(
        {"type": "pageMention", "attrs": {"pageId": page["id"]}}
    )
    link = text_block("link", "paragraph", "")
    link["content"][0]["content"] = [
        {"type": "text", "text": "the plan", "marks": [{"type": "link", "attrs": {"href": "x"}}]}
    ]
    await store(page["id"], mention, link)
    for block_id in ("mention", "link"):
        refused = await world.editor.client.post(url, json={"replace_ids": [block_id]})
        assert (refused.status_code, refused.json()["code"]) == (422, "synced_block.not_text")
    assert await count_blocks(db) == before
    assert [
        node["attrs"]["id"] for node in document.top_level_nodes(await stored_json(db, page["id"]))
    ] == ["mention", "link"]


async def test_a_change_refuses_when_the_original_moved_while_it_waited(
    world: World, api: Api, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}"
    elsewhere = (await api.create_project(world.owner, world.acme, "Elsewhere"))["id"]
    async with SessionLocal() as other:
        await other.execute(
            select(Project.id).where(Project.id == world.general).with_for_update(key_share=True)
        )
        await other.execute(
            update(Page).where(Page.id == origin["id"]).values(project_id=elsewhere)
        )
        save = asyncio.create_task(
            world.editor.client.put(
                url, json={"title": "Status", "lines": ["Late"], "base_version": 1}
            )
        )
        await asyncio.sleep(0.5)
        assert not save.done()
        await other.commit()
    response = await save
    assert (response.status_code, response.json()["code"]) == (409, "synced_block.source_moved")
    assert (await world.editor.client.get(url)).json()["lines"] == [SECRET]


async def test_a_change_waiting_for_a_sign_out_is_refused(world: World, enabled: None) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}"
    revision = (await world.editor.client.get(f"{url}/revisions")).json()["revisions"][0]
    for path, body in (
        (url, {"title": "Status", "lines": ["Late"], "base_version": 1}),
        (f"{url}/revisions/{revision['id']}/restore", {"base_version": 1}),
    ):
        async with SessionLocal() as other:
            # Who signs out holds the session until it is gone.
            await other.execute(
                select(UserSession.id)
                .where(UserSession.user_id == world.editor.id)
                .with_for_update()
            )
            method = world.editor.client.put if path == url else world.editor.client.post
            save = asyncio.create_task(method(path, json=body))
            await asyncio.sleep(0.5)
            sessions = await other.scalars(
                select(UserSession).where(UserSession.user_id == world.editor.id)
            )
            kept = [(row.id, row.token_hash, row.expires_at) for row in sessions]
            await other.execute(delete(UserSession).where(UserSession.user_id == world.editor.id))
            await other.commit()
        response = await save
        assert response.status_code == 401, response.text
        async with SessionLocal() as restore_session:
            for session_id, token_hash, expires_at in kept:
                restore_session.add(
                    UserSession(
                        id=session_id,
                        user_id=world.editor.id,
                        token_hash=token_hash,
                        expires_at=expires_at,
                    )
                )
            await restore_session.commit()
    assert (await world.editor.client.get(url)).json()["version"] == 1


async def test_the_content_and_the_access_to_it_are_read_together(
    world: World, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    address = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    changed: list[bool] = []

    def meanwhile(_conn, _cursor, statement: str, *_args: object) -> None:
        # Right after the block is first read, its text is opened up and the page lowered.
        if changed or "synced_blocks" not in statement:
            return
        changed.append(True)
        with psycopg.connect(address) as other:
            other.execute(
                "UPDATE synced_blocks SET lines = '[\"Open to all\"]' WHERE id = %s",
                (block["id"],),
            )
            other.execute("UPDATE pages SET level_rank = 0 WHERE id = %s", (origin["id"],))

    event.listen(engine.sync_engine, "after_cursor_execute", meanwhile)
    try:
        response = await world.viewer.client.get(f"/synced-blocks/{block['id']}")
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", meanwhile)
    assert changed
    assert SECRET not in response.text
    assert response.status_code == 404
    assert (await world.viewer.client.get(f"/synced-blocks/{block['id']}")).json()["lines"] == [
        "Open to all"
    ]


async def test_while_off_a_page_shows_no_synced_block_it_did_not_show_before(
    world: World, db: AsyncSession, enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=0)
    block = await make(world.editor, origin["id"])
    other = await make(world.editor, origin["id"], title="Other")
    host = await create(world.editor, world.general, "Plan", level_rank=0)
    first = shown(block["id"])
    first["content"].append(nested("Written on the host"))
    await store(host["id"], first, shown(block["id"], "second"))
    await run_job(host["id"])
    monkeypatch.setattr(get_settings(), "synced_blocks_enabled", False)

    def edit(doc: Doc) -> bool:
        # What the editor can do: copy a block, and point another at a new synced block.
        fragment = doc.get(document.FRAGMENT, type=XmlFragment)
        found = {c.attributes.get("id"): (p, c) for p, _, c in document.block_containers(fragment)}
        (group, _), (_, second) = found["synced"], found["second"]
        with doc.transaction():
            document.insert_node(group, 2, shown(block["id"], "copy"))
            second.children[0].attributes["syncedBlockId"] = other["id"]
        return True

    await rooms.write(uuid.UUID(host["id"]), edit)
    stored = await stored_json(db, host["id"])
    # Only what was shown before stays, with what is nested under it, and is still listed:
    # turned on again, the block is shown there.
    await run_job(host["id"])
    monkeypatch.setattr(get_settings(), "synced_blocks_enabled", True)
    placed = (await world.editor.client.get(f"/synced-blocks/{block['id']}")).json()
    assert [place["title"] for place in placed["shown_in"]] == ["Plan"]
    assert document.synced_placements(stored) == {("synced", block["id"])}
    blocks = document.top_level_nodes(stored)
    assert [node["attrs"]["id"] for node in blocks] == ["synced", "second", "copy"]
    assert [node["content"][0]["type"] for node in blocks[1:]] == ["paragraph", "paragraph"]
    assert "Written on the host" in str(blocks[0]["content"][1])


async def test_withdrawing_the_original_takes_out_only_the_text_unsynced_from_it(
    world: World, db: AsyncSession, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    host = await create(world.editor, world.general, "Plan", level_rank=10)
    notes = await create(world.editor, world.general, "Notes", level_rank=10, parent_id=host["id"])
    placed = shown(block["id"])
    placed["content"].append(nested("Written on the host"))
    await store(host["id"], text_block("intro", "paragraph", "Intro"), placed)
    await run_job(host["id"])
    done = await world.editor.client.post(
        f"/synced-blocks/{block['id']}/detach",
        json={"page_id": host["id"], "container_id": "synced", "base_version": 1},
    )
    assert done.status_code == 200, done.text
    kept = await world.editor.client.post(f"/pages/{host['id']}/revisions", json={})
    assert kept.status_code == 201, kept.text
    assert SECRET in (await world.editor.client.get(f"/pages/{host['id']}/content")).text

    # The original goes to the trash: its text leaves the page, and only it.
    assert (await world.editor.client.delete(f"/pages/{origin['id']}")).status_code == 204
    page = await world.editor.client.get(f"/pages/{host['id']}")
    assert page.status_code == 200, page.text
    assert (await world.viewer.client.get(f"/pages/{notes['id']}")).status_code == 404
    assert (await world.editor.client.get(f"/pages/{notes['id']}")).json()["parent_id"] == host[
        "id"
    ]
    stored = await stored_json(db, host["id"])
    assert SECRET not in str(stored)
    assert [node["attrs"]["id"] for node in document.top_level_nodes(stored)] == [
        "intro",
        "child",
    ]
    # Nor does any version of the page keep it.
    revisions = (await world.editor.client.get(f"/pages/{host['id']}/revisions")).json()
    assert revisions
    for revision in revisions:
        read = await world.editor.client.get(f"/pages/{host['id']}/revisions/{revision['id']}")
        assert read.status_code == 200, read.text
        assert SECRET not in read.text
        assert "Intro" in read.text
    # Nothing of it is left to judge the page by: it is a page like any other.
    sources = await db.scalars(
        select(ContentDependency.id).where(ContentDependency.target_id == host["id"])
    )
    assert sources.all() == []


async def test_text_unsynced_from_another_page_never_becomes_a_synced_block(
    world: World, db: AsyncSession, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=10)
    block = await make(world.editor, origin["id"])
    host = await create(world.editor, world.general, "Plan", level_rank=10)
    await store(
        host["id"],
        text_block("intro", "paragraph", "Intro"),
        shown(block["id"]),
        text_block("outro", "paragraph", "Outro"),
    )
    await run_job(host["id"])
    done = await world.editor.client.post(
        f"/synced-blocks/{block['id']}/detach",
        json={"page_id": host["id"], "container_id": "synced", "base_version": 1},
    )
    assert done.status_code == 200, done.text
    ids = [
        node["attrs"]["id"] for node in document.top_level_nodes(await stored_json(db, host["id"]))
    ]
    unsynced = [node for node in ids if node not in ("intro", "outro")]
    assert len(unsynced) == 2
    before = await count_blocks(db)

    # Withdrawing the original takes that text out of the page: as a synced block it would
    # stay, read wherever it is shown. Nor does it go in with text of the page itself.
    url = f"/pages/{host['id']}/synced-blocks"
    for replace, seen in (
        (unsynced, {"title": "Status", "lines": [SECRET]}),
        (["intro", *unsynced], {"title": "", "lines": ["Intro", "Status", SECRET]}),
    ):
        refused = await world.editor.client.post(url, json={**seen, "replace_ids": replace})
        assert (refused.status_code, refused.json()["code"]) == (
            409,
            "synced_block.derived_text",
        ), refused.text
    assert await count_blocks(db) == before
    assert SECRET in str(await stored_json(db, host["id"]))

    # The page's own text still can.
    made = await world.editor.client.post(
        url, json={"title": "", "lines": ["Outro"], "replace_ids": ["outro"]}
    )
    assert made.status_code == 201, made.text


async def test_a_project_moved_to_another_workspace_takes_its_synced_blocks(
    world: World, enabled: None, db: AsyncSession
) -> None:
    owner = world.owner
    added = await owner.client.post(
        f"/workspaces/{world.acme}/levels",
        json={"rank": 15, "name": "Team only", "color": "#135790"},
    )
    assert added.is_success, added.text
    project = await owner.client.post(
        f"/workspaces/{world.acme}/projects",
        json={"name": "Field notes", "default_level_rank": 10},
    )
    assert project.is_success, project.text
    project_id = project.json()["id"]
    page = await create(owner, project_id, "Origin", level_rank=15)
    block = await make(owner, page["id"])

    move = f"/projects/{project_id}/merge-into"
    body = {"target_workspace_id": world.other, "confirm_name": "Field notes"}
    moved = await owner.client.post(move, json=body)
    assert moved.is_success, moved.text

    stored = await db.get_one(SyncedBlock, uuid.UUID(block["id"]))
    assert stored.workspace_id == uuid.UUID(world.other)
    # The other workspace has no level 15: what was written at it is read at the next one.
    ranks = await db.scalars(
        select(SyncedBlockRevision.level_rank).where(SyncedBlockRevision.block_id == stored.id)
    )
    assert list(ranks) == [20]
    for workspace_id, found in ((world.other, [block["id"]]), (world.acme, [])):
        listed = await owner.client.get(f"/workspaces/{workspace_id}/synced-blocks")
        assert listed.is_success, listed.text
        assert [item["id"] for item in listed.json()] == found, listed.text


async def test_a_private_original_keeps_its_block_to_its_readers(
    world: World, enabled: None
) -> None:
    origin = await create(world.owner, world.general, "Private launch", level_rank=0)
    block = await make(world.owner, origin["id"])
    host = await create(world.owner, world.general, "Plan", level_rank=0)
    await settle(host["id"], block["id"])
    url = f"/synced-blocks/{block['id']}"
    assert (await world.viewer.client.get(url)).status_code == 200

    closed = await world.owner.client.put(
        f"/pages/{origin['id']}/privacy", json={"mode": "author", "confirm": True}
    )
    assert closed.status_code == 200, closed.text
    # Not even an admin of the workspace: the page showing it stays open to them.
    for actor in (world.admin, world.viewer):
        assert (await actor.client.get(f"/pages/{host['id']}")).status_code == 200
        for path in (url, f"{url}/revisions", f"{url}/detach?page_id={host['id']}"):
            hidden = await actor.client.get(path)
            assert hidden.status_code == 404, path
            assert "Private" not in hidden.text
        listed = await actor.client.get(f"/workspaces/{world.acme}/synced-blocks")
        assert listed.json() == []
    # Its text never becomes text of a page others read.
    refused = await world.owner.client.post(
        f"{url}/detach",
        json={"page_id": host["id"], "container_id": "synced", "base_version": 1},
    )
    assert (refused.status_code, refused.json()["params"]) == (409, {"reason": "audience"})


async def test_titles_of_hidden_pages_never_show(world: World, enabled: None) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=0)
    block = await make(world.editor, origin["id"])
    hidden_host = await create(world.editor, world.general, "Hidden host", level_rank=10)
    await settle(hidden_host["id"], block["id"])
    seen = await world.viewer.client.get(f"/synced-blocks/{block['id']}")
    assert seen.status_code == 200
    assert "Hidden host" not in seen.text
    assert hidden_host["id"] not in seen.text

    secret = await create(world.editor, world.general, "Hidden origin", level_rank=10)
    await make(world.editor, secret["id"], title="Hidden block")
    for words in ("", "Hidden"):
        listed = await world.viewer.client.get(
            f"/workspaces/{world.acme}/synced-blocks", params={"q": words}
        )
        assert "Hidden" not in listed.text


async def test_limited_tokens_reach_only_their_part(world: World, api: Api, enabled: None) -> None:
    low = await create(world.owner, world.general, "Low", level_rank=0)
    high = await create(world.owner, world.general, "High", level_rank=10)
    elsewhere = await create(world.owner, world.secret, "Elsewhere", level_rank=0)
    blocks = {page["title"]: await make(world.owner, page["id"]) for page in (low, high, elsewhere)}

    limited, _ = await api.token(world.owner, project_ids=[world.general], max_level_rank=0)
    assert (await limited.get(f"/synced-blocks/{blocks['Low']['id']}")).status_code == 200
    for title in ("High", "Elsewhere"):
        assert (await limited.get(f"/synced-blocks/{blocks[title]['id']}")).status_code == 404
    listed = await limited.get(f"/workspaces/{world.acme}/synced-blocks")
    assert [choice["source"]["title"] for choice in listed.json()] == ["Low"]

    reading, _ = await api.token(world.owner, read_only=True)
    url = f"/synced-blocks/{blocks['Low']['id']}"
    assert (await reading.get(url)).json()["can_edit"] is False
    refused = await reading.put(url, json={"title": "", "lines": ["Changed"], "base_version": 1})
    assert refused.status_code == 403


async def test_a_workspace_requiring_two_step_closes_its_blocks(
    world: World, enabled: None
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=0)
    block = await make(world.editor, origin["id"])
    await require_two_step(world)
    hidden = await world.editor.client.get(f"/synced-blocks/{block['id']}")
    assert hidden.status_code in (403, 404)
    assert SECRET not in hidden.text
    changed = await world.editor.client.put(
        f"/synced-blocks/{block['id']}", json={"title": "", "lines": ["Late"], "base_version": 1}
    )
    assert changed.status_code in (403, 404)
    listed = await world.editor.client.get(f"/workspaces/{world.acme}/synced-blocks")
    assert SECRET not in listed.text
    assert block["id"] not in listed.text


async def test_a_locked_original_keeps_its_block_as_it_is(world: World, enabled: None) -> None:
    origin = await create(world.editor, world.general, "Policy", level_rank=0)
    block = await make(world.editor, origin["id"])
    url = f"/synced-blocks/{block['id']}"
    change = {"title": "Status", "lines": ["Changed"], "base_version": 1}
    locked = await world.editor.client.put(f"/pages/{origin['id']}/lock", json={"locked": True})
    assert locked.is_success, locked.text
    assert (await world.editor.client.get(url)).json()["can_edit"] is False
    first = (await world.editor.client.get(f"{url}/revisions")).json()["revisions"][0]
    for refused in (
        await world.editor.client.put(url, json=change),
        await world.editor.client.post(
            f"{url}/revisions/{first['id']}/restore", json={"base_version": 1}
        ),
    ):
        assert (refused.status_code, refused.json()["code"]) == (409, "page.locked")
    await world.editor.client.put(f"/pages/{origin['id']}/lock", json={"locked": False})
    assert (await world.editor.client.put(url, json=change)).status_code == 200


async def test_a_change_resets_the_verification_of_the_original(
    world: World, enabled: None
) -> None:
    origin = await create(world.owner, world.general, "Policy", level_rank=0)
    block = await make(world.owner, origin["id"])
    await world.owner.client.patch(
        f"/projects/{world.general}", json={"verification_reset_on_edit": True}
    )
    await world.owner.client.post(f"/pages/{origin['id']}/verification")
    changed = await world.editor.client.put(
        f"/synced-blocks/{block['id']}",
        json={"title": "Status", "lines": ["Changed"], "base_version": 1},
    )
    assert changed.status_code == 200, changed.text
    page = (await world.owner.client.get(f"/pages/{origin['id']}")).json()
    assert page["verification"]["state"] == "unverified"


async def test_the_audit_log_names_changes_to_who_reads_the_page(
    world: World, enabled: None
) -> None:
    origin = await create(world.owner, world.general, "Launch status", level_rank=10)
    block = await make(world.owner, origin["id"])
    url = f"/synced-blocks/{block['id']}"
    await world.owner.client.put(
        url, json={"title": "Status", "lines": ["Changed"], "base_version": 1}
    )
    first = (await world.owner.client.get(f"{url}/revisions")).json()["revisions"][-1]
    await world.owner.client.post(
        f"{url}/revisions/{first['id']}/restore", json={"base_version": 2}
    )
    host = await create(world.owner, world.general, "Plan", level_rank=10)
    await settle(host["id"], block["id"])
    detached = await world.owner.client.post(
        f"{url}/detach",
        json={"page_id": host["id"], "container_id": "synced", "base_version": 3},
    )
    assert detached.status_code == 200, detached.text
    params = [
        ("action", f"synced_block.{verb}") for verb in ("create", "update", "restore", "detach")
    ]
    log = f"/workspaces/{world.acme}/audit"
    listed = await world.owner.client.get(log, params=params)
    assert [(event["action"], event["target_id"]) for event in listed.json()["items"]] == [
        ("synced_block.detach", host["id"]),
        ("synced_block.restore", origin["id"]),
        ("synced_block.update", origin["id"]),
        ("synced_block.create", origin["id"]),
    ]
    assert SECRET not in listed.text
    # Closed to its author, the original takes its events out of the log of the others.
    await world.owner.client.put(
        f"/pages/{origin['id']}/privacy", json={"mode": "author", "confirm": True}
    )
    assert (await world.admin.client.get(log, params=params)).json()["items"] == []


async def test_changes_have_a_ceiling_per_person(
    world: World, enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    origin = await create(world.editor, world.general, "Launch status", level_rank=0)
    block = await make(world.editor, origin["id"])
    monkeypatch.setattr(service.changes, "limit", 2)
    url = f"/synced-blocks/{block['id']}"
    ok = await world.editor.client.put(url, json={"lines": ["One"], "base_version": 1})
    assert ok.status_code == 200
    refused = await world.editor.client.put(url, json={"lines": ["Two"], "base_version": 2})
    assert (refused.status_code, refused.json()["code"]) == (429, "synced_block.rate_limited")
    assert int(refused.headers["retry-after"]) > 0
    # Another person is counted apart.
    other = await world.owner.client.put(url, json={"lines": ["Two"], "base_version": 2})
    assert other.status_code == 200


async def test_agents_read_and_change_a_block_with_the_access_of_their_token(
    world: World, api: Api, enabled: None
) -> None:
    origin = await create(world.owner, world.general, "Launch status", level_rank=10)
    block = await make(world.owner, origin["id"])
    _, created = await api.token(world.owner)
    async with connect(created["token"]) as client:
        read = await ok(client, "get_synced_block", id=block["id"])
        assert read.data["synced_block"]["lines"] == [SECRET]
        changed = await ok(
            client,
            "update_synced_block",
            id=block["id"],
            title="Status",
            lines=["Launch moves to June"],
            base_version=1,
        )
        assert changed.data["synced_block"]["version"] == 2
    _, created = await api.token(world.owner, max_level_rank=0)
    async with connect(created["token"]) as client:
        hidden = await call_tool(client, "get_synced_block", id=block["id"])
        assert hidden.error["code"] == "synced_block.not_found"


async def test_text_the_assistant_wrote_from_a_source_is_refused_as_what_it_is(
    world: World, db: AsyncSession, enabled: None
) -> None:
    editor = world.editor
    source = await create(editor, world.general, "Source")
    host = await create(editor, world.general, "Plan")
    conversation = await _conversation(db, editor, world.acme)
    proposed = await _propose(
        editor,
        conversation,
        "update_page",
        {"id": host["id"], "markdown": SECRET, "mode": "append"},
        [(Page, uuid.UUID(source["id"]))],
    )
    applied = await _apply(editor, conversation, proposed.proposal.id)
    assert applied.status_code == 200, applied.text
    [block_id] = [
        node["attrs"]["id"]
        for node in document.top_level_nodes(await stored_json(db, host["id"]))
        if SECRET in str(node)
    ]
    refused = await editor.client.post(
        f"/pages/{host['id']}/synced-blocks",
        json={"title": "", "lines": [SECRET], "replace_ids": [block_id]},
    )
    assert (refused.status_code, refused.json()["code"]) == (409, "synced_block.derived_text")
    assert "written from it by the assistant or an agent" in refused.json()["detail"]
