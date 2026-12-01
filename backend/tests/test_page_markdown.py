"""Markdown to page content and back."""

from typing import Any

from syna.pages import document
from syna.pages.markdown import (
    Image,
    markdown_to_page_content,
    page_content_to_markdown,
)

REALISTIC = """# Launch plan

The launch moves to **March 12**, see the [tracker](https://example.com/t?id=4&x=1).
Owners confirm *by Friday*; ~~February~~ is off the table.

## Tasks

- [x] Draft the announcement
- [ ] Review pricing with `finance`
- Coordinate with partners
  - Acme
  - Globex, who asked for **early _access_**

1. Freeze the code
2. Run the migration
3. Announce

> Ship small, ship often.
> Then measure.

```python
def launch(day: str) -> None:
    print(f"launching on {day}")
```

| Owner | Area | Status |
|---|---|---|
| Ada | Backend | done |
| Bob | Web \\| mobile | *late* |

![Architecture](https://example.com/arch.png)

---

Escaped characters stay text: 2 * 3 = 6, a_b_c, [not a link], <b>no html</b> and 1. not a list.
"""


def _without_ids(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_ids(item)
            for key, item in value.items()
            if not (key == "attrs" and isinstance(item, dict) and set(item) == {"id"})
        }
    if isinstance(value, list):
        return [_without_ids(item) for item in value]
    return value


def _blocks(content: dict) -> list[dict]:
    return [container["content"][0] for container in content["content"][0]["content"]]


def test_a_realistic_document_survives_a_round_trip() -> None:
    content = markdown_to_page_content(REALISTIC)
    markdown = page_content_to_markdown(content)
    again = markdown_to_page_content(markdown)

    assert _without_ids(again) == _without_ids(content)
    assert page_content_to_markdown(again) == markdown


def test_text_that_starts_like_a_list_stays_text() -> None:
    lines = ["1. Front view", "12) Back", "- Side", "# Top"]
    content = {
        "type": "doc",
        "content": [
            {
                "type": "blockGroup",
                "content": [
                    {
                        "type": "blockContainer",
                        "attrs": {"id": "a"},
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": t}]}
                        ],
                    }
                    for t in lines
                ],
            }
        ],
    }
    markdown = page_content_to_markdown(content)
    assert markdown == "1\\. Front view\n\n12\\) Back\n\n\\- Side\n\n\\# Top\n"
    again = _blocks(markdown_to_page_content(markdown))
    assert [(b["type"], b["content"][0]["text"]) for b in again] == [
        ("paragraph", t) for t in lines
    ]


def test_blocks_and_marks() -> None:
    content = markdown_to_page_content(REALISTIC)
    blocks = _blocks(content)
    kinds = [block["type"] for block in blocks]

    assert kinds == [
        "heading",
        "paragraph",
        "heading",
        "checkListItem",
        "checkListItem",
        "bulletListItem",
        "numberedListItem",
        "numberedListItem",
        "numberedListItem",
        "quote",
        "codeBlock",
        "table",
        "image",
        "divider",
        "paragraph",
    ]
    assert blocks[0]["attrs"]["level"] == 1
    assert [block["attrs"]["checked"] for block in blocks[3:5]] == [True, False]
    assert blocks[10]["attrs"]["language"] == "python"
    assert blocks[12]["attrs"]["url"] == "https://example.com/arch.png"
    assert blocks[12]["attrs"]["name"] == "Architecture"

    paragraph = blocks[1]["content"]
    bold = next(node for node in paragraph if node.get("marks") == [{"type": "bold"}])
    assert bold["text"] == "March 12"
    link = next(node for node in paragraph if node.get("marks", [{}])[0].get("type") == "link")
    assert link["marks"][0]["attrs"]["href"] == "https://example.com/t?id=4&x=1"
    assert {"type": "hardBreak"} in paragraph

    partners = content["content"][0]["content"][5]
    nested = partners["content"][1]["content"]
    assert [child["content"][0]["type"] for child in nested] == ["bulletListItem"] * 2

    table = blocks[11]
    cells = [
        [cell["content"][0].get("content", [{}])[0].get("text") for cell in row["content"]]
        for row in table["content"]
    ]
    assert cells[0] == ["Owner", "Area", "Status"]
    assert cells[2][:2] == ["Bob", "Web | mobile"]

    last = "".join(node.get("text", "") for node in blocks[14]["content"])
    assert last.startswith("Escaped characters stay text: 2 * 3 = 6, a_b_c, [not a link], <b>no")


def test_the_content_is_a_valid_page_document() -> None:
    content = markdown_to_page_content(REALISTIC)
    doc = document.load(None)
    document.replace_content(doc, content)

    assert _without_ids(document.to_json(doc)) == _without_ids(content)
    assert "Draft the announcement" in document.plain_text(doc)


def test_unsafe_links_keep_only_their_text() -> None:
    content = markdown_to_page_content(
        "[click](javascript:alert(1)) [data](data:text/html,x) [ok](mailto:a@b.c) "
        "![x](file:///etc/passwd)"
    )
    nodes = _blocks(content)[0]["content"]

    hrefs = [mark["attrs"]["href"] for node in nodes for mark in node.get("marks", [])]
    assert hrefs == ["mailto:a@b.c"]


def test_wikilinks_and_embeds_go_through_the_resolvers() -> None:
    seen = []

    def link(target: str, wiki: bool) -> str | None:
        seen.append((target, wiki))
        return "/pages/1" if target.startswith("Note") else None

    def image(target: str, wiki: bool) -> Image | None:
        return Image("/api/v1/attachments/2/content", "pic.png") if target == "pic.png" else None

    content = markdown_to_page_content(
        "See [[Note]], [[Note#Part|that part]], [[Missing]] and `[[code]]`.\n\n![[pic.png]]",
        link=link,
        image=image,
        wikilinks=True,
    )
    blocks = _blocks(content)
    texts = [(node["text"], node.get("marks")) for node in blocks[0]["content"]]

    assert ("Note", [{"type": "link", "attrs": {"href": "/pages/1"}}]) in texts
    assert ("that part", [{"type": "link", "attrs": {"href": "/pages/1"}}]) in texts
    assert ("[[code]]", [{"type": "code"}]) in texts
    assert any(text.startswith(", Missing and") for text, _ in texts)
    assert blocks[1]["type"] == "image"
    assert blocks[1]["attrs"]["url"] == "/api/v1/attachments/2/content"
    assert ("Missing", True) in seen


def test_empty_markdown_makes_one_empty_paragraph() -> None:
    content = markdown_to_page_content("")

    assert [block["type"] for block in _blocks(content)] == ["paragraph"]
    assert page_content_to_markdown(content) == ""
    assert page_content_to_markdown(None) == ""
