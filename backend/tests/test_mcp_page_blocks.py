"""Changing one block of a page through the MCP server: block ids in get_page, and the
block modes of update_page, guarded by the version of the page like a replace."""

import asyncio
import re
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import proposals
from syna.mcp import content
from syna.mcp.server import rate_limit
from syna.mcp.tools import UpdatePage
from syna.pages import document
from syna.pages.models import Page, PageRevision
from syna.pages.realtime import RoomManager, rooms

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .search_support import note
from .test_whiteboards_embedding import board, embed, page, paragraph, store

MARKER = re.compile(r"<!-- block:([A-Za-z0-9_-]+) -->\n?")


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def token(api: Api, actor: Actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


async def stored_text(db: AsyncSession, page_id: str) -> list[str]:
    await rooms.flush(uuid.UUID(page_id))
    db.expire_all()
    text = await db.scalar(select(Page.content_text).where(Page.id == uuid.UUID(page_id)))
    return text.split("\n")


async def blocks(client, page_id: str) -> tuple[list[str], int]:
    read = await ok(client, "get_page", id=page_id, with_block_ids=True)
    return MARKER.findall(read.data["markdown"]), read.data["page"]["version"]


async def test_get_page_shows_block_ids_only_when_asked(api: Api, world: World) -> None:
    markdown = "# Plan\n\nFirst point.\n\n1. First\n2. Second\n\n- one\n- two\n\n"
    markdown += "::::columns\n:::column\nA\n:::\n"
    markdown += ":::column\nB\n:::\n::::\n"
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client, "create_page", project_id=world.general, title="Plan", markdown=markdown
            )
        ).data["page"]
        plain = await ok(client, "get_page", id=page["id"])
        marked = await ok(client, "get_page", id=page["id"], with_block_ids=True)
        several = await ok(client, "get_page", ids=[page["id"]], with_block_ids=True)
        # Markdown read with its ids and written back as it is: the ids are not kept as text.
        version = marked.data["page"]["version"]
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=marked.data["markdown"],
            base_version=version,
        )
        again = await ok(client, "get_page", id=page["id"])

    assert "<!-- block:" not in plain.data["markdown"]
    text = marked.data["markdown"]
    # One id per top-level block: the heading, the paragraph, four list items, the columns.
    ids = MARKER.findall(text)
    assert len(ids) == len(set(ids)) == 7
    # Without its ids, the Markdown is the one of the page: lists keep their numbers.
    assert MARKER.sub("", text) == plain.data["markdown"]
    assert "1. First\n<!-- block:" in text
    assert f"<!-- block:{ids[3]} -->\n2. Second\n" in text
    assert text.index("# Plan") < text.index("First point.") < text.index("::::columns")
    assert all(f"<!-- block:{block_id} -->" in marked.text for block_id in ids)
    assert MARKER.findall(several.data["pages"][0]["markdown"]) == ids
    assert again.data["markdown"] == plain.data["markdown"]


async def test_a_block_id_line_inside_code_is_kept(api: Api, world: World) -> None:
    code = "```html\n<!-- block:example -->\n  <!-- block:indented -->\n```"
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title="Snippet",
                markdown=f"<!-- block:stray -->\n  <!-- block:indented -->\nIntro.\n\n{code}",
            )
        ).data["page"]
        plain = await ok(client, "get_page", id=page["id"])
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=plain.data["markdown"],
            base_version=plain.data["page"]["version"],
        )
        marked = await ok(client, "get_page", id=page["id"], with_block_ids=True)
        await ok(
            client,
            "update_page",
            id=page["id"],
            markdown=marked.data["markdown"],
            base_version=marked.data["page"]["version"],
        )
        again = await ok(client, "get_page", id=page["id"])

    assert plain.data["markdown"] == f"Intro.\n\n{code}"
    assert again.data["markdown"] == plain.data["markdown"]
    tilde = content.from_markdown("~~~\n<!-- block:a -->\n~~~\n<!-- block:b -->")
    assert content.to_markdown(tilde, {}, {}) == "```\n<!-- block:a -->\n```\n"


async def test_one_block_is_replaced_inserted_after_and_deleted(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title="Notes",
                markdown="Alpha.\n\nBeta with a typo.\n\nGamma.",
            )
        ).data["page"]
        (alpha, beta, gamma), version = await blocks(client, page["id"])

        replaced = await ok(
            client,
            "update_page",
            id=page["id"],
            mode="replace_block",
            block_id=beta,
            markdown="Beta, fixed.",
            base_version=version,
        )
        assert replaced.data["page"]["version"] == version + 1
        [fixed] = replaced.data["block_ids"]
        assert await stored_text(db, page["id"]) == ["Alpha.", "Beta, fixed.", "Gamma."]

        inserted = await ok(
            client,
            "update_page",
            id=page["id"],
            mode="insert_after",
            block_id=alpha,
            markdown="After alpha.\n\n- a list",
            base_version=version + 1,
        )
        assert len(inserted.data["block_ids"]) == 2
        assert await stored_text(db, page["id"]) == [
            "Alpha.",
            "After alpha.",
            "a list",
            "Beta, fixed.",
            "Gamma.",
        ]

        deleted = await ok(
            client,
            "update_page",
            id=page["id"],
            mode="delete_block",
            block_id=gamma,
            base_version=version + 2,
        )
        assert deleted.data["block_ids"] == []
        ids, latest = await blocks(client, page["id"])

    assert await stored_text(db, page["id"]) == ["Alpha.", "After alpha.", "a list", "Beta, fixed."]
    # The blocks left untouched keep their ids; the new ones are those the calls returned.
    assert ids == [alpha, *inserted.data["block_ids"], fixed]
    assert latest == version + 3
    assert "Deleted the block" in deleted.text
    labels = list(
        await db.scalars(
            select(PageRevision.label).where(PageRevision.page_id == uuid.UUID(page["id"]))
        )
    )
    assert labels
    assert all(label.startswith("Written by an agent through MCP") for label in labels if label)
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [
        (e["metadata"]["tool"], e["metadata"].get("mode"), e["metadata"].get("block_id"))
        for e in reversed(events)
    ] == [
        ("create_page", None, None),
        ("update_page", "replace_block", beta),
        ("update_page", "insert_after", alpha),
        ("update_page", "delete_block", gamma),
    ]


async def test_a_block_edit_on_a_stale_version_writes_nothing(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title="Plan",
                markdown="One.\n\nTwo.",
            )
        ).data["page"]
        (one, _), version = await blocks(client, page["id"])

        # Someone else changes the page after the agent read it.
        def edit_elsewhere(doc) -> bool:
            document.append_content(doc, document.from_text("Three."))
            return True

        await RoomManager().write(uuid.UUID(page["id"]), edit_elsewhere)
        refused = {
            mode: await call(
                client,
                "update_page",
                id=page["id"],
                mode=mode,
                block_id=one,
                markdown=None if mode == "delete_block" else "Changed.",
                base_version=version,
            )
            for mode in ("replace_block", "insert_after", "delete_block")
        }

    for result in refused.values():
        assert result.error["code"] == "page.version_conflict"
        assert result.error["params"] == {"current_version": version + 1}
    assert await stored_text(db, page["id"]) == ["One.", "Two.", "Three."]


async def test_two_agents_editing_blocks_at_once_never_overwrite_each_other(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with connect(await token(api, world.editor)) as first:
        page = (
            await ok(
                first,
                "create_page",
                project_id=world.general,
                title="Plan",
                markdown="One.\n\nTwo.",
            )
        ).data["page"]
        (one, two), version = await blocks(first, page["id"])
        async with connect(await token(api, world.admin)) as second:
            results = await asyncio.gather(
                call(
                    first,
                    "update_page",
                    id=page["id"],
                    mode="replace_block",
                    block_id=one,
                    markdown="One, by the first.",
                    base_version=version,
                ),
                call(
                    second,
                    "update_page",
                    id=page["id"],
                    mode="replace_block",
                    block_id=two,
                    markdown="Two, by the second.",
                    base_version=version,
                ),
            )

    written = [result for result in results if not result.is_error]
    refused = [result for result in results if result.is_error]
    assert len(written) == len(refused) == 1
    assert refused[0].error["code"] == "page.version_conflict"
    assert written[0].data["page"]["version"] == version + 1
    text = await stored_text(db, page["id"])
    assert text in (["One, by the first.", "Two."], ["One.", "Two, by the second."])


async def test_block_modes_refuse_what_they_cannot_place(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title="Plan",
                markdown="Top.\n\n- item\n  - nested",
            )
        ).data["page"]
        (top, item), version = await blocks(client, page["id"])
        nested = next(
            node["attrs"]["id"]
            for node in document.nodes(
                await db.scalar(select(Page.content_json).where(Page.id == uuid.UUID(page["id"])))
            )
            if node.get("type") == "blockContainer" and node["attrs"]["id"] not in (top, item)
        )
        arguments = {"id": page["id"], "base_version": version}
        unknown = await call(
            client,
            "update_page",
            mode="replace_block",
            block_id=str(uuid.uuid4()),
            markdown="x",
            **arguments,
        )
        inner = await call(client, "update_page", mode="delete_block", block_id=nested, **arguments)
        no_version = await call(
            client, "update_page", id=page["id"], mode="delete_block", block_id=top
        )
        no_block = await call(
            client, "update_page", mode="replace_block", markdown="x", **arguments
        )
        stray_block = await call(client, "update_page", block_id=top, markdown="x", **arguments)
        with_markdown = await call(
            client, "update_page", mode="delete_block", block_id=top, markdown="x", **arguments
        )
        empty = await call(
            client, "update_page", mode="replace_block", block_id=top, markdown=" \n", **arguments
        )
        odd_id = await call(
            client, "update_page", mode="delete_block", block_id="a -->", **arguments
        )

    assert unknown.error["code"] == inner.error["code"] == "page.block_not_found"
    for refused in (no_version, no_block, stray_block, with_markdown, empty, odd_id):
        assert refused.error["code"] == "request.invalid", refused.text
    assert await stored_text(db, page["id"]) == ["Top.", "item", "nested"]


async def test_deleting_the_last_block_leaves_an_empty_page(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client, "create_page", project_id=world.general, title="Plan", markdown="Only."
            )
        ).data["page"]
        ([only], version) = await blocks(client, page["id"])
        await ok(
            client,
            "update_page",
            id=page["id"],
            mode="delete_block",
            block_id=only,
            base_version=version,
        )
        read = await ok(client, "get_page", id=page["id"], with_block_ids=True)
        # The empty paragraph left shows its id, so the agent can write in its place.
        [empty] = MARKER.findall(read.data["markdown"])
        snapshot = await db.scalar(
            select(Page.content_json).where(Page.id == uuid.UUID(page["id"]))
        )
        await ok(
            client,
            "update_page",
            id=page["id"],
            mode="replace_block",
            block_id=empty,
            markdown="Fresh start.",
            base_version=read.data["page"]["version"],
        )

    assert read.data["markdown"] == f"<!-- block:{empty} -->"
    [group] = snapshot["content"]
    assert [node["content"][0]["type"] for node in group["content"]] == ["paragraph"]
    assert [node["attrs"]["id"] for node in group["content"]] == [empty]
    assert await stored_text(db, page["id"]) == ["Fresh start."]


async def test_block_edits_keep_what_the_agent_cannot_read(
    api: Api, world: World, db: AsyncSession
) -> None:
    hidden = await note(db, world.owner, world.general, "Board minutes", "Merger", level_rank=30)
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title="Plan",
                markdown=f"Intro.\n\nSee [minutes](syna://memory/{hidden.id}).\n\n"
                f"[minutes](syna://memory/{hidden.id})",
            )
        ).data["page"]
        read = await ok(client, "get_page", id=page["id"], with_block_ids=True)
        # The paragraph holding nothing but the hidden citation shows no id.
        (intro, _), version = MARKER.findall(read.data["markdown"]), read.data["page"]["version"]
        await ok(
            client,
            "update_page",
            id=page["id"],
            mode="replace_block",
            block_id=intro,
            markdown="Intro, revised.",
            base_version=version,
        )

    assert str(hidden.id) not in read.dump()
    assert "Board minutes" not in read.dump()
    await rooms.flush(uuid.UUID(page["id"]))
    snapshot = await db.scalar(select(Page.content_json).where(Page.id == uuid.UUID(page["id"])))
    # The block the agent did not change still cites what it cannot read.
    assert uuid.UUID(str(hidden.id)) in content.references(snapshot)[0]


async def test_a_block_shows_its_id_unless_hiding_citations_leaves_nothing(
    api: Api, world: World, db: AsyncSession
) -> None:
    hidden = await note(db, world.owner, world.general, "Board minutes", "Merger", level_rank=30)
    cite = f"[minutes](syna://memory/{hidden.id})"
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(
                client,
                "create_page",
                project_id=world.general,
                title="Plan",
                markdown=f"Intro.\n\n{cite} {cite}\n\n:::paragraph\n{cite}\n\nVisible child.\n:::",
            )
        ).data["page"]
        plain = await ok(client, "get_page", id=page["id"])
        marked = await ok(client, "get_page", id=page["id"], with_block_ids=True)

    await rooms.flush(uuid.UUID(page["id"]))
    snapshot = await db.scalar(select(Page.content_json).where(Page.id == uuid.UUID(page["id"])))
    intro, spaced, parent = (node["attrs"]["id"] for node in document.top_level_nodes(snapshot))
    # Two hidden citations and the space between them read as nothing: no id. The parent of
    # a readable paragraph keeps its id, though the citation it holds stays hidden.
    assert MARKER.findall(marked.data["markdown"]) == [intro, parent]
    assert spaced not in marked.dump()
    assert MARKER.sub("", marked.data["markdown"]) == plain.data["markdown"]
    assert "Visible child." in marked.data["markdown"]
    assert str(hidden.id) not in marked.dump()
    assert "Board minutes" not in marked.dump()


async def test_a_restricted_embed_between_paragraphs_shows_no_id(api: Api, world: World) -> None:
    host = await page(world.owner, world.general, "Host", level_rank=0)
    hidden = await board(world.owner, world.general, "Hidden plan", level_rank=20)
    intro, board_block, outro = paragraph("Intro"), embed(hidden["id"]), paragraph("Outro")
    await store(host["id"], intro, board_block, outro)
    async with connect(await token(api, world.editor)) as client:
        marked = await ok(client, "get_page", id=host["id"], with_block_ids=True)

    ids = [block["attrs"]["id"] for block in (intro, outro)]
    assert MARKER.findall(marked.data["markdown"]) == ids
    assert board_block["attrs"]["id"] not in marked.dump()
    assert hidden["id"] not in marked.dump()
    assert "Hidden plan" not in marked.dump()


def test_an_embed_dropped_from_the_top_level_shows_no_id() -> None:
    # Blocks not wrapped in containers: a hidden embed leaves the list of top-level blocks.
    def text(block_id: str, words: str) -> dict:
        return {
            "type": "paragraph",
            "attrs": {"id": block_id},
            "content": [{"type": "text", "text": words}],
        }

    for embedded in (
        {
            "type": document.WHITEBOARD_BLOCK,
            "attrs": {"id": "b", document.WHITEBOARD_ATTRIBUTE: str(uuid.uuid4())},
        },
        {
            "type": document.HTML_PAGE_BLOCK,
            "attrs": {"id": "b", document.HTML_PAGE_ATTRIBUTE: str(uuid.uuid4())},
        },
    ):
        blocks = [text("a", "One."), embedded, text("c", "Two.")]
        page_content = {"type": "doc", "content": [{"type": "blockGroup", "content": blocks}]}
        markdown = content.to_markdown_blocks(page_content, {}, {}, {})
        assert MARKER.findall(markdown) == ["a", "c"]
        assert "syna://" not in markdown


async def test_a_token_that_cannot_replace_a_page_cannot_change_a_block(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with connect(await token(api, world.editor)) as client:
        page = (
            await ok(client, "create_page", project_id=world.general, title="Plan", markdown="One.")
        ).data["page"]
        ([one], version) = await blocks(client, page["id"])
    async with connect(await token(api, world.viewer)) as client:
        replace = await call(
            client, "update_page", id=page["id"], markdown="x", base_version=version
        )
        block = await call(
            client,
            "update_page",
            id=page["id"],
            mode="replace_block",
            block_id=one,
            markdown="x",
            base_version=version,
        )
    assert replace.is_error
    assert block.error["code"] == replace.error["code"]
    assert await stored_text(db, page["id"]) == ["One."]


async def test_the_assistant_proposes_whole_page_changes_only() -> None:
    args = UpdatePage(id=uuid.uuid4(), mode="delete_block", block_id="abc", base_version=1)
    with pytest.raises(proposals.ProposalRefused) as refused:
        await proposals._current_page(None, uuid.uuid4(), args.id, args)  # type: ignore[arg-type]
    assert refused.value.code == "request.invalid"
