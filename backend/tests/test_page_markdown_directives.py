"""Toggle lists, callouts and columns survive Markdown: blocks, Markdown, blocks again."""

import copy
import json
import uuid
from typing import Any

from syna.mcp import content as mcp_content
from syna.pages import document
from syna.pages.markdown import markdown_to_page_content, page_content_to_markdown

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


def callout(*inline: dict | str, children: list[dict] | None = None, tone: str = "note") -> dict:
    nodes = [text(part) if isinstance(part, str) else part for part in inline]
    content: dict[str, Any] = {"type": "callout", "attrs": {"tone": tone}}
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
