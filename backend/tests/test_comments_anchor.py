"""Anchoring a thread to a passage on behalf of someone who can only view the page."""

import re
import uuid

import pytest
from pycrdt import XmlElement, XmlFragment, XmlText
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.comments import targets
from syna.db import SessionLocal
from syna.pages import document
from syna.pages import service as page_service
from syna.pages.models import Page

from .conftest import Actor, World
from .migration_support import run_migration
from .test_comments import build, note, open_thread, page, store, threads

SENTENCE = "The deadline is next Friday"


def _texts(node):
    for child in node.children:
        if isinstance(child, XmlText):
            yield child
        elif isinstance(child, XmlElement):
            yield from _texts(child)


async def stored(db: AsyncSession, page_id: str):
    """What the database holds of the page now: version, text, snapshot and Yjs state."""
    await db.rollback()
    return (
        await db.execute(
            select(Page.version, Page.content_text, Page.content_json, Page.state).where(
                Page.id == uuid.UUID(page_id)
            )
        )
    ).one()


async def anchor(
    actor: Actor,
    thread_id: str,
    *,
    block: str = "b1",
    start: int,
    end: int,
    expect: int = 200,
) -> dict:
    response = await actor.client.post(
        f"/comment-threads/{thread_id}/anchor",
        json={"block_id": block, "start": start, "end": end},
    )
    assert response.status_code == expect, response.text
    return response.json()


async def anchored_thread(actor: Actor, page_id: str, quote: str) -> str:
    created = await open_thread(actor, page_id, anchor={"quote": quote})
    return created["thread"]["id"]


async def test_a_viewer_anchors_their_thread_and_nothing_else_of_the_page_changes(
    world: World, db: AsyncSession
) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], (SENTENCE, None))
    version = (await stored(db, target["id"])).version
    thread_id = await anchored_thread(world.viewer, target["id"], "next Friday")

    detail = await anchor(world.viewer, thread_id, start=16, end=27)

    assert (detail["thread"]["id"], detail["thread"]["detached"]) == (thread_id, False)
    after = await stored(db, target["id"])
    assert after.version == version + 1
    assert after.content_text == SENTENCE
    assert targets.anchors(after.content_json) == {thread_id}
    marked = [
        node["text"]
        for node in after.content_json["content"][0]["content"][0]["content"][0]["content"]
        if node.get("marks")
    ]
    assert marked == ["next Friday"]
    without_marks = document.to_json(document.load(after.state))
    assert "commentAnchor" in str(without_marks)
    # Later versions that keep the mark keep the thread attached; asking again changes nothing.
    again = await anchor(world.viewer, thread_id, start=16, end=27)
    assert again["thread"]["detached"] is False
    assert (await stored(db, target["id"])).version == version + 1
    assert (await threads(world.editor, target["id"]))["items"][0]["detached"] is False


async def test_positions_count_utf16_units_and_the_text_must_be_the_quote(
    world: World, db: AsyncSession
) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], ("🎉 héllo party time", None))
    thread_id = await anchored_thread(world.viewer, target["id"], "party")
    version = (await stored(db, target["id"])).version

    # Counting the emoji as one position, as code points do, is off by one.
    wrong = await anchor(world.viewer, thread_id, start=8, end=13, expect=409)
    assert wrong["code"] == "comment_thread.anchor_mismatch"
    unknown = await anchor(world.viewer, thread_id, block="nope", start=9, end=14, expect=409)
    assert unknown["code"] == "comment_thread.anchor_mismatch"
    half_emoji = await anchor(world.viewer, thread_id, start=1, end=6, expect=409)
    assert half_emoji["code"] == "comment_thread.anchor_mismatch"
    beyond = await anchor(world.viewer, thread_id, start=9, end=900, expect=409)
    assert beyond["code"] == "comment_thread.anchor_mismatch"
    assert (await stored(db, target["id"])).version == version

    await anchor(world.viewer, thread_id, start=9, end=14)

    assert targets.anchors((await stored(db, target["id"])).content_json) == {thread_id}


async def test_threads_may_overlap(world: World, db: AsyncSession) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], (SENTENCE, None))
    first = await anchored_thread(world.viewer, target["id"], "is next Friday")
    second = await anchored_thread(world.admin, target["id"], "next")

    await anchor(world.viewer, first, start=13, end=27)
    await anchor(world.admin, second, start=16, end=20)

    assert targets.anchors((await stored(db, target["id"])).content_json) == {first, second}
    assert (await stored(db, target["id"])).content_text == SENTENCE


async def test_who_may_anchor_what(world: World, db: AsyncSession) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], (SENTENCE, None))
    thread_id = await anchored_thread(world.viewer, target["id"], "next Friday")
    whole = (await open_thread(world.viewer, target["id"]))["thread"]["id"]
    item = await note(world.owner, world.general, "Decision", level_rank=0)
    on_item = await open_thread(
        world.viewer, item["id"], target_type="memory_item", anchor={"quote": "Body of"}
    )

    # Only who opened the thread; people who cannot read the page learn nothing.
    other = await anchor(world.admin, thread_id, start=16, end=27, expect=403)
    assert other["code"] == "comment_thread.not_creator"
    hidden = await anchor(world.outsider, thread_id, start=16, end=27, expect=404)
    assert hidden["code"] == "comment_thread.not_found"
    for thread in (whole, on_item["thread"]["id"]):
        refused = await anchor(world.viewer, thread, start=0, end=3, expect=409)
        assert refused["code"] in (
            "comment_thread.not_anchored",
            "comment_thread.anchor_unsupported",
        )
    assert (await anchor(world.viewer, on_item["thread"]["id"], start=0, end=3, expect=409))[
        "code"
    ] == "comment_thread.anchor_unsupported"
    assert targets.anchors((await stored(db, target["id"])).content_json) == set()


async def test_the_page_is_not_written_once_it_is_out_of_reach(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], (SENTENCE, None))
    thread_id = await anchored_thread(world.viewer, target["id"], "next Friday")
    raised = await world.owner.client.put(f"/pages/{target['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text

    gone = await anchor(world.viewer, thread_id, start=16, end=27, expect=404)

    assert gone["code"] == "comment_thread.not_found"


@pytest.mark.parametrize(
    "bad", [{"start": -1, "end": 3}, {"start": 5, "end": 5}, {"start": 7, "end": 3}]
)
async def test_a_range_must_be_a_passage(world: World, bad: dict) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], (SENTENCE, None))
    thread_id = await anchored_thread(world.viewer, target["id"], "next Friday")

    response = await world.viewer.client.post(
        f"/comment-threads/{thread_id}/anchor", json={"block_id": "b1", **bad}
    )

    assert response.status_code == 422


async def test_whole_block_threads_follow_the_block_id(world: World, db: AsyncSession) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    page_id = target["id"]
    await store(page_id, (SENTENCE, None))
    version = (await stored(db, page_id)).version

    created = await open_thread(world.editor, page_id, anchor={"block_id": "b1"})
    assert created["thread"]["anchored"] is True
    assert created["thread"]["block_id"] == "b1"
    assert created["thread"]["quote"] is None
    assert (await stored(db, page_id)).version == version
    await open_thread(world.outsider, page_id, anchor={"block_id": "b1"}, expect=404)

    await store(page_id, ("Rewritten block", None))
    [thread] = (await threads(world.viewer, page_id))["items"]
    assert thread["detached"] is False

    doc = document.load((await stored(db, page_id)).state)
    group = doc.get(document.FRAGMENT, type=XmlFragment).children[0]
    with doc.transaction():
        group.children[0].attributes["id"] = "replacement"
    plain, snapshot = document.derive(doc)
    async with SessionLocal() as session:
        await page_service.store_content(
            session,
            uuid.UUID(page_id),
            state=doc.get_update(),
            text=plain,
            snapshot=snapshot,
            editor_id=None,
        )
        await session.commit()

    [thread] = (await threads(world.viewer, page_id))["items"]
    assert thread["detached"] is True


def test_the_anchor_key_is_the_one_the_editor_writes() -> None:
    # Computed with y-prosemirror's hashOfJSON on {type: "commentAnchor", attrs: {threadId}}.
    assert document.anchor_key("11111111-1111-1111-1111-111111111111") == "commentAnchor--K+83UaX5"
    assert document.anchor_key("0f8fad5b-d9cb-469f-a165-70867728950e") == "commentAnchor--5jutzjA0"


def test_the_stored_anchor_key_is_read_by_the_editor() -> None:
    # y-prosemirror reads a hashed mark key only as name--<8 characters of base64>;
    # any other key is an unknown mark and the block loads empty.
    state, *_ = build((SENTENCE, None))
    doc = document.load(state)
    thread_id = str(uuid.uuid4())
    assert document.anchor_passage(doc, thread_id, "b1", 16, 27, "next Friday")
    keys = [
        key
        for node in _texts(doc.get(document.FRAGMENT, type=XmlFragment))
        for _, attributes in node.diff()
        for key in (attributes or {})
    ]
    assert keys == [document.anchor_key(thread_id)]
    assert re.fullmatch(r"commentAnchor--[a-zA-Z0-9+/=]{8}", keys[0])


def test_anchors_stored_under_the_old_key_move_to_the_one_the_editor_reads() -> None:
    thread_id = str(uuid.uuid4())
    legacy = f"commentAnchor--{'ab12cd34ef56ab78'}"
    state, *_ = build(("Cosi, ", None), ("next Friday", None), (" ok", None), mark=legacy)
    doc = document.load(state)
    node = next(_texts(doc.get(document.FRAGMENT, type=XmlFragment)))
    node.format(6, 17, {legacy: {document.ANCHOR_ATTRIBUTE: thread_id}})

    assert document.repair_anchor_keys(doc) is True

    runs = [(text, attributes) for text, attributes in node.diff()]
    assert runs == [
        ("Cosi, ", None),
        ("next Friday", {document.anchor_key(thread_id): {document.ANCHOR_ATTRIBUTE: thread_id}}),
        (" ok", None),
    ]
    assert document.repair_anchor_keys(doc) is False
    # Asking to anchor a thread that is already marked under the old key repairs it too.
    other = document.load(state)
    other_node = next(_texts(other.get(document.FRAGMENT, type=XmlFragment)))
    other_node.format(6, 17, {legacy: {document.ANCHOR_ATTRIBUTE: thread_id}})
    assert document.anchor_passage(other, thread_id, "b1", 6, 17, "next Friday") is True
    assert [key for _, attributes in other_node.diff() for key in (attributes or {})] == [
        document.anchor_key(thread_id)
    ]


async def test_the_migration_repairs_pages_anchored_under_the_old_key(
    world: World, db: AsyncSession
) -> None:
    legacy = "commentAnchor--ab12cd34ef56ab78"
    thread_id = str(uuid.uuid4())
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], ("Due ", None), ("Friday", thread_id), mark=legacy)
    before = await stored(db, target["id"])

    await run_migration("a6c3f9d2e1b8")

    after = await stored(db, target["id"])
    assert after.version == before.version + 1
    assert after.content_text == "Due Friday"
    node = next(_texts(document.load(after.state).get(document.FRAGMENT, type=XmlFragment)))
    assert [key for _, attributes in node.diff() for key in (attributes or {})] == [
        document.anchor_key(thread_id)
    ]
    assert targets.anchors(after.content_json) == {thread_id}
    await run_migration("a6c3f9d2e1b8")
    assert (await stored(db, target["id"])).version == after.version


def test_repairing_anchors_survives_a_very_deep_page() -> None:
    doc = document.load(None)
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    with doc.transaction():
        node = fragment.children.append(XmlElement("blockGroup"))
        for _ in range(3000):
            node = node.children.append(XmlElement("blockGroup"))
    assert document.repair_anchor_keys(doc) is False
