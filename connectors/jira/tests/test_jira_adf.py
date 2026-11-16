import pytest
from syna_connector_jira.adf import adf_to_markdown


def doc(*content: dict) -> dict:
    return {"type": "doc", "version": 1, "content": list(content)}


def text(value: str, *marks: str, **link: str) -> dict:
    node: dict = {"type": "text", "text": value}
    all_marks = [{"type": mark} for mark in marks]
    if link:
        all_marks.append({"type": "link", "attrs": link})
    if all_marks:
        node["marks"] = all_marks
    return node


def para(*content: dict) -> dict:
    return {"type": "paragraph", "content": list(content)}


def item(*content: dict) -> dict:
    return {"type": "listItem", "content": list(content)}


def cell(kind: str, value: str) -> dict:
    return {"type": kind, "attrs": {}, "content": [para(text(value))]}


CASES = [
    pytest.param(doc(para(text("Plain words."))), "Plain words.", id="paragraph"),
    pytest.param(
        doc(
            {"type": "heading", "attrs": {"level": 2}, "content": [text("Steps")]},
            para(text("First.")),
            para(text("Second.")),
        ),
        "## Steps\n\nFirst.\n\nSecond.",
        id="heading-and-paragraphs",
    ),
    pytest.param(
        doc(
            para(
                text("bold", "strong"),
                text(" and "),
                text("italic ", "em"),
                text("gone", "strike"),
                text(" "),
                text("x = 1", "code"),
                text(" "),
                text("underlined", "underline"),
            )
        ),
        "**bold** and *italic* ~~gone~~ `x = 1` underlined",
        id="marks",
    ),
    pytest.param(
        doc(para(text("the docs", href="https://example.com/docs"), text(" now"))),
        "[the docs](https://example.com/docs) now",
        id="link",
    ),
    pytest.param(
        doc(
            para(
                text("Ask "),
                {"type": "mention", "attrs": {"id": "557058:ada", "text": "@Ada Lovelace"}},
                text(" or "),
                {"type": "mention", "attrs": {"id": "557058:grace", "text": "Grace"}},
                text(" "),
                {"type": "emoji", "attrs": {"shortName": ":thumbsup:", "text": "👍"}},
            )
        ),
        "Ask @Ada Lovelace or @Grace 👍",
        id="mentions-and-emoji",
    ),
    pytest.param(
        doc(
            {
                "type": "bulletList",
                "content": [
                    item(para(text("one"))),
                    item(
                        para(text("two")),
                        {
                            "type": "orderedList",
                            "attrs": {"order": 3},
                            "content": [item(para(text("three"))), item(para(text("four")))],
                        },
                    ),
                ],
            }
        ),
        "- one\n- two\n  3. three\n  4. four",
        id="nested-lists",
    ),
    pytest.param(
        doc(
            {
                "type": "taskList",
                "attrs": {"localId": "t"},
                "content": [
                    {"type": "taskItem", "attrs": {"state": "DONE"}, "content": [text("ship")]},
                    {"type": "taskItem", "attrs": {"state": "TODO"}, "content": [text("tell")]},
                ],
            }
        ),
        "- [x] ship\n- [ ] tell",
        id="task-list",
    ),
    pytest.param(
        doc(
            {
                "type": "codeBlock",
                "attrs": {"language": "python"},
                "content": [{"type": "text", "text": "def f():\n    return 1"}],
            }
        ),
        "```python\ndef f():\n    return 1\n```",
        id="code-block",
    ),
    pytest.param(
        doc({"type": "codeBlock", "content": [{"type": "text", "text": "a ``` b"}]}),
        "````\na ``` b\n````",
        id="code-block-with-fence",
    ),
    pytest.param(
        doc(
            {"type": "blockquote", "content": [para(text("Quoted.")), para(text("Twice."))]},
            {"type": "rule"},
            {"type": "panel", "attrs": {"panelType": "warning"}, "content": [para(text("Hot."))]},
        ),
        "> Quoted.\n>\n> Twice.\n\n---\n\n> **Warning:** Hot.",
        id="quote-rule-panel",
    ),
    pytest.param(
        doc(
            {
                "type": "table",
                "content": [
                    {
                        "type": "tableRow",
                        "content": [cell("tableHeader", "Name"), cell("tableHeader", "Value")],
                    },
                    {
                        "type": "tableRow",
                        "content": [cell("tableCell", "a|b"), cell("tableCell", "1")],
                    },
                    {"type": "tableRow", "content": [cell("tableCell", "only")]},
                ],
            }
        ),
        "| Name | Value |\n| --- | --- |\n| a\\|b | 1 |\n| only |  |",
        id="table",
    ),
    pytest.param(
        doc(
            para(
                text("Due "),
                {"type": "date", "attrs": {"timestamp": "1772323200000"}},
                text(" "),
                {"type": "status", "attrs": {"text": "In review", "color": "blue"}},
                text(" see "),
                {"type": "inlineCard", "attrs": {"url": "https://acme.atlassian.net/browse/X-1"}},
                text("line"),
                {"type": "hardBreak"},
                text("break"),
            )
        ),
        "Due 2026-03-01 [In review] see <https://acme.atlassian.net/browse/X-1>line\nbreak",
        id="inline-nodes",
    ),
    pytest.param(
        doc(
            {
                "type": "mediaSingle",
                "content": [
                    {"type": "media", "attrs": {"id": "m1", "type": "file", "alt": "a.png"}}
                ],
            },
            {
                "type": "mediaGroup",
                "content": [{"type": "media", "attrs": {"id": "m2", "type": "file"}}],
            },
            {
                "type": "expand",
                "attrs": {"title": "Logs"},
                "content": [para(text("trace"))],
            },
        ),
        "[Attachment: a.png]\n\n[Attachment]\n\n**Logs**\n\ntrace",
        id="media-and-expand",
    ),
    pytest.param(
        doc(
            {
                "type": "layoutSection",
                "content": [
                    {"type": "layoutColumn", "content": [para(text("left"))]},
                    {"type": "futureNode", "attrs": {"x": 1}, "content": [text("kept")]},
                ],
            },
            {"type": "extension", "attrs": {"extensionKey": "macro"}},
        ),
        "left\n\nkept",
        id="unknown-and-layout-nodes",
    ),
    pytest.param(None, "", id="missing"),
    pytest.param("h1. Wiki markup stays text", "h1. Wiki markup stays text", id="string"),
    pytest.param(doc(), "", id="empty-document"),
]


@pytest.mark.parametrize(("document", "markdown"), CASES)
def test_adf_becomes_markdown(document, markdown):
    assert adf_to_markdown(document) == markdown


def test_no_json_reaches_the_text():
    document = doc({"type": "brandNewBlock", "attrs": {"secret": "attr"}})
    assert adf_to_markdown(document) == ""
