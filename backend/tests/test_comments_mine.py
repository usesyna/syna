"""The comments of a person: what they are on, the last word, and what they have not read."""

from .conftest import Api, World
from .test_comments import mention, note, open_thread, page, reply, text


async def mine(actor, **params) -> dict:
    response = await actor.client.get("/comment-threads/mine", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def read(actor, thread_id: str, expect: int = 204) -> None:
    response = await actor.client.post(f"/comment-threads/{thread_id}/read")
    assert response.status_code == expect, response.text


def unread(page: dict) -> dict[str, int]:
    return {row["id"]: row["unread_count"] for row in page["items"]}


async def test_each_thread_comes_with_what_it_is_on_and_the_last_word(world: World) -> None:
    plan = await page(world.owner, world.general, "Launch plan", level_rank=0)
    decision = await note(world.owner, world.general, "Pricing decision", level_rank=0)
    first = await open_thread(
        world.editor, plan["id"], text("Is this date firm?"), anchor={"quote": "next Friday"}
    )
    second = await open_thread(
        world.editor, decision["id"], text("Why?"), target_type="memory_item"
    )
    await reply(world.owner, first["thread"]["id"], [*text("Yes, "), mention(world.admin)])

    page_ = await mine(world.editor)

    # The answer on the page came last.
    [on_page, on_item] = page_["items"]
    assert on_item["id"] == second["thread"]["id"]
    assert (on_item["title"], on_item["target_kind"], on_item["status"]) == (
        "Pricing decision",
        "source",
        "open",
    )
    assert (on_page["title"], on_page["target_kind"], on_page["workspace_id"]) == (
        "Launch plan",
        "doc",
        world.acme,
    )
    assert (on_page["anchored"], on_page["quote"], on_page["comment_count"]) == (
        True,
        "next Friday",
        2,
    )
    last = on_page["last_comment"]
    assert (last["author"]["name"], last["thread_id"]) == ("Olivia Owner", first["thread"]["id"])
    assert last["body"][0] == {"type": "text", "text": "Yes, ", "marks": []}
    assert [user["id"] for user in page_["references"]["users"]] == [str(world.admin.id)]
    assert page_["next_cursor"] is None


async def test_a_thread_is_unread_until_its_person_reads_it_or_writes_in_it(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    other = await page(world.owner, world.general, "Other", level_rank=0)
    own = (await open_thread(world.editor, target["id"]))["thread"]["id"]
    # The editor was mentioned in a thread they never opened.
    cc = (await open_thread(world.owner, other["id"], [*text("cc "), mention(world.editor)]))[
        "thread"
    ]["id"]

    assert unread(await mine(world.editor)) == {cc: 1, own: 0}
    await reply(world.owner, own, text("one"))
    second = await reply(world.admin, own, text("two"))
    page_ = await mine(world.editor)
    assert (unread(page_), page_["unread_count"]) == ({cc: 1, own: 2}, 2)
    # What the owner wrote or read themselves is not unread; the admin's answer is.
    assert unread(await mine(world.owner)) == {cc: 0, own: 1}

    await read(world.editor, own)
    await read(world.editor, cc)
    page_ = await mine(world.editor)
    assert (unread(page_), page_["unread_count"]) == ({cc: 0, own: 0}, 0)
    assert all(row["last_read_at"] for row in page_["items"])

    # Deleted comments are not unread, and writing in a thread reads it.
    await reply(world.owner, own, text("three"))
    assert unread(await mine(world.editor))[own] == 1
    deleted = await world.admin.client.delete(f"/comments/{second['comment']['id']}")
    assert deleted.status_code == 204
    assert unread(await mine(world.editor))[own] == 1
    await reply(world.editor, own, text("my answer"))
    assert unread(await mine(world.editor))[own] == 0


async def test_my_comments_are_paged_and_filtered_by_status(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    ids = [
        (await open_thread(world.editor, target["id"], text(f"question {n}")))["thread"]["id"]
        for n in range(5)
    ]
    resolved = await world.editor.client.post(f"/comment-threads/{ids[0]}/resolve")
    assert resolved.status_code == 200

    first = await mine(world.editor, limit=2)
    second = await mine(world.editor, limit=2, cursor=first["next_cursor"])

    # Four are open: two pages of two, the last without a cursor.
    assert [r["id"] for r in first["items"] + second["items"]] == ids[:0:-1]
    assert first["next_cursor"] == first["items"][-1]["id"]
    assert second["next_cursor"] is None
    assert [r["id"] for r in (await mine(world.editor, status="resolved"))["items"]] == [ids[0]]
    everything = await mine(world.editor, status="all")
    assert len(everything["items"]) == 5
    assert (await mine(world.editor, limit=100))["unread_count"] == 0


async def test_what_the_caller_cannot_read_shows_no_title_no_comment_and_no_count(
    world: World, api: Api
) -> None:
    secret = await page(world.owner, world.general, "Board salaries", level_rank=20)
    open_ = await page(world.owner, world.general, "Roadmap", level_rank=0)
    hidden = (await open_thread(world.admin, secret["id"], text("Too high")))["thread"]["id"]
    shown = (await open_thread(world.editor, open_["id"]))["thread"]["id"]
    await reply(world.admin, shown, text("see the board"))
    # The editor wrote in a thread they then lost access to.
    low = await page(world.owner, world.general, "Plan B", level_rank=10)
    lost = (await open_thread(world.editor, low["id"], text("Mine")))["thread"]["id"]
    await reply(world.owner, lost, text("Answer"))
    assert unread(await mine(world.editor)) == {shown: 1, lost: 1}
    raised = await world.owner.client.put(f"/pages/{low['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200

    page_ = await mine(world.editor)

    assert unread(page_) == {shown: 1}
    assert page_["unread_count"] == 1
    assert "Board" not in str(page_)
    assert "Plan B" not in str(page_)
    assert hidden not in str(page_)
    for thread in (hidden, lost):
        await read(world.editor, thread, expect=404)
    await read(world.viewer, shown)
    # Reading a thread does not make it one of theirs.
    assert (await mine(world.viewer))["items"] == []
    client, _ = await api.token(world.editor, max_level_rank=0)
    assert unread((await client.get("/comment-threads/mine")).json()) == {shown: 1}
