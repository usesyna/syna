"""Toggle lists, callouts and columns survive Markdown: blocks, Markdown, blocks again."""

import copy
import json
import uuid
from typing import Any

import pytest

from syna.mcp import content as mcp_content
from syna.pages import document
from syna.pages.markdown import markdown_to_page_content, page_content_to_markdown

from .conftest import Api, World
from .mcp_support import connect, ok
from .test_whiteboards_embedding import page as create_page
from .test_whiteboards_embedding import store

STYLE = {"backgroundColor": "default", "textColor": "default", "textAlignment": "left"}


def text(value: str, *marks: str) -> dict:
    node: dict[str, Any] = {"type": "text", "text": value}
    if marks:
        node["marks"] = [{"type": mark} for mark in marks]
    return node


def container(content: dict, children: list[dict] | None = None) -> dict:
    nodes = [content]
    if children:
        nodes.append({"type": "blockGroup", "content": children})
    return {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": nodes}


def block(kind: str, *inline: dict | str, children: list[dict] | None = None, **attrs: Any) -> dict:
    nodes = [text(part) if isinstance(part, str) else part for part in inline]
    content: dict[str, Any] = {"type": kind, "attrs": {**STYLE, **attrs}}
    if nodes:
        content["content"] = nodes
    return container(content, children)


def callout(
    *inline: dict | str, children: list[dict] | None = None, tone: str = "note", **look: str
) -> dict:
    nodes = [text(part) if isinstance(part, str) else part for part in inline]
    content: dict[str, Any] = {"type": "callout", "attrs": {"tone": tone, **look}}
    if nodes:
        content["content"] = nodes
    return container(content, children)


def columns(*each: list[dict], widths: list[float] | None = None) -> dict:
    widths = widths or [1] * len(each)
    return {
        "type": "columnList",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {
                "type": "column",
                "attrs": {"id": str(uuid.uuid4()), "width": width},
                "content": blocks,
            }
            for width, blocks in zip(widths, each, strict=True)
        ],
    }


def page(*blocks: dict) -> dict:
    return {"type": "doc", "content": [{"type": "blockGroup", "content": list(blocks)}]}


def without_ids(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: without_ids(item)
            for key, item in value.items()
            if not (key == "id" and isinstance(item, str))
        }
    if isinstance(value, list):
        return [without_ids(item) for item in value]
    return value


def round_trip(*blocks: dict, markdown: str | None = None) -> str:
    """Write the blocks as an agent reads them and read them back: nothing changes."""
    content = page(*blocks)
    written = mcp_content.to_markdown(copy.deepcopy(content), {}, {})
    if markdown is not None:
        assert written == markdown
    again = mcp_content.from_markdown(written)
    assert without_ids(again) == without_ids(content)
    # Writing it again gives the same Markdown.
    assert mcp_content.to_markdown(again, {}, {}) == written
    return written


def kinds(markdown: str) -> list[str]:
    content = markdown_to_page_content(markdown)
    return [c["content"][0]["type"] for c in content["content"][0]["content"]]


def dumped(markdown: str) -> str:
    return json.dumps(markdown_to_page_content(markdown))


def test_a_toggle_keeps_its_text_marks_and_nested_blocks() -> None:
    round_trip(
        block(
            "toggleListItem",
            text("Open", "bold"),
            text(" "),
            text("me", "italic"),
            children=[
                block("paragraph", "Inside"),
                block("bulletListItem", "A", children=[block("bulletListItem", "A1")]),
                block("bulletListItem", "B"),
                block("heading", "Deep", level=2),
            ],
        ),
        markdown=":::toggle\n**Open** *me*\n\nInside\n\n- A\n  - A1\n- B\n\n## Deep\n:::\n",
    )


def test_toggles_nest_in_toggles_and_beside_each_other() -> None:
    round_trip(
        block("paragraph", "Before"),
        block(
            "toggleListItem",
            "Outer",
            children=[block("toggleListItem", "Inner", children=[block("paragraph", "Leaf")])],
        ),
        block("toggleListItem", "Next"),
        block("paragraph", "After"),
        markdown=(
            "Before\n\n::::toggle\nOuter\n\n:::toggle\nInner\n\nLeaf\n:::\n::::\n\n"
            ":::toggle\nNext\n:::\n\nAfter\n"
        ),
    )


def test_a_toggle_without_text_or_without_children() -> None:
    round_trip(
        block("toggleListItem", children=[block("paragraph", "First child is not its text")]),
        block("toggleListItem"),
        block("toggleListItem", "Closed", children=[container({"type": "divider"})]),
    )


def test_callouts_keep_their_tone_and_text() -> None:
    round_trip(
        callout("Plain note"),
        callout("Decided: ", text("ship", "bold"), tone="decision"),
        callout("Careful", tone="warning", children=[block("paragraph", "Because")]),
        callout(),
        markdown=(
            ":::callout\nPlain note\n:::\n\n"
            ":::callout tone=decision\nDecided: **ship**\n:::\n\n"
            ":::callout tone=warning\nCareful\n\nBecause\n:::\n\n"
            ":::callout empty\n:::\n"
        ),
    )


def test_callouts_keep_their_icon_and_colour() -> None:
    round_trip(
        callout("Idea", icon="idea"),
        callout("Risk", tone="warning", icon="alert", color="red"),
        callout("Blue", color="blue", children=[block("paragraph", "Inside")]),
        markdown=(
            ":::callout icon=idea\nIdea\n:::\n\n"
            ":::callout tone=warning icon=alert color=red\nRisk\n:::\n\n"
            ":::callout color=blue\nBlue\n\nInside\n:::\n"
        ),
    )


def test_a_callout_icon_or_colour_that_is_unknown_falls_back_to_the_tone() -> None:
    content = markdown_to_page_content(":::callout icon=sparkle color=pink\nText\n:::\n")
    attrs = content["content"][0]["content"][0]["content"][0]["attrs"]
    assert attrs == {"tone": "note"}


def test_a_callout_keeps_its_line_breaks() -> None:
    round_trip(callout("one", {"type": "hardBreak"}, "two"))


def test_columns_keep_their_widths_and_blocks() -> None:
    round_trip(
        block("paragraph", "Above"),
        columns(
            [block("heading", "Left", level=3), block("numberedListItem", "One")],
            [block("paragraph", "Right")],
            [block("quote", "Third")],
            widths=[1.4, 1, 0.6],
        ),
        block("paragraph", "Below"),
        markdown=(
            "Above\n\n"
            "::::columns\n"
            ":::column width=1.4\n### Left\n\n1. One\n:::\n"
            ":::column\nRight\n:::\n"
            ":::column width=0.6\n> Third\n:::\n"
            "::::\n\nBelow\n"
        ),
    )


def test_content_nests_inside_columns_toggles_and_callouts() -> None:
    round_trip(
        columns(
            [
                block(
                    "toggleListItem",
                    "Details",
                    children=[
                        callout("Heads up", tone="warning", children=[block("paragraph", "Why")]),
                        block("quote", "Quoted"),
                    ],
                ),
            ],
            [
                callout("Side note"),
                block("checkListItem", "Todo", checked=True),
                block("bulletListItem", "Nested toggle", children=[block("toggleListItem", "T")]),
            ],
            widths=[2, 1],
        ),
        block(
            "toggleListItem",
            "Has columns",
            children=[columns([block("paragraph", "A")], [block("paragraph", "B")])],
        ),
    )


async def test_mcp_get_page_then_replace_preserves_nested_blocks(world: World, api: Api) -> None:
    host = await create_page(world.owner, world.general, "Project notes")
    await store(
        host["id"],
        block("paragraph", "Before the columns"),
        columns(
            [
                block(
                    "toggleListItem",
                    text("Open for details", "bold"),
                    children=[
                        block(
                            "bulletListItem",
                            "Prepare",
                            children=[
                                block(
                                    "numberedListItem",
                                    "Review",
                                    children=[block("checkListItem", "Approved", checked=True)],
                                )
                            ],
                        ),
                        callout("Schedule may change", tone="warning"),
                    ],
                )
            ],
            [callout("Ship on Friday", tone="decision", children=[block("paragraph", "Agreed")])],
            widths=[1.2345678901234567, 0.7654321098765433],
        ),
        block("paragraph", "After the columns"),
    )
    url = f"/pages/{host['id']}/content"
    before = (await world.owner.client.get(url)).json()["content"]
    _, created = await api.token(world.editor)

    async with connect(created["token"]) as client:
        original = await ok(client, "get_page", id=host["id"])
        replaced = await ok(
            client,
            "update_page",
            id=host["id"],
            mode="replace",
            markdown=original.data["markdown"],
            base_version=original.data["page"]["version"],
        )
        assert replaced.data["page"]["version"] > original.data["page"]["version"]
        again = await ok(client, "get_page", id=host["id"])
        assert again.data["markdown"] == original.data["markdown"]

    after = (await world.owner.client.get(url)).json()["content"]
    assert without_ids(after) == without_ids(before)


def test_code_and_text_made_of_colons_do_not_close_a_directive() -> None:
    code = container(
        {
            "type": "codeBlock",
            "attrs": {"language": "text"},
            "content": [text(":::\n:::toggle\n::::")],
        }
    )
    round_trip(
        block("toggleListItem", "Colons", children=[code, block("paragraph", ":::callout")]),
        block("paragraph", ":::toggle"),
    )


def test_an_empty_column_survives() -> None:
    round_trip(columns([block("paragraph")], [block("paragraph", "Right")]))


def test_ids_only_nodes_round_trip_inside_directives() -> None:
    item, target, board, database = (str(uuid.uuid4()) for _ in range(4))
    cited = {"type": document.MEMORY_CITATION, "attrs": {"itemId": item}}
    mentioned = {"type": document.PAGE_MENTION, "attrs": {"pageId": target}}
    embed_board = container({"type": "whiteboard", "attrs": {"whiteboardId": board}})
    embed_database = container({"type": "databaseView", "attrs": {"databaseId": database}})
    content = page(
        block("toggleListItem", "See ", cited, " and ", mentioned, children=[embed_board]),
        callout("Cited ", cited, children=[embed_database]),
        columns([embed_board], [block("paragraph", "x ", mentioned)]),
    )
    titles = (
        {uuid.UUID(item): "Source"},
        {uuid.UUID(target): "Plan", uuid.UUID(database): "Customers"},
        {uuid.UUID(board): "Sketch"},
    )
    markdown = mcp_content.to_markdown(copy.deepcopy(content), *titles)
    assert f"[Source](syna://memory/{item})" in markdown
    assert f"[Sketch](syna://whiteboard/{board})" in markdown

    again = mcp_content.from_markdown(markdown)
    dump = json.dumps(again)
    assert dump.count(f'"itemId": "{item}"') == 2
    assert dump.count(f'"pageId": "{target}"') == 2
    assert dump.count(f'"whiteboardId": "{board}"') == 2
    assert dump.count(f'"databaseId": "{database}"') == 1
    assert "syna://" not in dump
    assert mcp_content.to_markdown(again, *titles) == markdown


def test_directives_are_a_valid_page_document() -> None:
    content = mcp_content.from_markdown(
        ":::::columns\n::::column width=2\n:::toggle\nT\n\nBody\n:::\n::::\n"
        "::::column\n:::callout tone=warning\nC\n:::\n::::\n:::::\n"
    )
    doc = document.load(None)
    document.replace_content(doc, content)

    assert without_ids(document.to_json(doc)) == without_ids(content)
    assert document.plain_text(doc) == "T\nBody\nC"


def test_directives_that_do_not_parse_leave_plain_blocks() -> None:
    # An unknown name and a directive that is never closed stay text.
    assert kinds(":::tip\nWatch out\n:::") == ["paragraph"]
    assert kinds(":::toggle\nNever closed") == ["paragraph"]
    # Fewer than two columns, or loose text beside them: no columns, nothing lost.
    single = "::::columns\n:::column\nOnly\n:::\n::::"
    assert "columnList" not in dumped(single)
    assert "Only" in dumped(single)
    loose = "::::columns\nLoose\n:::column\nA\n:::\n:::column\nB\n:::\n::::"
    assert "columnList" not in dumped(loose)
    assert all(word in dumped(loose) for word in ("Loose", "A", "B"))
    # Columns inside a column are not a layout the editor has: their blocks stay.
    nested = (
        "::::::columns\n:::::column\nA\n:::::\n:::::column\n"
        "::::columns\n:::column\nX\n:::\n:::column\nY\n:::\n::::\n"
        ":::::\n::::::\n"
    )
    assert dumped(nested).count("columnList") == 1
    assert '"X"' in dumped(nested)


def test_the_writer_stays_plain_without_directives() -> None:
    content = page(
        block("toggleListItem", "Toggle"),
        callout("Callout", tone="warning"),
        columns([block("paragraph", "L")], [block("paragraph", "R")]),
    )
    assert page_content_to_markdown(content) == "Toggle\n\nCallout\n\nL\n\nR\n"


def child_pages(children: list[dict] | None = None) -> dict:
    return container({"type": "childPages"}, children)


def test_the_list_of_child_pages_round_trips_as_an_empty_directive() -> None:
    written = round_trip(
        block("paragraph", "Before"),
        child_pages(),
        block("paragraph", "After"),
        markdown="Before\n\n:::child-pages\n:::\n\nAfter\n",
    )
    assert written.count("child-pages") == 1


def test_child_pages_nest_in_toggles_callouts_and_columns() -> None:
    round_trip(
        block("toggleListItem", "Open", children=[child_pages(), block("paragraph", "x")]),
        callout("Note", children=[child_pages()]),
        columns([child_pages()], [block("paragraph", "Right"), child_pages()]),
        child_pages(),
    )


def test_the_opening_line_alone_is_a_list_of_child_pages() -> None:
    assert kinds("A\n\n:::child-pages\n\nB") == ["paragraph", "childPages", "paragraph"]
    assert kinds(":::child-pages") == ["childPages"]
    # Right before the line that closes the directive around it.
    inside = "::::toggle\nT\n\n:::child-pages\n::::"
    content = markdown_to_page_content(inside)
    toggle = content["content"][0]["content"][0]
    assert [c["content"][0]["type"] for c in toggle["content"][1]["content"]] == ["childPages"]
    # Attributes are ignored: the block has none.
    assert without_ids(markdown_to_page_content(":::child-pages foo=bar\n:::")) == without_ids(
        markdown_to_page_content(":::child-pages\n:::")
    )


def test_the_block_holds_nothing_in_any_form() -> None:
    content = markdown_to_page_content(":::child-pages\n:::")
    assert content["content"][0]["content"][0]["content"] == [{"type": "childPages"}]
    doc = document.load(None)
    document.replace_content(doc, content)
    assert document.plain_text(doc) == ""
    assert document.references(document.to_json(doc)) == (set(), set())


def test_the_writer_leaves_the_list_out_without_directives() -> None:
    content = page(block("paragraph", "A"), child_pages(), block("paragraph", "B"))
    assert page_content_to_markdown(content) == "A\n\nB\n"
    nested = page(child_pages([block("paragraph", "Kept")]))
    assert page_content_to_markdown(nested) == "Kept\n"
    assert page_content_to_markdown(nested, directives=True) == ":::child-pages\n:::\n\nKept\n"


def test_file_and_image_directives_take_only_what_the_resolver_accepts() -> None:
    url = "https://example.org/report.pdf"
    assert kinds(f":::file preview=false\n[Report]({url})\n\nQ1\n:::") == ["file"]
    file = markdown_to_page_content(f":::file unnamed\n[{url}]({url})\n:::")
    assert file["content"][0]["content"][0]["content"][0]["attrs"] == {
        "url": url,
        "name": "",
        "caption": "",
        "showPreview": False,
    }
    # Not a target to embed, more than an image or a link, or a third block: plain blocks.
    assert kinds(":::file\n[Report](/files/report.pdf)\n:::") == ["paragraph"]
    assert kinds(f":::file\n**[Report]({url})** and more\n:::") == ["paragraph"]
    assert kinds(f":::image\n![a]({url})\n\nOne\n\nTwo\n:::") == ["image", "paragraph", "paragraph"]
    image = markdown_to_page_content(f":::image width=abc\n![a]({url})\n:::")
    assert "previewWidth" not in image["content"][0]["content"][0]["content"][0]["attrs"]


URL = "https://example.org/a.png"
IMAGE = {"backgroundColor": "default", "textAlignment": "left", "url": URL, "name": "a.png"}


def media_round_trip(media: dict) -> str:
    """Write a file or an image block as a directive and read it back: nothing changes."""
    written = page_content_to_markdown(page(container(media)), directives=True)
    again = markdown_to_page_content(written)["content"][0]["content"]
    assert [without_ids(c["content"]) for c in again] == [[media]]
    return written


def test_any_stored_preview_width_survives() -> None:
    for width in (1, 99_999, 100_000, 2_500_000, 0.5):
        image = {**IMAGE, "caption": "", "showPreview": True, "previewWidth": width}
        assert f"width={width}" in media_round_trip({"type": "image", "attrs": image})
    for width in ("0", "-5", "inf", "nan", "1e400"):
        image = markdown_to_page_content(f":::image width={width}\n![a]({URL})\n:::")
        assert "previewWidth" not in image["content"][0]["content"][0]["content"][0]["attrs"]


def test_captions_keep_their_spaces_breaks_and_punctuation() -> None:
    captions = [
        "    Indented like code",
        "1. Front view",
        "12) Back - side",
        "First\n    second\n\nfourth",
        "Ends with spaces  \nand a break\n",
        "\tTabbed\t",
        "   ",
        "- * + # > :::",
        "**not bold** `not code` [not](a link) <b>not html</b> &amp; \\",
    ]
    for caption in captions:
        file = {"url": URL, "name": "a.png", "caption": caption, "showPreview": False}
        media_round_trip({"type": "file", "attrs": file})
        image = {**IMAGE, "caption": caption, "showPreview": True}
        media_round_trip({"type": "image", "attrs": image})
    file = {"url": URL, "name": "a.png", "caption": "    1. Front", "showPreview": False}
    assert media_round_trip({"type": "file", "attrs": file}) == (
        f":::file\n[a.png]({URL})\n\n&#32;&#32;&#32;&#32;1\\. Front\n:::\n"
    )


def test_a_file_named_by_its_address_keeps_its_name() -> None:
    url = "https://example.org/report.pdf"
    named = {"url": url, "name": url, "caption": "", "showPreview": False}
    assert media_round_trip({"type": "file", "attrs": named}) == f":::file\n[{url}]({url})\n:::\n"
    unnamed = {**named, "name": ""}
    written = media_round_trip({"type": "file", "attrs": unnamed})
    assert written == f":::file unnamed\n[{url}]({url})\n:::\n"


def test_the_export_keeps_files_and_images_as_lines() -> None:
    image = {"url": "/a.png", "name": "a.png", "caption": "Cap", "showPreview": False}
    content = page(
        container({"type": "image", "attrs": image}),
        container({"type": "file", "attrs": {"url": "/b.pdf", "name": "b.pdf"}}),
    )
    assert page_content_to_markdown(content) == "![Cap](/a.png)\n\n[b.pdf](/b.pdf)\n"


@pytest.mark.parametrize(
    "written",
    [
        "- item ![a.png]({url})",
        "1. ![a.png]({url})",
        "> words ![a.png]({url})",
        "## Title ![a.png]({url})",
        ":::toggle\nMore ![a.png]({url})\n:::",
        ":::callout\nMind ![a.png]({url})\n:::",
    ],
)
def test_an_image_beside_text_stays_an_image_however_often_it_is_written_back(written: str) -> None:
    readable = uuid.uuid4()
    text = written.format(url=f"/api/v1/attachments/{readable}/content")
    first = mcp_content.from_markdown(text, [readable])
    once = mcp_content.to_markdown(copy.deepcopy(first), {}, {})
    assert json.dumps(first).count('"type": "image"') == 1
    again = mcp_content.from_markdown(once, [readable])
    assert json.dumps(again).count('"type": "image"') == 1
    assert mcp_content.to_markdown(copy.deepcopy(again), {}, {}) == once


def test_blocks_of_the_page_and_of_the_web_round_trip() -> None:
    round_trip(
        container({"type": "tableOfContents"}),
        container({"type": "breadcrumb"}),
        container({"type": "math", "attrs": {"expression": "\\frac{a}{b}\n+ 1"}}),
        container({"type": "embed", "attrs": {"url": "https://youtu.be/abc"}}),
        container(
            {
                "type": "bookmark",
                "attrs": {
                    "url": "https://example.org/a_b",
                    "title": "A *page*",
                    "description": "What it says",
                    "site": "",
                },
            }
        ),
        markdown=":::table-of-contents\n:::\n\n:::breadcrumb\n:::\n\n"
        "```math\n\\frac{a}{b}\n+ 1\n```\n\n"
        ":::embed\n[https://youtu.be/abc](https://youtu.be/abc)\n:::\n\n"
        ":::bookmark\n[A \\*page\\*](https://example.org/a_b)\n\nWhat it says\n:::\n",
    )


def test_only_a_secure_link_becomes_a_block_of_the_web() -> None:
    assert kinds(":::embed\nhttps://youtu.be/abc\n:::") == ["embed"]
    assert kinds(":::embed\n[x](javascript:alert)\n:::") == ["paragraph"]
    assert kinds(":::bookmark\n[x](http://example.org)\n:::") == ["paragraph"]
    assert kinds(":::bookmark\nTwo https://a.org links\n:::") == ["paragraph"]


TABS = """::::tabs
:::tab
Plan

First **step**

- one
- two
:::

:::tab
Costs

:::

:::tab empty
Text without a title
:::
::::"""


def test_tabs_are_read_and_written_back() -> None:
    page = markdown_to_page_content(TABS)
    group = page["content"][0]["content"]
    tabs, inside = group[0]["content"]
    assert tabs["type"] == "tabs"
    titles = [tab["content"][0]["attrs"]["title"] for tab in inside["content"]]
    assert titles == ["Plan", "Costs", ""]
    written = page_content_to_markdown(page, directives=True)
    again = markdown_to_page_content(written)
    assert page_content_to_markdown(again, directives=True) == written
    assert written.count(":::tab") == 4
    # Elsewhere: titles in bold, then what each holds.
    plain = page_content_to_markdown(page)
    assert plain.startswith("**Plan**\n\nFirst **step**\n\n- one\n- two\n\n**Costs**")
    # A tab on its own, or tabs holding something else, leave their blocks.
    loose = markdown_to_page_content(":::tab\nAlone\n:::")
    assert loose["content"][0]["content"][0]["content"][0]["type"] == "paragraph"


def test_buttons() -> None:
    row = "syna://database/0b0f3c52-8a57-4d0c-9a56-5f2f4b1a3c11/new"
    rule = "syna://automation/0b0f3c52-8a57-4d0c-9a56-5f2f4b1a3c11"
    template = f"{row}/6d1f3c52-8a57-4d0c-9a56-5f2f4b1a3c99"
    for url in ("https://example.org/plan", row, template, rule):
        markdown = f":::button\n[Open it]({url})\n:::"
        page = mcp_content.from_markdown(markdown)
        block = page["content"][0]["content"][0]["content"][0]
        assert block == {"type": "button", "attrs": {"label": "Open it", "url": url}}
        database = document.button_database(block)
        known = {database: "Tasks"} if database else {}
        assert mcp_content.to_markdown(page, {}, known).strip() == markdown
    # The id of a database the reader may not see is not shown.
    hidden = mcp_content.from_markdown(f":::button\n[New]({row})\n:::")
    assert "syna://" not in mcp_content.to_markdown(hidden, {}, {})
    # Never another scheme, and never a link in ordinary text.
    for bad in ("[x](javascript:alert(1))", "words"):
        page = mcp_content.from_markdown(f":::button\n{bad}\n:::")
        assert not any(node["type"] == "button" for node in document.nodes(page))
    page = mcp_content.from_markdown(f"See [this]({row})")
    assert "syna://" not in mcp_content.to_markdown(page, {}, {})


def test_the_filter_of_a_dashboard_round_trips_inside_and_outside_columns() -> None:
    person = str(uuid.uuid4())
    chosen = {"dates": "2026-01-01..2026-01-31", "person": person}
    round_trip(
        container({"type": "databaseFilter", "attrs": {"dates": "this_month", "person": "me"}}),
        columns(
            [container({"type": "databaseFilter", "attrs": chosen})],
            [container({"type": "databaseFilter", "attrs": {"dates": "", "person": ""}})],
        ),
    )
    assert ":::database-filter dates=this_month person=me\n:::" in round_trip(
        container({"type": "databaseFilter", "attrs": {"dates": "this_month", "person": "me"}})
    )


def test_a_filter_of_the_page_keeps_only_periods_and_people() -> None:
    read = markdown_to_page_content(":::database-filter dates=sometime person=anyone\n:::\n")
    block = read["content"][0]["content"][0]["content"][0]
    assert block == {"type": "databaseFilter", "attrs": {"dates": "", "person": ""}}
