"""Reading a page and writing it back keeps its images and files."""

import base64
import re

from .conftest import Actor, Api, World
from .mcp_support import connect, ok
from .test_mcp_pages import token
from .test_pages import create

_PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
_TEXT = base64.b64encode(b"Pump maintenance.").decode()


async def _upload(client, page_id: str, filename: str, content: str) -> str:
    sent = await ok(
        client, "upload_file", page_id=page_id, content_base64=content, filename=filename
    )
    found = re.search(r"attachment_id=(\S+),", sent.text)
    assert found is not None, sent.text
    return found[1]


async def _blocks(actor: Actor, page_id: str) -> list[dict]:
    snapshot = (await actor.client.get(f"/pages/{page_id}/content")).json()
    found: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("type") in ("image", "file"):
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(snapshot)
    return found


async def test_update_page_keeps_image_and_file_blocks(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.editor), structured=False) as client:
        image = await _upload(client, page["id"], "pump.png", _PNG)
        file = await _upload(client, page["id"], "notes.txt", _TEXT)
        read = await ok(client, "get_page", id=page["id"])
        version = int(re.search(r"version[ =:]+(\d+)", read.text, re.IGNORECASE)[1])
        markdown = read.text.split("\n\n", 1)[1]
        assert f"/api/v1/attachments/{image}/content" in markdown
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=markdown,
            mode="replace",
            base_version=version,
        )
        again = await ok(client, "get_page", id=page["id"])
    assert f"![pump.png](/api/v1/attachments/{image}/content)" in again.text
    assert f"[notes.txt](/api/v1/attachments/{file}/content)" in again.text
    kinds = {
        block["type"]: block["attrs"]["url"] for block in await _blocks(world.editor, page["id"])
    }
    assert kinds["image"].endswith(f"/attachments/{image}/content")
    assert kinds["file"].endswith(f"/attachments/{file}/content")


async def test_a_file_of_another_workspace_stays_a_link(api: Api, world: World) -> None:
    foreign_page = await create(world.outsider, world.other_general, "Elsewhere")
    page = await create(world.editor, world.general, "Pumps")
    async with connect(await token(api, world.outsider), structured=False) as client:
        foreign = await _upload(client, foreign_page["id"], "pump.png", _PNG)
    path = f"/api/v1/attachments/{foreign}/content"
    async with connect(await token(api, world.editor), structured=False) as client:
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=f"![x]({path})\n\n[y]({path})",
            mode="append",
        )
    assert await _blocks(world.editor, page["id"]) == []
