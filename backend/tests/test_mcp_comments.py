"""Comment tools share the UI's target visibility and authorship checks."""

import asyncio
import dataclasses

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.mcp import tools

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


@pytest.mark.parametrize("name", ["list_comment_threads", "get_comment_thread"])
@pytest.mark.parametrize("change", ["delete", "edit"])
async def test_comment_changed_before_release(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch, name: str, change: str
) -> None:
    plan = await page(world.editor, world.general, "Plan", level_rank=0)
    target = {"target_type": "page", "target_id": plan["id"]}
    async with connect(await token(api, world.viewer)) as client:
        opened = await ok(client, "create_comment_thread", **target, body="Withdrawn passage")
        thread = {"thread_id": opened.data["thread_id"]}
        await ok(client, "reply_to_comment_thread", **thread, body="Reply")
        first = (await ok(client, "get_comment_thread", **thread)).data["thread"]["comments"][0]
        spec = tools.TOOLS[name]

        async def moderated(call, args):
            outcome = await spec.handler(call, args)
            assert "Withdrawn passage" in outcome.text
            path = f"/comments/{first['id']}"
            if change == "delete":
                assert (await world.admin.client.delete(path)).status_code == 204
            else:
                response = await world.viewer.client.patch(
                    path, json={"body": [{"type": "text", "text": "Updated"}]}
                )
                assert response.status_code == 200
            return outcome

        monkeypatch.setitem(tools.TOOLS, name, dataclasses.replace(spec, handler=moderated))
        result = await call(client, name, **(target if name == "list_comment_threads" else thread))
        assert result.is_error
        assert "Withdrawn passage" not in result.dump()


async def test_concurrent_comment_retries_check_saved_targets(api: Api, world: World) -> None:
    plan = await page(world.editor, world.general, "Plan", level_rank=0)
    target = {"target_type": "page", "target_id": plan["id"]}
    async with connect(await token(api, world.viewer)) as client:

        async def twice(name, args):
            results = await asyncio.gather(
                *(ok(client, name, body="Comment", idempotency_key=name, **args) for _ in range(2))
            )
            original, replay = sorted(results, key=lambda r: r.data.get("replayed", False))
            assert replay.data["replayed"]
            for key in ("thread_id", "comment_id"):
                if key in original.data:
                    assert replay.data[key] == original.data[key]
            return original.data

        opened = await twice("create_comment_thread", target)
        thread = {"thread_id": opened["thread_id"]}
        reply = await twice("reply_to_comment_thread", thread)
        assert (await ok(client, "get_comment_thread", **thread)).data["thread"][
            "comment_count"
        ] == 2
        assert (
            await world.admin.client.delete(f"/comments/{reply['comment_id']}")
        ).status_code == 204
        assert (
            await call(
                client,
                "reply_to_comment_thread",
                **thread,
                body="Comment",
                idempotency_key="reply_to_comment_thread",
            )
        ).is_error
        assert (await world.admin.client.delete(f"/pages/{plan['id']}")).is_success
        assert (
            await call(
                client,
                "create_comment_thread",
                **target,
                body="Comment",
                idempotency_key="create_comment_thread",
            )
        ).is_error


async def test_comments_an_agent_writes_are_marked_as_written_by_an_agent(
    api: Api, world: World
) -> None:
    """What an agent writes in a discussion is shown as written by an agent, as its page
    writes are: a reader of the thread can tell it from what its author wrote by hand."""
    plan = await page(world.editor, world.general, "Plan", level_rank=0)
    target = {"target_type": "page", "target_id": plan["id"]}
    async with connect(await token(api, world.viewer)) as client:
        opened = await ok(client, "create_comment_thread", **target, body="From the agent")
    thread_id = opened.data["thread_id"]
    url = f"/comment-threads/{thread_id}/comments"
    by_hand = await world.viewer.client.post(
        url, json={"body": [{"type": "text", "text": "By hand"}]}
    )
    assert by_hand.status_code == 201, by_hand.text

    async def marks() -> list[tuple[str | None, bool]]:
        listed = await world.editor.client.get(url)
        assert listed.status_code == 200, listed.text
        return [
            (comment["agent"], comment["agent_client"] is not None)
            for comment in listed.json()["items"]
        ]

    assert await marks() == [("mcp", True), (None, False)]
    async with connect(await token(api, world.viewer)) as client:
        await ok(
            client,
            "edit_comment",
            comment_id=by_hand.json()["comment"]["id"],
            body="Rewritten by the agent",
        )
        detail = await ok(client, "get_comment_thread", thread_id=thread_id)
    assert detail.text.count("(written by an agent)") == 2
    assert await marks() == [("mcp", True), ("mcp", True)]
    # Rewritten by its author's own hand, it is theirs again.
    edited = await world.viewer.client.patch(
        f"/comments/{by_hand.json()['comment']['id']}",
        json={"body": [{"type": "text", "text": "Mine again"}]},
    )
    assert edited.status_code == 200, edited.text
    assert await marks() == [("mcp", True), (None, False)]
    # Through the API with an access token, it says so, apart from MCP.
    rest, _ = await api.token(world.viewer)
    async with rest:
        written = await rest.post(url, json={"body": [{"type": "text", "text": "Via the API"}]})
    assert written.status_code == 201, written.text
    assert await marks() == [("mcp", True), (None, False), ("token", True)]
