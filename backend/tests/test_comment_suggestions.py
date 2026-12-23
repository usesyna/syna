"""Suggested edits: proposed by any reader, made in the page only when an editor accepts."""

from typing import Any

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .test_mcp import token
from .test_whiteboards_nesting import page


async def written(actor: Actor, api: Api, project_id: str, markdown: str) -> str:
    """A page everybody in the project reads."""
    made = await page(actor, project_id, "Plan", level_rank=0)
    async with connect(await token(api, actor)) as client:
        await ok(client, "update_page", id=made["id"], markdown=markdown, base_version=0)
    return made["id"]


async def read(api: Api, actor: Actor, page_id: str) -> tuple[str, list[str]]:
    async with connect(await token(api, actor)) as client:
        found = await ok(client, "get_page", id=page_id, with_block_ids=True)
    ids = [part.split(" -->")[0] for part in found.text.split("<!-- block:")[1:]]
    return found.text, ids


async def suggest(actor: Actor, page_id: str, expect: int = 201, **fields: Any) -> dict:
    answer = await actor.client.post(f"/pages/{page_id}/suggestions", json=fields)
    assert answer.status_code == expect, answer.text
    return answer.json()["thread"] if expect == 201 else answer.json()


async def decide(actor: Actor, thread_id: str, how: str, expect: int = 200) -> dict:
    answer = await actor.client.post(f"/comment-threads/{thread_id}/suggestion/{how}")
    assert answer.status_code == expect, answer.text
    return answer.json()["thread"] if expect == 200 else answer.json()


async def test_a_viewer_suggests_and_an_editor_accepts(api: Api, world: World) -> None:
    page_id = await written(
        world.editor, api, world.general, "First **draft**\n\nSecond\n\n- Third"
    )
    _, (first, second, third) = await read(api, world.editor, page_id)
    source = await world.viewer.client.get(
        f"/pages/{page_id}/suggestion-source", params={"block_id": first}
    )
    assert source.json() == {"markdown": "First **draft**"}
    note = [{"type": "text", "text": "Clearer"}]
    thread = await suggest(
        world.viewer,
        page_id,
        block_id=first,
        markdown="Final *text*",
        before="First **draft**",
        note=note,
    )
    assert thread["suggestion"] == {
        "action": "replace",
        "status": "open",
        "before": "First **draft**",
        "after": "Final *text*",
        "can_accept": False,
    }
    assert thread["comments"][0]["body"][0]["text"] == "Clearer"
    # Nothing changed yet, and who suggested cannot accept.
    assert "First **draft**" in (await read(api, world.editor, page_id))[0]
    await decide(world.viewer, thread["id"], "accept", expect=403)

    after = await suggest(
        world.viewer, page_id, block_id=second, action="insert_after", markdown="New"
    )
    gone = await suggest(world.viewer, page_id, block_id=third, action="delete")
    assert gone["comments"][0]["body"] == []
    for item in (thread, after, gone):
        done = await decide(world.editor, item["id"], "accept")
        assert done["status"] == "resolved"
        assert done["suggestion"]["status"] == "accepted"
        assert not done["suggestion"]["can_accept"]
    text, ids = await read(api, world.editor, page_id)
    assert "Final *text*" in text
    assert "New" in text
    assert "Third" not in text
    # The rewritten block is still the same block, so its comments stay with it.
    assert ids[:2] == [first, second]
    assert len(ids) == 3
    answer = await decide(world.editor, thread["id"], "accept", expect=409)
    assert answer["code"] == "suggestion.decided"


async def test_a_suggestion_on_a_text_that_changed_is_not_applied(api: Api, world: World) -> None:
    page_id = await written(world.editor, api, world.general, "One\n\nTwo")
    _, (one, two) = await read(api, world.editor, page_id)
    thread = await suggest(world.viewer, page_id, block_id=one, markdown="Uno")
    other = await suggest(world.viewer, page_id, block_id=two, markdown="Due")
    async with connect(await token(api, world.editor)) as client:
        current = await ok(client, "get_page", id=page_id)
        await ok(
            client,
            "update_page",
            id=page_id,
            mode="replace_block",
            block_id=one,
            markdown="One, revised",
            base_version=current.data["page"]["version"],
        )
    answer = await decide(world.editor, thread["id"], "accept", expect=404)
    assert answer["code"] == "suggestion.block_not_found"
    first = await suggest(world.editor, page_id, block_id=two, markdown="Second")
    await decide(world.editor, first["id"], "accept")
    answer = await decide(world.editor, other["id"], "accept", expect=409)
    assert answer["code"] == "suggestion.stale"
    text, _ = await read(api, world.editor, page_id)
    assert "One, revised" in text
    assert "Second" in text
    assert "Due" not in text
    # Whoever suggested takes it back; a stranger to it with no edit rights cannot.
    await decide(world.viewer, other["id"], "reject")
    answer = await suggest(world.viewer, page_id, 409, block_id=two, markdown="Again", before="Two")
    assert answer["code"] == "suggestion.stale"
    answer = await suggest(world.viewer, page_id, 409, block_id=two, markdown="Second")
    assert answer["code"] == "suggestion.unchanged"
    await suggest(world.viewer, page_id, 404, block_id="nowhere", markdown="Text")
    await suggest(world.viewer, page_id, 422, block_id=two, markdown=" ")
    await suggest(world.viewer, page_id, 422, block_id=two, action="delete", markdown="Text")


async def test_only_text_is_rewritten_and_hidden_links_stay_hidden(api: Api, world: World) -> None:
    secret = await world.owner.client.post(
        f"/projects/{world.secret}/pages", json={"title": "Secret plan"}
    )
    assert secret.status_code == 201, secret.text
    hidden = secret.json()["id"]
    page_id = await written(
        world.owner, api, world.general, f"See [it](syna://page/{hidden}) now\n\nPlain"
    )
    _, blocks = await read(api, world.owner, page_id)
    source = await world.viewer.client.get(
        f"/pages/{page_id}/suggestion-source", params={"block_id": blocks[0]}
    )
    assert source.json() == {"markdown": None}
    answer = await suggest(world.viewer, page_id, 409, block_id=blocks[0], markdown="See now")
    assert answer["code"] == "suggestion.not_text"
    mine = await suggest(world.owner, page_id, block_id=blocks[0], markdown="See nothing")
    assert hidden in mine["suggestion"]["before"]
    shown = await world.viewer.client.get(f"/comment-threads/{mine['id']}")
    assert hidden not in shown.text
    # A locked page takes no change, not even an accepted one.
    locked = await world.owner.client.put(f"/pages/{page_id}/lock", json={"locked": True})
    assert locked.is_success, locked.text
    await decide(world.owner, mine["id"], "accept", expect=409)


async def test_agents_suggest_and_decide(api: Api, world: World) -> None:
    page_id = await written(world.editor, api, world.general, "Alpha\n\nBeta")
    _, (alpha, beta) = await read(api, world.editor, page_id)
    async with connect(await token(api, world.viewer)) as client:
        made = await ok(
            client, "suggest_edit", page_id=page_id, block_id=alpha, markdown="A", note="Shorter"
        )
        taken = await ok(client, "suggest_edit", page_id=page_id, block_id=beta, action="delete")
        listed = await ok(client, "list_comment_threads", target_type="page", target_id=page_id)
        assert "suggested edit (open): replace" in listed.text
        assert "before: Alpha" in listed.text
        assert "after: A" in listed.text
        refused = await call(
            client, "decide_suggestion", thread_id=made.data["thread_id"], accept=True
        )
        assert refused.error is not None
        await ok(client, "decide_suggestion", thread_id=taken.data["thread_id"], accept=False)
    async with connect(await token(api, world.editor)) as client:
        done = await ok(client, "decide_suggestion", thread_id=made.data["thread_id"], accept=True)
        assert done.data["page_id"] == page_id
        again = await call(
            client, "decide_suggestion", thread_id=made.data["thread_id"], accept=True
        )
        assert again.error["code"] == "suggestion.decided"
    text, ids = await read(api, world.editor, page_id)
    assert "Alpha" not in text
    assert ids == [alpha, beta]
