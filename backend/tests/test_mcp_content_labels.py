"""Labels of references written to Markdown and read back."""

import uuid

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


def _page_with(*inline: dict) -> dict:
    markdown = "x"
    page = content.from_markdown(markdown)
    # Reuse the container shape of a real page: replace the paragraph's inline content.
    paragraph = page["content"][0]["content"][0]["content"][0]
    paragraph["content"] = list(inline)
    return page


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


def test_a_struck_reference_keeps_the_strike_across_the_next_word() -> None:
    target = uuid.uuid4()
    uri = f"syna://page/{target}"
    strike = [{"type": "strike"}]
    page = _page_with(
        {
            "type": document.PAGE_MENTION,
            "attrs": {document.MENTION_ATTRIBUTE: str(target)},
            "marks": strike,
        },
        {"type": "text", "text": " cancelled", "marks": strike},
    )
    markdown = content.to_markdown(page, {}, {target: "Plan"})
    assert markdown == f"~~[Plan]({uri}) cancelled~~\n"


def test_an_image_in_a_reference_label_is_kept() -> None:
    target = uuid.uuid4()
    uri = f"syna://page/{target}"
    page = content.from_markdown(f"[![chart](https://example.com/c.png) Plan]({uri})")
    kinds = [block["content"][0]["type"] for group in page["content"] for block in group["content"]]
    assert document.PAGE_MENTION in str(page)
    assert "image" in kinds
