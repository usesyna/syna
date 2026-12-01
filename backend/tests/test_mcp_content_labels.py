"""Labels of references written to Markdown and read back."""

import uuid

import pytest

from syna.mcp import content
from syna.pages import document


def _texts(node: object) -> list[str]:
    if isinstance(node, dict):
        found = [node["text"]] if node.get("type") == "text" else []
        for value in node.values():
            found += _texts(value)
        return found
    if isinstance(node, list):
        return [text for item in node for text in _texts(item)]
    return []


def test_a_view_name_with_a_line_break_stays_one_link() -> None:
    database, view = uuid.uuid4(), uuid.uuid4()
    page = content.from_markdown("x")
    page["content"][0]["content"][0]["content"] = [
        {
            "type": document.DATABASE_VIEW_BLOCK,
            "attrs": {
                document.DATABASE_ATTRIBUTE: str(database),
                document.VIEW_ATTRIBUTE: str(view),
            },
        }
    ]
    markdown = content.to_markdown(
        page, {}, {database: "Budget"}, views={(database, view): "Q1\n\nSalary bands"}
    )
    assert "\n" not in markdown.strip()
    assert markdown.startswith("[Q1 Salary bands](")
    assert "Salary" not in "".join(_texts(content.from_markdown(markdown)))


@pytest.mark.parametrize(("prefix", "label"), [("", "Plan"), ("a", "Plan"), ("a", "**Plan**")])
def test_a_struck_reference_keeps_the_strike_across_the_next_word(prefix: str, label: str) -> None:
    target = uuid.uuid4()
    uri = f"syna://page/{target}"
    source = f"~~{prefix}[{label}]({uri}) cancelled~~"
    page = content.from_markdown(source)
    markdown = content.to_markdown(page, {}, {target: "Plan"})
    assert markdown == source + "\n"
    restored = content.from_markdown(markdown)
    runs = restored["content"][0]["content"][0]["content"][0]["content"]
    assert runs[-2]["type"] == document.PAGE_MENTION
    assert runs[-1]["text"] == " cancelled"
    assert all({"type": "strike"} in run["marks"] for run in runs)


def test_an_image_in_a_reference_label_is_kept() -> None:
    target = uuid.uuid4()
    uri = f"syna://page/{target}"
    page = content.from_markdown(
        f"[![chart](https://example.com/c.png) Plan ![map](https://example.com/m.png)]({uri})"
    )
    first, paragraph, last = [block["content"][0] for block in page["content"][0]["content"]]
    assert first["type"] == last["type"] == "image"
    assert [first["attrs"]["name"], last["attrs"]["name"]] == ["chart", "map"]
    assert paragraph["content"] == [
        {"type": document.PAGE_MENTION, "attrs": {document.MENTION_ATTRIBUTE: str(target)}}
    ]


@pytest.mark.parametrize("separator", ["", "\r\n", "\n", "\r", "\x85", "\u2028", "\u2029"])
def test_reference_labels_preserve_horizontal_spacing(separator: str) -> None:
    target = uuid.uuid4()
    uri = f"syna://page/{target}"
    page = content.from_markdown(f"[Plan]({uri})")
    title = f"A  B{separator}C\tD"
    expected = "A  B C\tD" if separator else "A  BC\tD"
    assert content.to_markdown(page, {}, {target: title}) == f"[{expected}]({uri})\n"
