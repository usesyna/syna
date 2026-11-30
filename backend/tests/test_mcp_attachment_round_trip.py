"""Reading a page and writing it back keeps its attachment blocks and links."""

import base64
import uuid

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from syna.mcp import content
from syna.mcp.authorization import Authorization
from syna.storage.models import Attachment

from .conftest import Actor, Api, World
from .mcp_support import BASE_URL, connect, ok
from .test_mcp_pages import token
from .test_pages import create
from .test_project_files import paste

_PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
_TEXT = base64.b64encode(b"Pump maintenance.").decode()


async def _upload(client, page_id: str, filename: str, content: str) -> str:
    sent = await ok(
        client, "upload_file", page_id=page_id, content_base64=content, filename=filename
    )
    return sent.data["url"]


async def _blocks(actor: Actor, page_id: str) -> list[dict]:
    response = await actor.client.get(f"/pages/{page_id}/content")
    assert response.status_code == 200, response.text
    group = response.json()["content"]["content"][0]
    return [container["content"][0] for container in group["content"]]


async def _round_trip(client, page_id: str) -> str:
    read = await ok(client, "get_page", id=page_id)
    markdown = read.data["markdown"]
    await ok(
        client,
        "update_page",
        id=page_id,
        markdown=markdown,
        mode="replace",
        base_version=read.data["page"]["version"],
    )
    again = await ok(client, "get_page", id=page_id)
    assert again.data["markdown"] == markdown
    return markdown


async def test_update_page_keeps_image_and_file_blocks(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        image = await _upload(client, page["id"], "pump.png", _PNG)
        file = await _upload(client, page["id"], "notes.txt", _TEXT)
        markdown = await _round_trip(client, page["id"])
    assert markdown == f"![pump.png]({image})\n\n[notes.txt]({file})"
    blocks = await _blocks(world.editor, page["id"])
    assert [(b["type"], b["attrs"]["url"]) for b in blocks] == [("image", image), ("file", file)]


@pytest.mark.parametrize("foreign", [False, True], ids=["above_clearance", "other_workspace"])
async def test_unreadable_attachments_stay_links(api: Api, world: World, foreign: bool) -> None:
    if foreign:
        attachment = await paste(world.outsider, world.other_general, "notes.txt", b"elsewhere")
    else:
        attachment = await paste(
            world.admin, world.general, "notes.txt", b"private", level_rank="20"
        )
    path = f"/api/v1/attachments/{attachment['id']}/content"
    absolute = f"{BASE_URL}{path}?download=1#part"
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor)) as client:
        visible = await _upload(client, page["id"], "pump.png", _PNG)
        links = f"[notes.txt]({path})\n\n[notes.txt]({absolute})"
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=f"![notes.txt]({path})\n\n![notes.txt]({absolute})\n\n{links}",
            mode="append",
        )
        appended = await _blocks(world.editor, page["id"])
        assert [b["type"] for b in appended] == ["image"] + ["paragraph"] * 4
        markdown = await _round_trip(client, page["id"])
    assert markdown == f"![pump.png]({visible})\n\n{links}\n\n{links}"
    replaced = await _blocks(world.editor, page["id"])
    assert replaced[1:] == appended[1:]


async def test_only_plain_filename_or_url_links_become_files(api: Api, world: World) -> None:
    attachment = await paste(world.editor, world.general, "notes.txt", b"notes")
    path = f"/api/v1/attachments/{attachment['id']}/content"
    absolute = f"{BASE_URL}{path}?download=1"
    external = f"https://example.org{path}"
    malformed = f"/api/v1/attachments/{'-' * 36}/content"
    links = (
        f"**[notes.txt]({path})**\n\n[Read this]({absolute})\n\n"
        f"[notes.txt]({external})\n\n![preview]({external})\n\n[invalid]({malformed})"
    )
    async with connect(await token(api, world.editor)) as client:
        page = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Links",
            markdown=f"{links}\n\n[{absolute}]({absolute})\n\n![preview]({absolute})",
        )
        page_id = page.data["page"]["id"]
        markdown = await _round_trip(client, page_id)
    assert markdown == f"{links}\n\n[{path}]({path})\n\n![preview]({path})"
    blocks = await _blocks(world.editor, page_id)
    assert [b["type"] for b in blocks] == [
        "paragraph",
        "paragraph",
        "paragraph",
        "image",
        "paragraph",
        "file",
        "image",
    ]
    assert blocks[5]["attrs"]["name"] == ""


async def test_attachment_lookup_batches_only_markdown_targets(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await paste(world.editor, world.general, "a.txt", b"a")
    second = await paste(world.editor, world.general, "b.txt", b"b")
    third = await paste(world.editor, world.general, "c.txt", b"c")
    a = f"/api/v1/attachments/{first['id']}/content"
    b = f"/api/v1/attachments/{second['id']}/content"
    c = f"/api/v1/attachments/{third['id']}/content"
    code = f"```\n[x]({c})\n```\n\n`![x]({c})`"
    markdown = f"{code}\n\n[a]({a}) [again]({a}) ![b]({b}) [extra]({c})"
    monkeypatch.setattr(content, "_MAX_ATTACHMENT_TARGETS", 2)
    auth = Authorization()
    auth.track_reads(db)
    statements = []
    event.listen(db.sync_session, "do_orm_execute", statements.append)
    workspace = uuid.UUID(world.acme)
    assert await content.readable_attachments(db, world.editor.principal, workspace, code) == {}
    assert not statements
    found = await content.readable_attachments(db, world.editor.principal, workspace, markdown)
    assert len(statements) == 1
    assert found == {uuid.UUID(first["id"]): "a.txt", uuid.UUID(second["id"]): "b.txt"}
    assert all((Attachment, (target,)) in auth.loaded for target in found)
