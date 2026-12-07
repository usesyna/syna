"""Comment tools share the UI's target visibility and authorship checks."""

from sqlalchemy.ext.asyncio import AsyncSession

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .search_support import note
from .test_mcp import token
from .test_mcp_databases import mcp_writes
from .test_whiteboards_nesting import page


async def test_page_thread_lifecycle(api: Api, world: World) -> None:
    plan = await page(world.editor, world.general, "Plan", level_rank=0)
    target = {"target_type": "page", "target_id": plan["id"]}
    async with connect(await token(api, world.viewer)) as client:
        opened = await ok(
            client, "create_comment_thread", **target, block_id="section", body="First\nparagraph"
        )
        thread = {"thread_id": opened.data["thread_id"]}
        listed = await ok(client, "list_comment_threads", **target)
        assert listed.data["items"][0]["block_id"] == "section"
        assert "First\nparagraph" in listed.text
        reply = await ok(client, "reply_to_comment_thread", **thread, body="Reply")
        comment = {"comment_id": reply.data["comment_id"]}
        await ok(client, "edit_comment", **comment, body="Updated")
        await ok(client, "react_to_comment", **comment, emoji="👍")
        first = await ok(client, "get_comment_thread", **thread, limit=1)
        second = await ok(client, "get_comment_thread", **thread, cursor=first.data["next_cursor"])
        assert "Updated" in second.text
        assert "👍 1" in second.text
        await ok(client, "react_to_comment", **comment, emoji="👍", add=False)
        await ok(client, "resolve_comment_thread", **thread, resolved=True)
        assert not (await ok(client, "list_comment_threads", **target)).data["items"]
        assert (await ok(client, "list_comment_threads", **target, status="resolved")).data["items"]
        await ok(client, "resolve_comment_thread", **thread, resolved=False)
        detail = await ok(client, "get_comment_thread", **thread)
        assert detail.data["thread"]["status"] == "open"
        assert detail.data["thread"]["comments"][1]["reactions"] == []
    async with connect(await token(api, world.admin)) as other:
        assert (await call(other, "edit_comment", **comment, body="Changed")).error[
            "code"
        ] == "comment.not_author"
    for tool in (
        "create_comment_thread",
        "reply_to_comment_thread",
        "edit_comment",
        "react_to_comment",
        "resolve_comment_thread",
    ):
        assert await mcp_writes(api, world, tool)


async def test_memory_thread_scope_pagination_and_read_only(
    api: Api, world: World, db: AsyncSession
) -> None:
    item = await note(db, world.editor, world.general, "Decision", level_rank=10)
    target = {"target_type": "memory_item", "target_id": str(item.id)}
    async with connect(await token(api, world.editor)) as client:
        older = await ok(client, "create_comment_thread", **target, body="Older")
        newer = await ok(client, "create_comment_thread", **target, body="Newer")
        first = await ok(client, "list_comment_threads", **target, limit=1)
        assert first.data["items"][0]["id"] == newer.data["thread_id"]
        second = await ok(
            client, "list_comment_threads", **target, cursor=first.data["next_cursor"]
        )
        assert second.data["items"][0]["id"] == older.data["thread_id"]
        assert (
            await call(client, "create_comment_thread", **target, block_id="x", body="Text")
        ).is_error
    async with connect(await token(api, world.editor, max_level_rank=0)) as client:
        assert (await call(client, "list_comment_threads", **target)).error[
            "code"
        ] == "comment_target.not_found"
        assert (
            await call(
                client, "reply_to_comment_thread", thread_id=older.data["thread_id"], body="Hidden"
            )
        ).error["code"] == "comment_thread.not_found"
    async with connect(await token(api, world.editor, read_only=True)) as client:
        assert (await call(client, "create_comment_thread", **target, body="Read only")).error[
            "code"
        ] == "tool.not_found"
