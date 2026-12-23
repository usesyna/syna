"""Organising pages and reading their history through the MCP server, exactly as far as the
pages API lets the same token go."""

import asyncio
import base64
import io
import re
import uuid
from pathlib import Path

import pytest
from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from syna.config import get_settings
from syna.db import SessionLocal
from syna.mcp import pages as pages_tools
from syna.mcp.server import rate_limit
from syna.pages import mirror
from syna.pages import service as pages_service
from syna.pages.models import Page
from syna.permissions import Role
from syna.storage.models import Attachment
from syna.workspaces.models import Project

from .conftest import Actor, Api, World, wait_for_waiters
from .mcp_support import call, connect, ok
from .search_support import run_jobs
from .test_mcp_conversations import revoke
from .test_page_covers import PNG, attachment_status, set_image
from .test_pages import write
from .test_whiteboard_cards import board, card, draw
from .test_whiteboards_nesting import page

READ_TOOLS = {
    "list_trash",
    "list_page_revisions",
    "list_page_visits",
    "get_page_revision",
    "get_backlinks",
}
WRITE_TOOLS = {
    "set_page_icon",
    "lock_page",
    "set_page_cover",
    "move_page",
    "duplicate_page",
    "trash_page",
    "restore_page",
}


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    return tmp_path / "blobs"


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
        cover = await call(client, "set_page_cover", id=sample["id"], token="pine")
    assert names >= READ_TOOLS
    assert not names & WRITE_TOOLS
    assert refused.error["code"] == cover.error["code"] == "tool.not_found"
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names >= READ_TOOLS | WRITE_TOOLS
    assert "purge_page" in names
    assert not any("page" in name and ("level" in name or "share" in name) for name in names)
    assert "restore_page_revision" not in names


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
    assert "- 📚 Handbook [doc, " in listed.text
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


async def test_create_page_returns_the_timestamp_of_the_stored_content(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.editor)) as client:
        created = await ok(
            client, "create_page", project_id=world.general, title="Runbook", markdown="Start here."
        )
        new_page = created.data["page"]
        reread = await ok(client, "get_page", id=new_page["id"])

    assert new_page["version"] == reread.data["page"]["version"] == 1
    assert new_page["updated_at"] == reread.data["page"]["updated_at"]


async def test_update_page_preserves_marks_on_mentions_and_citations(
    api: Api, world: World
) -> None:
    host = await page(world.editor, world.general, "Dashboard")
    target = await page(world.editor, world.general, "Handbook")
    async with connect(await token(api, world.editor)) as client:
        note = await ok(client, "create_note", project_id=world.general, title="Memo", text="Notes")
        page_uri = f"syna://page/{target['id']}"
        memory_uri = note.data["item"]["uri"]
        await ok(
            client,
            "update_page",
            id=host["id"],
            mode="append",
            markdown=f"**[Handbook]({page_uri})** and ***[Memo]({memory_uri})***\n\n"
            f"[~~`first`~~ then plain]({page_uri})",
        )
        read = await ok(client, "get_page", id=host["id"])
    assert read.data["markdown"] == (
        f"**[Handbook]({page_uri})** and ***[Memo]({memory_uri})***\n\n~~[`Handbook`]({page_uri})~~"
    )
    assert [mention["id"] for mention in read.data["mentions"]] == [target["id"]]
    assert [citation["uri"] for citation in read.data["citations"]] == [memory_uri]


async def test_replacing_a_table_keeps_a_restricted_code_reference_private(
    api: Api, world: World
) -> None:
    target = await page(world.owner, world.general, "Legal | Personnel", level_rank=20)
    uri = f"syna://page/{target['id']}"
    async with connect(await token(api, world.owner)) as client:
        host = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Directory",
            level_rank=0,
            markdown=f"| Team | Status |\n|---|---|\n| [`team`]({uri}) | Active |",
        )
        host_id = host.data["page"]["id"]
        read = await ok(client, "get_page", id=host_id)
        await ok(
            client,
            "update_page",
            id=host_id,
            mode="replace",
            markdown=read.data["markdown"],
            base_version=read.data["page"]["version"],
        )
        again = await ok(client, "get_page", id=host_id)
        assert f"[`Legal \\| Personnel`]({uri}) | Active |" in again.data["markdown"]
        assert [m["id"] for m in again.data["mentions"]] == [target["id"]]

    async with connect(await token(api, world.viewer, read_only=True)) as reader:
        low = await ok(reader, "get_page", id=host_id)
    cells = low.data["markdown"].splitlines()[-1].split("|")[1:-1]
    assert [cell.strip() for cell in cells] == ["", "Active"]
    assert low.data["mentions"] == []
    for restricted in ("Legal", "Personnel", target["id"]):
        assert restricted not in low.dump()


async def test_adjacent_marked_links_keep_each_reference_and_its_formatting(
    api: Api, world: World
) -> None:
    target = await page(world.editor, world.general, "Handbook")
    uri = f"syna://page/{target['id']}"
    async with connect(await token(api, world.editor)) as client:
        note = await ok(client, "create_note", project_id=world.general, title="Memo", text="Notes")
        memory = note.data["item"]["uri"]
        host = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Links",
            markdown=f"pre[**first** run]({uri})[*second*]({uri})[*third*]({uri})post"
            f"\n\npre[***note***]({memory})post\n\n\\![**note**]({memory})post",
        )
        host_id = host.data["page"]["id"]
        read = await ok(client, "get_page", id=host_id)
        await ok(
            client,
            "update_page",
            id=host_id,
            markdown=read.data["markdown"],
            base_version=read.data["page"]["version"],
        )

    stored = (await world.editor.client.get(f"/pages/{host_id}/content")).json()["content"]
    paragraphs = [c["content"][0]["content"] for c in stored["content"][0]["content"]]
    for nodes, prefix, kind, expected in (
        (paragraphs[0], "pre", "pageMention", [["bold"], ["italic"], ["italic"]]),
        (paragraphs[1], "pre", "memoryCitation", [["bold", "italic"]]),
        (paragraphs[2], "!", "memoryCitation", [["bold"]]),
    ):
        assert nodes[0] == {"type": "text", "text": prefix}
        assert nodes[-1] == {"type": "text", "text": "post"}
        assert [n["type"] for n in nodes[1:-1]] == [kind] * len(expected)
        assert [[m["type"] for m in n["marks"]] for n in nodes[1:-1]] == expected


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


# --- Covers -------------------------------------------------------------------


async def test_a_cover_is_set_read_and_removed(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    page_id = handbook["id"]
    async with connect(await token(api, world.editor)) as client:
        picked = await ok(client, "set_page_cover", id=page_id, token="pine")
        read = await ok(client, "get_page", id=page_id)
        refused = await call(client, "set_page_cover", id=page_id, offset=10)
        removed = await ok(client, "set_page_cover", id=page_id)
        cleared = await ok(client, "get_page", id=page_id)

    assert (
        picked.data["page"]["cover"]
        == read.data["page"]["cover"]
        == {
            "kind": "token",
            "token": "pine",
            "attachment_id": None,
            "offset": 50,
        }
    )
    assert "Cover: pine" in read.text
    assert refused.error["code"] == "request.conflict"
    assert removed.data["page"]["cover"] is cleared.data["page"]["cover"] is None
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_id"]) for e in events] == [
        ("set_page_cover", page_id),
        ("set_page_cover", page_id),
    ]


async def _uploaded(client, page_id: str, data: bytes = PNG, **fields) -> str:
    upload = {
        "content_base64": base64.b64encode(data).decode(),
        "filename": "cover.png",
        "mime_type": "image/png",
        **fields,
    }
    return (await ok(client, "upload_file", page_id=page_id, **upload)).data["attachment_id"]


async def test_an_uploaded_image_becomes_the_cover_as_a_copy(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    page_id = handbook["id"]
    async with connect(await token(api, world.editor)) as client:
        source = await _uploaded(client, page_id)
        picked = await ok(client, "set_page_cover", id=page_id, attachment_id=source)
        async with SessionLocal() as session:
            # Marked as written by an agent, like the other changes of a page through MCP.
            agent = await session.scalar(
                select(Page.updated_by_agent).where(Page.id == uuid.UUID(page_id))
            )
        read = await ok(client, "get_page", id=page_id)
        removed = await ok(client, "set_page_cover", id=page_id)
    cover = picked.data["page"]["cover"]
    assert cover["kind"] == "image"
    assert cover == read.data["page"]["cover"]
    # The page owns its own copy: removing the cover leaves the uploaded file alone.
    assert cover["attachment_id"] != source
    assert removed.data["page"]["cover"] is None
    assert await attachment_status(world.editor, source) == 200
    assert await attachment_status(world.editor, cover["attachment_id"]) == 404
    assert agent is not None
    assert agent["agent"] == "mcp"
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [e["metadata"]["tool"] for e in events].count("set_page_cover") == 2


async def test_an_image_cover_stays_within_the_project_and_level_of_the_page(
    api: Api, world: World
) -> None:
    public = await page(world.editor, world.general, "Public", level_rank=0)
    internal = await page(world.editor, world.general, "Internal", level_rank=10)
    elsewhere = await page(world.owner, world.secret, "Elsewhere", level_rank=0)
    async with connect(await token(api, world.owner)) as client:
        secret_image = await _uploaded(client, elsewhere["id"])
        higher = await _uploaded(client, internal["id"])
        text = await _uploaded(client, public["id"], b"plain text", mime_type="text/plain")
        other_project = await call(
            client, "set_page_cover", id=public["id"], attachment_id=secret_image
        )
        above = await call(client, "set_page_cover", id=public["id"], attachment_id=higher)
        not_image = await call(client, "set_page_cover", id=public["id"], attachment_id=text)
        both = await call(
            client, "set_page_cover", id=public["id"], attachment_id=higher, token="pine"
        )
        # The same level or a lower one is fine.
        lower = await ok(client, "set_page_cover", id=internal["id"], attachment_id=higher)
    assert other_project.error["code"] == "page.cover_other_project"
    assert above.error["code"] == "page.cover_above_level"
    assert not_image.error["code"] == "page.cover_not_image"
    assert both.error["code"] == "request.invalid"
    assert lower.data["page"]["cover"]["kind"] == "image"
    # A token that cannot read the image does not learn it exists.
    async with connect(await token(api, world.owner, max_level_rank=0)) as client:
        hidden = await call(client, "set_page_cover", id=public["id"], attachment_id=higher)
    assert hidden.error["code"] == "attachment.not_found"


async def test_an_image_cover_is_checked_while_the_page_and_the_image_are_locked(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project and level checks of the image hold until its copy is the cover: a move
    or a level change of the page or of the image waits for the write."""
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    probed: list[str] = []
    set_cover_image = pages_service.set_cover_image

    async def probe(table, row_id: str) -> str:
        async with SessionLocal() as session:
            try:
                await session.execute(
                    select(table.id)
                    .where(table.id == uuid.UUID(row_id))
                    .with_for_update(nowait=True)
                )
                return "free"
            except OperationalError:
                return "locked"
            finally:
                await session.rollback()

    async def probing(session, found, upload, **fields):
        probed.append(await probe(Attachment, source))
        probed.append(await probe(Project, world.general))
        return await set_cover_image(session, found, upload, **fields)

    async with connect(await token(api, world.editor)) as client:
        source = await _uploaded(client, handbook["id"])
        monkeypatch.setattr(pages_service, "set_cover_image", probing)
        await ok(client, "set_page_cover", id=handbook["id"], attachment_id=source)
    assert probed == ["locked", "locked"]


async def test_an_image_cover_is_downloaded_from_a_public_url(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    asked: list[str] = []

    async def download(url: str, limit: int) -> UploadFile:
        asked.append(url)
        return UploadFile(
            io.BytesIO(PNG),
            size=len(PNG),
            filename="photo.png",
            headers=Headers({"content-type": "image/png"}),
        )

    monkeypatch.setattr(pages_tools.files, "_download", download)
    async with connect(await token(api, world.editor)) as client:
        picked = await ok(
            client, "set_page_cover", id=handbook["id"], image_url="https://example.com/a.png"
        )
    assert asked == ["https://example.com/a.png"]
    assert picked.data["page"]["cover"]["kind"] == "image"


async def test_an_image_cover_moves_without_replacing_the_image(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    page_id = handbook["id"]
    cover = (await set_image(world.editor, page_id))["cover"]
    async with connect(await token(api, world.editor)) as client:
        for offset in (0, 100):
            moved = await ok(client, "set_page_cover", id=page_id, offset=offset)
            read = await ok(client, "get_page", id=page_id)
            assert (
                moved.data["page"]["cover"]
                == read.data["page"]["cover"]
                == {
                    **cover,
                    "offset": offset,
                }
            )
            assert f"Cover: image {cover['attachment_id']} at {offset}%" in read.text


async def test_a_trashed_image_cover_is_not_named(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    page_id = handbook["id"]
    cover = (await set_image(world.editor, page_id))["cover"]
    async with connect(await token(api, world.editor)) as client:
        shown = await ok(client, "get_page", id=page_id)
        assert shown.data["page"]["cover"]["attachment_id"] == cover["attachment_id"]
        trashed = await world.editor.client.delete(f"/attachments/{cover['attachment_id']}")
        assert trashed.status_code == 204, trashed.text
        hidden = await ok(client, "get_page", id=page_id)
    assert hidden.data["page"]["cover"] is None
    assert cover["attachment_id"] not in hidden.text
    assert "Cover:" not in hidden.text


async def test_a_trashed_image_cover_is_not_named_in_mentions_or_after_a_move(
    api: Api, world: World
) -> None:
    covered = await page(world.editor, world.general, "Covered", level_rank=0)
    other = await page(world.editor, world.general, "Other", level_rank=0)
    cover = (await set_image(world.editor, covered["id"]))["cover"]
    link = f"[Covered](syna://page/{covered['id']})"
    async with connect(await token(api, world.editor)) as client:
        await ok(client, "update_page", id=other["id"], markdown=f"See {link}", base_version=0)
        shown = await ok(client, "get_page", id=other["id"])
        assert shown.data["mentions"][0]["cover"]["attachment_id"] == cover["attachment_id"]
        trashed = await world.editor.client.delete(f"/attachments/{cover['attachment_id']}")
        assert trashed.status_code == 204, trashed.text
        hidden = await ok(client, "get_page", id=other["id"])
        moved = await ok(client, "set_page_cover", id=covered["id"], offset=10)
    assert hidden.data["mentions"][0]["id"] == covered["id"]
    assert hidden.data["mentions"][0]["cover"] is None
    assert moved.data["page"]["cover"] is None
    assert cover["attachment_id"] not in hidden.text + moved.text


class _Upload:
    def __init__(self, data: bytes) -> None:
        self.data = data

    async def read(self, size: int = -1) -> bytes:
        data, self.data = self.data, b""
        return data


async def test_a_clear_that_read_the_old_cover_removes_the_image_uploaded_meanwhile(
    api: Api, world: World
) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    page_id = uuid.UUID(handbook["id"])
    await set_image(world.editor, handbook["id"])
    principal = world.editor.principal
    async with SessionLocal() as clearing, SessionLocal() as uploading:
        # The clear has read the old cover when the upload takes the page.
        stale = await pages_service.get_page(
            clearing, principal, page_id, Role.EDITOR, in_trash=False
        )
        fresh = await pages_service.get_page(
            uploading, principal, page_id, Role.EDITOR, in_trash=False
        )
        await pages_service.set_cover_image(
            uploading, fresh, _Upload(PNG), file_name="new.png", content_type="image/png"
        )
        clear = asyncio.create_task(pages_service.update_page(clearing, stale, {"cover": None}))
        await wait_for_waiters(1)
        assert not clear.done()
        await uploading.commit()
        await asyncio.wait_for(clear, 10)
        await clearing.commit()

    current = (await world.editor.client.get(f"/pages/{page_id}")).json()["cover"]
    readable = (await world.editor.client.get(f"/projects/{world.general}/attachments")).json()
    assert current is None
    assert readable == []


async def test_invalid_cover_arguments_are_refused(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        for args in (
            {"token": "neon"},
            {"token": "pine", "offset": 0},
            {"offset": -1},
            {"offset": 101},
        ):
            refused = await call(client, "set_page_cover", id=handbook["id"], **args)
            assert refused.error["code"] == "request.invalid"


# --- Moving -------------------------------------------------------------------


async def titles(actor: Actor, url: str) -> list[str]:
    response = await actor.client.get(url)
    assert response.status_code == 200, response.text
    return [node["title"] for node in response.json()]


async def test_pages_are_moved_reordered_and_audited(api: Api, world: World) -> None:
    a, b, c = [await page(world.editor, world.general, title, level_rank=0) for title in "ABC"]
    roots = f"/projects/{world.general}/pages"
    async with connect(await token(api, world.editor)) as client:
        first = await ok(client, "move_page", id=c["id"], before_id=a["id"])
        listed = await ok(client, "list_pages", project_id=world.general)
        await ok(client, "move_page", id=c["id"])
        under = await ok(client, "move_page", id=a["id"], parent_id=b["id"])
        children = await ok(client, "list_pages", parent_id=b["id"])
        not_a_sibling = await call(client, "move_page", id=c["id"], before_id=a["id"])
        inside = await call(client, "move_page", id=b["id"], parent_id=a["id"])
        itself = await call(client, "move_page", id=b["id"], parent_id=b["id"])
    assert first.data["page"]["parent_id"] is None
    assert [(n["title"], n["order"]) for n in listed.data["pages"]] == [
        ("C", 0),
        ("A", 1),
        ("B", 2),
    ]
    assert await titles(world.editor, roots) == ["B", "C"]
    assert under.data["page"]["parent_id"] == b["id"]
    assert [n["title"] for n in children.data["pages"]] == ["A"]
    assert not_a_sibling.error["code"] == inside.error["code"] == itself.error["code"]
    assert not_a_sibling.error["code"] == "request.conflict"
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_id"]) for e in reversed(events)] == [
        ("move_page", c["id"]),
        ("move_page", c["id"]),
        ("move_page", a["id"]),
    ]
    assert all(e["metadata"]["token_id"] for e in events)
    # Titles are content: never in the audit metadata.
    assert not {"A", "B", "C"} & {str(v) for e in events for v in e["metadata"].values()}


async def test_a_page_moved_under_a_more_confidential_one_takes_its_level(
    api: Api, world: World
) -> None:
    notes = await page(world.owner, world.general, "Notes", level_rank=0)
    vault = await page(world.owner, world.general, "Vault", level_rank=20)
    async with connect(await token(api, world.owner)) as client:
        moved = await ok(client, "move_page", id=notes["id"], parent_id=vault["id"])
    assert moved.data["page"]["level"]["rank"] == 20
    assert (await world.owner.client.get(f"/pages/{notes['id']}")).json()["level_rank"] == 20


async def test_a_row_stays_in_its_database(api: Api, world: World) -> None:
    from .database_support import create_database, create_row

    database = await create_database(world.owner, world.general, "Pumps", level_rank=0)
    row = await create_row(world.owner, database, "Pump A")
    async with connect(await token(api, world.owner)) as client:
        refused = await call(client, "move_page", id=row["id"])
    assert refused.error["code"] == "request.conflict"


async def test_a_move_to_another_project_follows_the_api(api: Api, world: World) -> None:
    lab = await api.create_project(world.owner, world.acme, "Lab")
    idea = await page(world.owner, world.general, "Idea", level_rank=10)
    detail = await page(world.owner, world.general, "Detail", level_rank=10, parent_id=idea["id"])
    async with connect(await token(api, world.owner)) as client:
        moved = await ok(client, "move_page", id=idea["id"], project_id=lab["id"])
        elsewhere = await call(client, "move_page", id=idea["id"], project_id=world.other_general)
    assert moved.data["page"]["project"]["id"] == lab["id"]
    assert (await world.owner.client.get(f"/pages/{detail['id']}")).json()["project_id"] == lab[
        "id"
    ]
    assert elsewhere.error["code"] == "request.conflict"
    assert "another workspace" in elsewhere.error["message"]


async def test_a_move_that_widens_the_audience_is_left_to_a_person(api: Api, world: World) -> None:
    root = await page(world.owner, world.secret, "Plans", level_rank=10)
    await page(world.owner, world.secret, "Numbers", parent_id=root["id"], level_rank=20)
    rest, created = await api.token(world.owner)
    into_general = {"project_id": world.general, "parent_id": None}
    by_api = await rest.post(f"/pages/{root['id']}/move", json=into_general)
    confirmed = await rest.post(
        f"/pages/{root['id']}/move", json={**into_general, "confirm_widening": True}
    )
    async with connect(created["token"]) as client:
        refused = await call(client, "move_page", id=root["id"], project_id=world.general)
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        # Moving to a project with fewer readers widens nothing.
        general_root = await page(world.owner, world.general, "Open", level_rank=10)
        narrowed = await ok(client, "move_page", id=general_root["id"], project_id=world.secret)
    assert by_api.status_code == 409
    assert confirmed.json()["code"] == "auth.session_required"
    assert refused.error["code"] == by_api.json()["code"]
    assert refused.error["code"] == "page.widening_confirmation_required"
    assert refused.error["params"]["move_change"] == by_api.json()["params"]["move_change"]
    assert refused.error["params"]["move_change"]["widening"] is True
    assert narrowed.data["page"]["project"]["id"] == world.secret
    # Nothing that changes who reads a page is offered.
    assert "confirm_widening" not in tools["move_page"].input_schema["properties"]
    assert "dry_run" not in tools["move_page"].input_schema["properties"]
    assert (await world.owner.client.get(f"/pages/{root['id']}")).json()["project_id"] == (
        world.secret
    )


# --- Duplicating --------------------------------------------------------------


async def test_a_page_is_duplicated_with_its_sub_pages_and_audited(api: Api, world: World) -> None:
    root = await page(world.editor, world.general, "Handbook", level_rank=0)
    await page(world.editor, world.general, "Intro", parent_id=root["id"], level_rank=0)
    sketch = await board(world.editor, world.general, "Sketch", parent_page_id=root["id"])
    async with connect(await token(api, world.editor)) as client:
        alone = await ok(client, "duplicate_page", id=root["id"])
        full = await ok(client, "duplicate_page", id=root["id"], include_subpages=True)
        copy = full.data["page"]
        read = await ok(client, "get_page", id=copy["id"])
        children = await ok(client, "list_pages", parent_id=copy["id"])
    assert alone.data["page"]["title"] == "Copy of Handbook"
    assert (alone.data["copied_pages"], alone.data["skipped"]) == (1, [])
    assert (copy["title"], copy["parent_id"], copy["level"]["rank"]) == (
        "Copy of Handbook",
        None,
        0,
    )
    assert (full.data["copied_pages"], full.data["copied_rows"]) == (2, 0)
    assert full.data["skipped"] == [
        {"id": sketch["id"], "kind": "whiteboard", "reason": "whiteboard", "uri": None}
    ]
    assert "1 left out" in full.text
    assert f"- whiteboard {sketch['id']}: whiteboard" in full.text
    assert read.data["page"]["title"] == "Copy of Handbook"
    assert [n["title"] for n in children.data["pages"]] == ["Intro"]
    assert await titles(world.editor, f"/projects/{world.general}/pages") == [
        "Handbook",
        "Copy of Handbook",
        "Copy of Handbook",
    ]
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["metadata"]["source_id"]) for e in reversed(events)] == [
        ("duplicate_page", root["id"]),
        ("duplicate_page", root["id"]),
    ]
    assert [e["target_id"] for e in reversed(events)] == [alone.data["page"]["id"], copy["id"]]
    assert all(e["metadata"]["token_id"] for e in events)


async def test_a_page_the_token_cannot_open_is_not_duplicated(api: Api, world: World) -> None:
    root = await page(world.owner, world.general, "Handbook", level_rank=0)
    await page(world.owner, world.general, "Board only", parent_id=root["id"], level_rank=30)
    async with connect(await token(api, world.editor)) as client:
        copied = await ok(client, "duplicate_page", id=root["id"], include_subpages=True)
        missing = await call(client, "duplicate_page", id=str(uuid.uuid4()))
    assert missing.error["code"] == "page.not_found"
    assert "Board only" not in copied.dump()
    assert await titles(world.owner, f"/projects/{world.general}/pages") == [
        "Handbook",
        "Copy of Handbook",
    ]


async def test_pages_are_trashed_listed_and_restored(api: Api, world: World) -> None:
    team = await page(world.editor, world.general, "Team", level_rank=0)
    child = await page(world.editor, world.general, "Child", level_rank=0, parent_id=team["id"])
    other = await page(world.editor, world.general, "Other", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        trashed = await ok(client, "trash_page", id=team["id"])
        listed = await ok(client, "list_trash", project_id=world.general)
        tree = await ok(client, "list_pages", project_id=world.general)
        not_twice = await call(client, "trash_page", id=team["id"])
        restored = await ok(client, "restore_page", id=team["id"])
        not_in_trash = await call(client, "restore_page", id=team["id"])
        again = await ok(client, "list_trash", project_id=world.general)
    assert trashed.data["trashed_pages"] == 2
    assert trashed.data["in_trash"] is True
    # One entry per subtree trashed together, with when it goes for good.
    assert [(p["id"], p["title"]) for p in listed.data["pages"]] == [(team["id"], "Team")]
    assert listed.data["pages"][0]["purge_at"] > listed.data["pages"][0]["trashed_at"]
    assert [p["id"] for p in tree.data["pages"]] == [other["id"]]
    assert not_twice.error["code"] == not_in_trash.error["code"] == "request.conflict"
    assert restored.data["restored_pages"] == 2
    assert again.data["pages"] == []
    for sample in (team, child):
        stored = (await world.editor.client.get(f"/pages/{sample['id']}")).json()
        assert stored["trashed_at"] is None
    by_api = await world.editor.client.get(f"/projects/{world.general}/trash")
    assert by_api.json() == []
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_id"]) for e in reversed(events)] == [
        ("trash_page", team["id"]),
        ("restore_page", team["id"]),
    ]
    # The sub-pages taken along are named, so that the entry is listed only to who reads them.
    assert [e["metadata"]["page_ids"] for e in events] == [[child["id"]], [child["id"]]]


async def test_the_trash_lists_what_the_api_lists(api: Api, world: World) -> None:
    open_page = await page(world.owner, world.general, "Lunch", level_rank=0)
    inner = await page(world.owner, world.general, "Roadmap", level_rank=10)
    vault = await page(world.owner, world.general, "Merger", level_rank=20)
    for sample in (open_page, inner, vault):
        assert (await world.owner.client.delete(f"/pages/{sample['id']}")).status_code == 204
    rest, _ = await api.token(world.editor)
    by_api = (await rest.get(f"/projects/{world.general}/trash")).json()
    async with connect(await token(api, world.editor)) as client:
        listed = await ok(client, "list_trash", project_id=world.general)
        paged = await ok(client, "list_trash", project_id=world.general, limit=1)
        rest_of = await ok(
            client,
            "list_trash",
            project_id=world.general,
            limit=1,
            offset=paged.data["next_offset"],
        )
    async with connect(await token(api, world.editor, max_level_rank=0)) as client:
        capped = await ok(client, "list_trash", project_id=world.general)
    assert [p["id"] for p in listed.data["pages"]] == [p["id"] for p in by_api]
    assert {p["title"] for p in listed.data["pages"]} == {"Lunch", "Roadmap"}
    assert "Merger" not in listed.dump()
    assert [p["title"] for p in capped.data["pages"]] == ["Lunch"]
    assert (len(paged.data["pages"]), paged.data["next_offset"]) == (1, 1)
    assert rest_of.data["pages"][0]["id"] != paged.data["pages"][0]["id"]


async def test_the_trash_needs_the_editor_role_and_a_reachable_project(
    api: Api, world: World
) -> None:
    rest, created = await api.token(world.viewer)
    refused_by_api = await rest.get(f"/projects/{world.general}/trash")
    missing = str(uuid.uuid4())
    async with connect(created["token"]) as client:
        refused = await call(client, "list_trash", project_id=world.general)
    async with connect(await token(api, world.editor)) as client:
        hidden = await call(client, "list_trash", project_id=world.secret)
        absent = await call(client, "list_trash", project_id=missing)
    async with connect(await token(api, world.owner, project_ids=[world.secret])) as client:
        outside = await call(client, "list_trash", project_id=world.general)
        inside = await ok(client, "list_trash", project_id=world.secret)
    assert refused_by_api.status_code == 403
    assert refused.error["code"] == refused_by_api.json()["code"] == "permission.role_required"
    assert hidden.error == absent.error == outside.error
    assert inside.data["pages"] == []


async def test_a_subtree_with_pages_beyond_the_caller_stays_out_of_the_trash(
    api: Api, world: World
) -> None:
    team = await page(world.owner, world.general, "Team", level_rank=0)
    hidden = await page(world.owner, world.general, "Layoffs", level_rank=30, parent_id=team["id"])
    async with connect(await token(api, world.editor)) as client:
        result = await ok(client, "trash_page", id=team["id"])
    assert hidden["id"] not in result.dump()
    stored = (await world.owner.client.get(f"/pages/{hidden['id']}")).json()
    assert stored["trashed_at"] is None
    assert stored["parent_id"] is None


async def test_a_child_of_a_trashed_page_is_restored_at_the_root(api: Api, world: World) -> None:
    team = await page(world.editor, world.general, "Team", level_rank=0)
    child = await page(world.editor, world.general, "Child", level_rank=0, parent_id=team["id"])
    async with connect(await token(api, world.editor)) as client:
        await ok(client, "trash_page", id=child["id"])
        await ok(client, "trash_page", id=team["id"])
        restored = await ok(client, "restore_page", id=child["id"])
    assert restored.data["page"]["parent_id"] is None
    assert (await world.editor.client.get(f"/pages/{team['id']}")).json()["trashed_at"]


async def test_purge_requires_a_write_token(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        refused = await call(client, "purge_page", id=str(uuid.uuid4()))
    assert not names & {"purge_page", "purge_rows"}
    assert refused.error["code"] == "tool.not_found"


# --- Backlinks ----------------------------------------------------------------


async def linking(
    api: Api, db: AsyncSession, world: World, target: dict, title: str, level: int
) -> dict:
    """A page of General at a level that links to the target, written through MCP."""
    async with connect(await token(api, world.owner)) as client:
        created = await ok(
            client,
            "create_page",
            project_id=world.general,
            title=title,
            level_rank=level,
            markdown=f"See [the spec](syna://page/{target['id']}).",
        )
    await mirror.sync_page(db, uuid.UUID(created.data["page"]["id"]))
    await db.commit()
    return created.data["page"]


async def test_backlinks_are_what_the_reader_can_open(
    api: Api, world: World, db: AsyncSession
) -> None:
    spec = await page(world.owner, world.general, "Spec", level_rank=0)
    open_link = await linking(api, db, world, spec, "Open linker", 0)
    await linking(api, db, world, spec, "Internal linker", 10)
    await linking(api, db, world, spec, "Vault linker", 20)
    shown = await board(world.owner, world.general, "Overview", level_rank=0)
    await draw(world.owner, shown, card("page", spec["id"]))
    readers = {
        "owner": await token(api, world.owner),
        "editor": await token(api, world.editor),
        "viewer": await token(api, world.viewer, read_only=True),
        "capped": await token(api, world.owner, max_level_rank=0),
    }
    found = {}
    for name, secret in readers.items():
        async with connect(secret) as client:
            found[name] = await ok(client, "get_backlinks", id=spec["id"])
    by_api = {}
    for name, actor in (("owner", world.owner), ("editor", world.editor), ("viewer", world.viewer)):
        by_api[name] = (await actor.client.get(f"/pages/{spec['id']}/backlinks")).json()
    for name in ("owner", "editor", "viewer"):
        assert [b["id"] for b in found[name].data["backlinks"]] == [b["id"] for b in by_api[name]]
    titles_of = {name: {b["title"] for b in r.data["backlinks"]} for name, r in found.items()}
    assert titles_of["owner"] == {"Open linker", "Internal linker", "Vault linker", "Overview"}
    assert titles_of["editor"] == {"Open linker", "Internal linker", "Overview"}
    assert titles_of["viewer"] == titles_of["capped"] == {"Open linker", "Overview"}
    # What the reader cannot open leaves no trace: no title and no count.
    for name in ("editor", "viewer", "capped"):
        assert "Vault" not in found[name].dump()
    assert "Internal" not in found["viewer"].dump()
    kinds = {b["title"]: b["kind"] for b in found["owner"].data["backlinks"]}
    assert kinds["Overview"] == "whiteboard"
    assert kinds["Open linker"] == "doc"
    assert [b["id"] for b in found["viewer"].data["backlinks"] if b["kind"] == "doc"] == [
        open_link["id"]
    ]


async def test_a_page_in_the_trash_has_no_backlinks_to_read(api: Api, world: World) -> None:
    spec = await page(world.owner, world.general, "Spec", level_rank=0)
    assert (await world.owner.client.delete(f"/pages/{spec['id']}")).status_code == 204
    async with connect(await token(api, world.owner)) as client:
        refused = await call(client, "get_backlinks", id=spec["id"])
    assert refused.error["code"] == "request.conflict"


# --- History ------------------------------------------------------------------


async def kept(actor: Actor, sample: dict, label: str | None = None) -> dict:
    response = await actor.client.post(f"/pages/{sample['id']}/revisions", json={"label": label})
    assert response.status_code == 201, response.text
    return response.json()


async def test_the_history_of_a_page_is_listed_and_read(api: Api, world: World) -> None:
    spec = await page(world.editor, world.general, "Spec", level_rank=0)
    await write(world.editor, spec, "Version one")
    approved = await kept(world.editor, spec, "Approved")
    await write(world.admin, spec, "Version two, by someone else")
    rest, _ = await api.token(world.viewer)
    by_api = (await rest.get(f"/pages/{spec['id']}/revisions")).json()
    detail = (await rest.get(f"/pages/{spec['id']}/revisions/{approved['id']}")).json()
    # Reading is open to a viewer and to a read-only token.
    async with connect(await token(api, world.viewer, read_only=True)) as client:
        listed = await ok(client, "list_page_revisions", id=spec["id"])
        read = await ok(client, "get_page_revision", id=spec["id"], revision_id=approved["id"])
        current = await ok(client, "get_page", id=spec["id"])
    assert [r["id"] for r in listed.data["revisions"]] == [r["id"] for r in by_api]
    manual = next(r for r in listed.data["revisions"] if r["id"] == approved["id"])
    assert (manual["kind"], manual["label"], manual["title"]) == ("manual", "Approved", "Spec")
    assert manual["created_by"] == {"id": str(world.editor.id), "name": "Editor"}
    assert read.data["markdown"] == detail["text"] == "Version one"
    assert read.data["revision"]["id"] == approved["id"]
    assert "Version one" in read.text
    assert "Version two" in current.data["markdown"]
    # Nothing is stored or audited by reading.
    assert await api.audit(world.owner, world.acme, action="mcp.write") == []


async def test_a_revision_omits_references_the_reader_cannot_open(api: Api, world: World) -> None:
    hidden = await page(world.owner, world.general, "Merger plans", level_rank=30)
    async with connect(await token(api, world.owner)) as client:
        spec = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Spec",
            level_rank=0,
            markdown=f"See [Merger plans](syna://page/{hidden['id']}) for details.",
        )
    page_id = spec.data["page"]["id"]
    async with connect(await token(api, world.editor)) as client:
        listed = await ok(client, "list_page_revisions", id=page_id)
        revision_id = listed.data["revisions"][0]["id"]
        read = await ok(client, "get_page_revision", id=page_id, revision_id=revision_id)
    assert "agent" in listed.data["revisions"][0]["label"]
    assert read.data["mentions"] == []
    assert hidden["id"] not in read.dump()
    assert "Merger" not in read.dump()


async def test_a_revision_is_read_at_the_level_it_was_kept_at(api: Api, world: World) -> None:
    merger = await page(world.owner, world.general, "Merger", level_rank=30)
    await write(world.owner, merger, "Target: Initech at 40M")
    secret = await kept(world.owner, merger)
    await write(world.owner, merger, "Nothing to see")
    lowered = await world.owner.client.put(
        f"/pages/{merger['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200
    public = await kept(world.owner, merger)
    capped = await token(api, world.owner, max_level_rank=0)
    async with connect(await token(api, world.viewer)) as client:
        viewer_list = await ok(client, "list_page_revisions", id=merger["id"])
        viewer_secret = await call(
            client, "get_page_revision", id=merger["id"], revision_id=secret["id"]
        )
        missing = await call(
            client, "get_page_revision", id=merger["id"], revision_id=str(uuid.uuid4())
        )
    async with connect(capped) as client:
        capped_list = await ok(client, "list_page_revisions", id=merger["id"])
        capped_secret = await call(
            client, "get_page_revision", id=merger["id"], revision_id=secret["id"]
        )
    async with connect(await token(api, world.owner)) as client:
        owner_list = await ok(client, "list_page_revisions", id=merger["id"])
    for listed in (viewer_list, capped_list):
        assert [r["id"] for r in listed.data["revisions"]] == [public["id"]]
        assert "Initech" not in listed.dump()
    assert len(owner_list.data["revisions"]) == 2
    assert viewer_secret.error == capped_secret.error == missing.error
    assert missing.error["code"] == "page.not_found"
    assert "Initech" not in viewer_secret.dump()


async def test_a_revision_belongs_to_its_page_and_cannot_be_restored(
    api: Api, world: World
) -> None:
    spec = await page(world.owner, world.general, "Open", level_rank=0)
    other = await page(world.owner, world.general, "Other", level_rank=0)
    await write(world.owner, spec, "Text")
    revision = await kept(world.owner, spec)
    async with connect(await token(api, world.owner)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        elsewhere = await call(
            client, "get_page_revision", id=other["id"], revision_id=revision["id"]
        )
        restore = await call(
            client, "restore_page_revision", id=spec["id"], revision_id=revision["id"]
        )
    assert not any("restore" in name and "revision" in name for name in names)
    assert elsewhere.error["code"] == "page.not_found"
    assert restore.error["code"] == "tool.not_found"


READS = {
    "get_backlinks": lambda page_id: {"id": page_id},
    "list_page_revisions": lambda page_id: {"id": page_id},
    "get_page_revision": lambda page_id: {"id": page_id, "revision_id": str(uuid.uuid4())},
}


@pytest.mark.parametrize("name", sorted(READS))
async def test_what_is_out_of_reach_cannot_be_read(api: Api, world: World, name: str) -> None:
    """A page of a project the token is not limited to, one above its level cap, one nobody
    reaches and one that does not exist answer alike."""
    internal = await page(world.owner, world.general, "Roadmap", level_rank=10)
    secret = await page(world.owner, world.secret, "Payroll", level_rank=0)
    arguments = READS[name]
    async with connect(await token(api, world.editor)) as client:
        baseline = (await call(client, name, **arguments(str(uuid.uuid4())))).error
        hidden = await call(client, name, **arguments(secret["id"]))
    async with connect(await token(api, world.editor, max_level_rank=0)) as client:
        above_cap = await call(client, name, **arguments(internal["id"]))
    async with connect(await token(api, world.owner, project_ids=[world.secret])) as client:
        outside = await call(client, name, **arguments(internal["id"]))
    assert baseline["code"] == "page.not_found"
    assert hidden.error == above_cap.error == outside.error == baseline


# --- Scope --------------------------------------------------------------------

# Each write tool: its arguments for a page, and the request of the API that does the same.
WRITES = {
    "set_page_icon": (
        lambda page_id: {"id": page_id, "icon": "📄"},
        "patch",
        "/pages/{}",
        {"icon": "📄"},
    ),
    "set_page_cover": (
        lambda page_id: {"id": page_id, "token": "pine"},
        "patch",
        "/pages/{}",
        {"cover": {"token": "pine"}},
    ),
    "move_page": (lambda page_id: {"id": page_id}, "post", "/pages/{}/move", {"parent_id": None}),
    "duplicate_page": (lambda page_id: {"id": page_id}, "post", "/pages/{}/duplicate", {}),
    "trash_page": (lambda page_id: {"id": page_id}, "delete", "/pages/{}", None),
    "restore_page": (lambda page_id: {"id": page_id}, "post", "/pages/{}/restore", None),
}


async def scope_pages(world: World, name: str) -> tuple[dict, dict]:
    """A page of General at level 10 and one of Secret at level 0, in the state the tool needs."""
    internal = await page(world.owner, world.general, "Roadmap", level_rank=10)
    secret = await page(world.owner, world.secret, "Payroll", level_rank=0)
    if name == "restore_page":
        for sample in (internal, secret):
            assert (await world.owner.client.delete(f"/pages/{sample['id']}")).status_code == 204
    return internal, secret


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_what_is_out_of_reach_cannot_be_changed(api: Api, world: World, name: str) -> None:
    """A page of a project the token is not limited to, one above its level cap, one of a
    project nobody reaches and one that does not exist all answer alike."""
    internal, secret = await scope_pages(world, name)
    arguments = WRITES[name][0]
    capped = await token(api, world.editor, max_level_rank=0)
    limited = await token(api, world.owner, project_ids=[world.secret])
    async with connect(await token(api, world.editor)) as client:
        baseline = (await call(client, name, **arguments(str(uuid.uuid4())))).error
        hidden = await call(client, name, **arguments(secret["id"]))
    async with connect(capped) as client:
        above_cap = await call(client, name, **arguments(internal["id"]))
    async with connect(limited) as client:
        outside = await call(client, name, **arguments(internal["id"]))
        inside = await call(client, name, **arguments(secret["id"]))
    assert baseline["code"] == "page.not_found"
    assert hidden.error == above_cap.error == outside.error == baseline
    assert not inside.is_error, inside.text


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_a_viewer_is_refused_like_the_api_refuses_them(
    api: Api, world: World, name: str
) -> None:
    arguments, method, path, body = WRITES[name]
    rest, created = await api.token(world.viewer)
    sample = await page(world.owner, world.general, "Open", level_rank=0)
    if name == "restore_page":
        assert (await world.owner.client.delete(f"/pages/{sample['id']}")).status_code == 204
    response = await rest.request(method, path.format(sample["id"]), json=body)
    async with connect(created["token"]) as client:
        refused = await call(client, name, **arguments(sample["id"]))
    assert response.status_code == 403
    assert refused.error["code"] == response.json()["code"] == "permission.role_required"
    stored = (await world.owner.client.get(f"/pages/{sample['id']}")).json()
    assert (stored["icon"], stored["cover"], stored["parent_id"]) == (None, None, None)


# --- A token revoked while the call runs ----------------------------------------


async def test_a_token_revoked_during_a_write_changes_nothing(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every write ends with the audit entry, where the call is checked again: a token
    revoked before that rolls back what the call did, whichever tool it is."""
    parent = await page(world.owner, world.general, "Parent", level_rank=0)
    sample = await page(world.owner, world.general, "Handbook", level_rank=0)
    current: dict = {}
    audit = pages_tools._audit_write

    async def revoked_meanwhile(*args, **kwargs):
        await revoke(current["id"])
        return await audit(*args, **kwargs)

    monkeypatch.setattr(pages_tools, "_audit_write", revoked_meanwhile)
    before = {
        p["id"]: (await world.owner.client.get(f"/pages/{p['id']}")).json()
        for p in (parent, sample)
    }
    attempts = {
        "set_page_icon": {"id": sample["id"], "icon": "📄"},
        "set_page_cover": {"id": sample["id"], "token": "pine"},
        "move_page": {"id": sample["id"], "parent_id": parent["id"]},
        "duplicate_page": {"id": sample["id"], "include_subpages": True},
        "trash_page": {"id": sample["id"]},
    }
    for name, arguments in attempts.items():
        _, current = await api.token(world.editor)
        async with connect(current["token"]) as client:
            await client.list_tools()
            late = await call(client, name, **arguments)
        assert late.error["code"] == "auth.token_revoked", name
    for page_id, stored in before.items():
        assert (await world.owner.client.get(f"/pages/{page_id}")).json() == stored
    assert await api.audit(world.owner, world.acme, action="mcp.write") == []


# --- Reading several pages at once ----------------------------------------------------


async def test_several_pages_are_read_in_one_call(api: Api, world: World) -> None:
    async with connect(await token(api, world.editor)) as client:
        ids = []
        for title in ("Alpha plan", "Beta plan"):
            created = await ok(
                client,
                "create_page",
                project_id=world.general,
                title=title,
                markdown=f"Text of {title}.",
            )
            ids.append(created.data["page"]["id"])
        missing = str(uuid.uuid4())
        single = await ok(client, "get_page", id=ids[0])
        batch = await ok(client, "get_page", ids=[ids[1], missing, ids[0]])
        neither = await call(client, "get_page")
        both = await call(client, "get_page", id=ids[0], ids=ids)

    assert "pages" not in single.data
    first, gone, last = batch.data["pages"]
    assert first["page"]["title"] == "Beta plan"
    assert gone == {"id": missing, "found": False}
    assert last["page"] == single.data["page"]
    assert last["markdown"] == single.data["markdown"] == "Text of Alpha plan."
    parts = batch.text.split("\n\n---\n\n")
    assert len(parts) == 3
    assert parts[0].endswith("Text of Beta plan.")
    assert parts[1] == f"{missing}: not found"
    assert parts[2].endswith("Text of Alpha plan.")
    assert neither.error["code"] == both.error["code"] == "request.invalid"


async def test_a_long_page_is_cut_in_the_text_only(api: Api, world: World) -> None:
    markdown = "\n\n".join(f"Paragraph {number:04d} of a long page." for number in range(1000))
    async with connect(await token(api, world.editor)) as client:
        created = await ok(
            client, "create_page", project_id=world.general, title="Long", markdown=markdown
        )
        page_id = created.data["page"]["id"]
        whole = await ok(client, "get_page", id=page_id, max_chars=100_000)
        first = await ok(client, "get_page", id=page_id, max_chars=500)
        second = await ok(client, "get_page", id=page_id, max_chars=500, offset=500)
        batch = await ok(client, "get_page", ids=[page_id], max_chars=500)
        default = await ok(client, "get_page", id=page_id)
        resource = await client.read_resource(f"syna://page/{page_id}")

    assert first.data["markdown"] == whole.data["markdown"] == markdown
    assert first.data["truncated"] is True
    assert first.data["next_offset"] == 500
    assert "(truncated: chars 0-500 of " in first.text
    assert f"call again with offset=500 fingerprint={first.data['fingerprint']})" in first.text
    assert "Read the whole page before you replace it" in first.text
    assert second.data["next_offset"] == 1000
    assert "(truncated: chars 500-1000 of " in second.text
    assert batch.data["pages"][0]["truncated"] is True
    # One page among several is continued on its own.
    assert f"call again with id={page_id} offset=500 fingerprint=" in batch.text
    assert batch.data["pages"][0]["page"]["version"] == first.data["page"]["version"]
    # Ten thousand characters is the default.
    assert default.data["next_offset"] == 10_000
    assert "truncated" not in whole.data
    # A resource cannot ask for the rest: it carries the whole page.
    [attached] = resource.contents
    assert attached.text.endswith("Paragraph 0999 of a long page.")
    assert "(truncated" not in attached.text


async def test_a_resource_carries_a_page_longer_than_any_cut(api: Api, world: World) -> None:
    """Past the most a read returns (100,000 characters), to the last one."""
    body = "\n\n".join(f"Paragraph {number:05d} of a very long page." for number in range(4000))
    markdown = body + "\n\nSENTINEL at the very end."
    assert len(body) > 100_000
    async with connect(await token(api, world.editor), structured=False) as client:
        created = await ok(
            client, "create_page", project_id=world.general, title="Huge", markdown=markdown
        )
        page_id = re.search(r"syna://page/(\S+)", created.text)[1]
        resource = await client.read_resource(f"syna://page/{page_id}")

    [attached] = resource.contents
    assert attached.text.endswith("SENTINEL at the very end.")
    assert "Paragraph 03999 of a very long page." in attached.text
    assert "(truncated" not in attached.text


async def test_a_part_of_a_long_page_tells_when_the_text_changed_since_the_previous_one(
    api: Api, world: World
) -> None:
    markdown = "\n\n".join(f"Paragraph {number:03d} of a long page." for number in range(100))
    async with connect(await token(api, world.editor), structured=False) as client:
        parent = await ok(client, "create_page", project_id=world.general, title="Plans")
        parent_id = re.search(r"syna://page/(\S+)", parent.text)[1]
        child = await ok(
            client,
            "create_page",
            project_id=world.general,
            parent_id=parent_id,
            title="Long",
            markdown=markdown,
        )
        page_id = re.search(r"syna://page/(\S+)", child.text)[1]
        first = await ok(client, "get_page", id=page_id, max_chars=500)
        same = await ok(client, "get_page", id=page_id, max_chars=500, offset=500)
        renaming = await world.editor.client.patch(
            f"/pages/{parent_id}", json={"title": "Plans for the year"}
        )
        assert renaming.status_code == 200, renaming.text
        renamed = await ok(client, "get_page", id=page_id, max_chars=500, offset=1000)
        continued = await ok(
            client,
            "get_page",
            id=page_id,
            max_chars=500,
            offset=1000,
            fingerprint=fingerprint(same),
        )

    assert fingerprint(first) == fingerprint(same)
    # The path of the page is longer: the text moved, and the fingerprint says so.
    assert fingerprint(renamed) != fingerprint(first)
    # Given the fingerprint of the part before, the next one starts the new text again.
    assert "(the text changed: restarted at offset 0, fp=" in continued.text
    assert "(truncated: chars 0-500 of " in continued.text
    assert "Plans for the year" in continued.text


def fingerprint(result) -> str:
    return re.search(r"fp=([0-9a-f]{8})", result.text)[1]


async def test_a_text_client_reads_a_page_found_by_search_with_the_page_id_of_its_hit(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.editor), structured=False) as client:
        created = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Pump seals guide",
            markdown="Replace the pump seals every spring.",
        )
        page_id = re.search(r"syna://page/(\S+)", created.text)[1]
        await run_jobs()
        found = await ok(client, "search", query="pump seals")
        [hit] = [line for line in found.text.splitlines() if "Pump seals guide" in line]
        assert f"page_id={page_id}" in hit
        item_id = re.search(r"syna://memory/(\S+)", hit)[1]
        item = await ok(client, "get_memory_item", id=item_id)
        read = await ok(client, "get_page", id=page_id)
    [line] = [line for line in item.text.splitlines() if line.startswith("Pump seals guide [")]
    assert line.endswith(f"syna://memory/{item_id} page_id={page_id}")
    assert "Replace the pump seals every spring." in read.text


async def test_a_text_client_inserts_a_file_after_the_one_it_uploaded(
    api: Api, world: World
) -> None:
    upload = {"content_base64": "UHVtcCBtYWludGVuYW5jZS4=", "filename": "pump-notes.txt"}
    async with connect(await token(api, world.editor), structured=False) as client:
        created = await ok(client, "create_page", project_id=world.general, title="Pumps")
        page_id = re.search(r"syna://page/(\S+)", created.text)[1]
        first = await ok(client, "upload_file", page_id=page_id, **upload)
        block = re.search(r"block_id=(\S+) \(attachment_id=(\S+), memory_item_id=", first.text)
        assert block is not None, first.text
        second = await ok(client, "upload_file", page_id=page_id, after_block_id=block[1], **upload)
    assert "block_id=" in second.text
    assert f"/api/v1/attachments/{block[2]}/content" in first.text


def test_the_page_writing_guidance_names_every_callout_icon_and_colour() -> None:
    from syna.mcp import tools
    from syna.mcp.server import INSTRUCTIONS
    from syna.pages.markdown import CALLOUT_COLORS, CALLOUT_ICONS, CALLOUT_OPTIONS

    guidance = [
        INSTRUCTIONS,
        tools.CreatePage.model_fields["markdown"].description,
        tools.UpdatePage.model_fields["markdown"].description,
    ]
    for text in guidance:
        assert text is not None
        assert CALLOUT_OPTIONS in text
    for key in (*CALLOUT_ICONS, *CALLOUT_COLORS):
        assert key in CALLOUT_OPTIONS, key
