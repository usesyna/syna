"""The texts of Confluence and Jira as pages and comments of Syna.

Every page made here also goes through the document the server stores, so a shape the editor
would refuse fails whatever the test is about. All the texts are invented.
"""

import json
import re
import time
import urllib.parse
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from pycrdt import Doc

from syna.atlassian_import.model import Text
from syna.atlassian_import.text import (
    Converted,
    File,
    Json,
    Person,
    comment_parts,
    convert,
    macros,
    to_comment,
    to_page,
)
from syna.atlassian_import.text.properties import Report, page_properties, report_of
from syna.comments.schemas import MAX_BODY_CHARACTERS, MAX_BODY_NODES, CommentWrite
from syna.pages import document

PLAN, HOME, ROW, ADA, THREAD, REPORT = (str(uuid.UUID(int=number)) for number in range(1, 7))
WIKI = "https://wiki.example.com/confluence"


@pytest.fixture(autouse=True)
def _clean_state() -> None:
    """Nothing here touches the database: there is nothing to empty between tests."""


class Site:
    """A small Confluence that was imported: one page, some files, two people, one issue."""

    base_url: str | None = WIKI
    pages = {("DOC", "Plan"): PLAN, (None, "Plan"): PLAN, ("DOC", ""): HOME}
    contents = {"4242": PLAN}
    people = {"key-ada": Person(ADA, "Ada"), "bruno": Person(None, "Bruno Neri")}
    names = ("shot.png", "flow.png", "deck.pdf", "clip.mp4", "talk.mp3", "budget.xlsx")
    bodies: Mapping[str, Text] = {}
    databases: Mapping[str, str] = {}

    def __init__(self, **changes: Any) -> None:
        self.asked: list[Any] = []
        for name, value in changes.items():
            setattr(self, name, value)

    def page(self, space_key: str | None, title: str) -> str | None:
        found = self.pages.get((space_key, title))
        return f"/pages/{found}" if found else None

    def content(self, content_id: str) -> str | None:
        found = self.contents.get(content_id)
        return f"/pages/{found}" if found else None

    def attachment(
        self,
        name: str,
        *,
        space_key: str | None = None,
        page_title: str | None = None,
        content_id: str | None = None,
    ) -> File | None:
        self.asked.append((name, space_key, page_title, content_id))
        return File(file_url(name), name) if name in self.names else None

    def files(
        self, *, space_key: str | None = None, page_title: str | None = None
    ) -> Sequence[File]:
        return [File(file_url(name), name) for name in self.names]

    def person(self, key_or_username: str) -> Person | None:
        return self.people.get(key_or_username)

    def issue(self, key: str) -> str | None:
        return f"/pages/{ROW}" if key == "OPS-7" else None

    def include(self, space_key: str | None, title: str, excerpt: str | None) -> Text | None:
        return self.bodies.get(title)

    def thread(self, marker: str) -> str | None:
        return THREAD if marker == "known" else None

    def database(self, kind: str, params: Mapping[str, str]) -> str | None:
        self.asked.append((kind, dict(params)))
        return self.databases.get(kind)


def file_url(name: str) -> str:
    return f"/api/v1/attachments/{uuid.uuid5(uuid.NAMESPACE_URL, name)}/content"


def convert_page(text: str, site: Site | None = None, kind: str = "storage", **options: Any) -> Any:
    """A page, checked to be one the server and the editor take as it is."""
    found = to_page(Text(kind, text), site or Site(), seed="page", **options)
    doc: Doc[Any] = Doc()
    document.replace_content(doc, found.content)
    assert document.derive(doc)[1] == found.content
    ids = [node["attrs"]["id"] for node in nodes(found.content) if "id" in node.get("attrs", {})]
    assert len(ids) == len(set(ids))
    for table in nodes(found.content, "table"):
        grid(table)
    return found


def wiki(text: str, site: Site | None = None) -> Converted:
    return convert_page(text, site, "wiki")


def nodes(node: Json, kind: str | None = None) -> list[Json]:
    found = [node] if kind in (None, node["type"]) else []
    for child in node.get("content") or []:
        found.extend(nodes(child, kind))
    return found


def one(found: Converted, kind: str) -> Json:
    (node,) = nodes(found.content, kind)
    return node


def grid(table: Json) -> list[list[str]]:
    """The cells of a table where they show; it fails when they do not make a full grid."""
    taken: dict[tuple[int, int], str] = {}
    for row, line in enumerate(table["content"]):
        column = 0
        for cell in line["content"]:
            while (row, column) in taken:
                column += 1
            for down in range(cell["attrs"]["rowspan"]):
                for right in range(cell["attrs"]["colspan"]):
                    assert (row + down, column + right) not in taken
                    taken[row + down, column + right] = words(cell)
    height, width = len(table["content"]), max(column for _, column in taken) + 1
    assert set(taken) == {(row, column) for row in range(height) for column in range(width)}
    return [[taken[row, column] for column in range(width)] for row in range(height)]


def words(node: Json) -> str:
    kind, attrs = node["type"], node.get("attrs") or {}
    if kind == "text":
        return str(node["text"])
    named = {"hardBreak": "\n", "pageMention": "[page]", "userMention": "[person]"}
    if kind in named:
        return named[kind]
    if kind == "dateMention":
        return f"[{attrs['date']}]"
    return "".join(words(child) for child in node.get("content") or [])


def outline(found: Converted) -> list[str]:
    """A line for each block, moved to the right as it is nested."""
    out: list[str] = []

    def block(node: Json, depth: int) -> None:
        kind = node["type"]
        if kind in ("columnList", "column"):
            out.append("  " * depth + kind)
            for child in node["content"]:
                block(child, depth + 1)
            return
        own, *group = node["content"]
        label = own["type"]
        if label == "heading":
            label = f"h{own['attrs']['level']}"
        text = own["attrs"].get("title", "") if label == "tab" else words(own)
        out.append("  " * depth + f"{label}: {text}".rstrip(": "))
        for child in group[0]["content"] if group else []:
            block(child, depth + 1)

    for child in found.content["content"][0]["content"]:
        block(child, 0)
    return out


def runs(node: Json) -> list[tuple[str, list[str]]]:
    """The runs of text with the names of their marks, and the value of those with one."""
    out = []
    for run in nodes(node, "text"):
        marks = []
        for mark in run.get("marks") or []:
            value = next(iter((mark.get("attrs") or {}).values()), None)
            marks.append(f"{mark['type']}={value}" if value else mark["type"])
        out.append((run["text"], marks))
    return out


def codes(found: Converted) -> set[str]:
    return {loss.code for loss in found.lost}


def macro(name: str, /, body: str | None = None, plain: str | None = None, **params: str) -> str:
    inside = "".join(
        f'<ac:parameter ac:name="{key.strip("_")}">{value}</ac:parameter>'
        for key, value in params.items()
    )
    if body is not None:
        inside += f"<ac:rich-text-body>{body}</ac:rich-text-body>"
    if plain is not None:
        inside += f"<ac:plain-text-body><![CDATA[{plain}]]></ac:plain-text-body>"
    return f'<ac:structured-macro ac:name="{name}">{inside}</ac:structured-macro>'


# --- Text -------------------------------------------------------------------


def test_an_empty_page_is_one_empty_paragraph():
    for text in ("", "   ", "<p></p>", "<p><br/></p>", "<p>&nbsp;</p>"):
        assert outline(convert_page(text)) == ["paragraph"]


def test_marks_and_their_colours():
    found = convert_page(
        "<p>a <strong>b <em>c</em></strong> <u>d</u> <s>e</s> <code>f</code> "
        '<span style="color: rgb(255,0,0);">g</span> '
        '<span style="background-color: #fff0b3;">h</span> '
        '<span style="color: rgb(51,51,51);">i</span></p>'
    )
    assert runs(found.content) == [
        ("a ", []),
        ("b ", ["bold"]),
        ("c", ["bold", "italic"]),
        (" ", []),
        ("d", ["underline"]),
        (" ", []),
        ("e", ["strike"]),
        (" ", []),
        ("f", ["code"]),
        (" ", []),
        ("g", ["textColor=red"]),
        (" ", []),
        ("h", ["backgroundColor=yellow"]),
        # The near black of the theme is the colour of any text.
        (" i", []),
    ]
    assert not found.lost


def test_the_same_page_converts_to_the_same_document():
    text = "<h1>One</h1><p>two</p>"
    assert convert_page(text).content == convert_page(text).content
    other = to_page(Text("storage", text), Site(), seed="another").content
    assert other != convert_page(text).content


def test_headings_keep_their_level_and_drop_the_bold():
    found = convert_page('<h2><strong>Two</strong></h2><h6 style="text-align: center;">Six</h6>')
    assert outline(found) == ["h2: Two", "h6: Six"]
    assert runs(found.content) == [("Two", []), ("Six", [])]
    assert nodes(found.content, "heading")[1]["attrs"]["textAlignment"] == "center"


def test_entities_and_spaces():
    found = convert_page("<p>caff&egrave; &amp; t&#232; &lt;b&gt; &unknown; a&nbsp;b\n   c</p>")
    assert outline(found) == ["paragraph: caffè & tè <b> &unknown; a b c"]


def test_superscript_and_subscript():
    found = convert_page("<p>x<sup>2</sup> H<sub>2</sub>O n<sup>th</sup></p>")
    assert outline(found) == ["paragraph: x² H₂O nth"]
    assert codes(found) == {"style.script"}


def test_an_indented_paragraph_goes_under_the_one_before():
    found = convert_page('<p>a</p><p style="margin-left: 30.0px;">b</p><p>c</p>')
    assert outline(found) == ["paragraph: a", "  paragraph: b", "paragraph: c"]


def test_lists_in_lists():
    found = convert_page(
        "<ul><li>a<ol><li>b</li><li><p>c</p><p>d</p></li></ol></li><ul><li>e</li></ul></ul>"
        '<ol start="4"><li>f</li></ol><ol><li>g</li></ol>'
    )
    assert outline(found) == [
        "bulletListItem: a",
        "  numberedListItem: b",
        "  numberedListItem: c",
        "    paragraph: d",
        "  bulletListItem: e",
        "numberedListItem: f",
        "paragraph",
        "numberedListItem: g",
    ]
    assert nodes(found.content, "numberedListItem")[2]["attrs"]["start"] == 4


def test_task_lists():
    found = convert_page(
        "<ac:task-list><ac:task><ac:task-id>1</ac:task-id><ac:task-status>complete"
        "</ac:task-status><ac:task-body>done</ac:task-body></ac:task>"
        "<ac:task><ac:task-status>incomplete</ac:task-status>"
        "<ac:task-body><span>to do</span><ac:task-list><ac:task><ac:task-body>inside"
        "</ac:task-body></ac:task></ac:task-list></ac:task-body></ac:task></ac:task-list>"
    )
    assert outline(found) == [
        "checkListItem: done",
        "checkListItem: to do",
        "  checkListItem: inside",
    ]
    assert [n["attrs"]["checked"] for n in nodes(found.content, "checkListItem")] == [
        True,
        False,
        False,
    ]


def test_quotes_and_rules():
    found = convert_page("<blockquote><p>a</p><p>b</p><ul><li>c</li></ul></blockquote><hr/>")
    assert outline(found) == ["quote: a\nb", "  bulletListItem: c", "divider"]


def test_preformatted_text_keeps_its_spaces():
    found = convert_page("<pre>\n  a\n    b &lt;c&gt;</pre>")
    assert words(one(found, "codeBlock")) == "  a\n    b <c>"


def test_blocks_inside_inline_elements():
    found = convert_page("<strong>a<ul><li>b</li></ul>c</strong>")
    assert outline(found) == ["paragraph: a", "bulletListItem: b", "paragraph: c"]
    assert [marks for _, marks in runs(found.content)] == [["bold"]] * 3


# --- Broken markup ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("<p>a<p>b", ["paragraph: a", "paragraph: b"]),
        ("<ul><li>a<li>b</ul>c", ["bulletListItem: a", "bulletListItem: b", "paragraph: c"]),
        ("a</p></div></strong>b", ["paragraph: ab"]),
        ("<p>1 < 2 && 3 > 2</p>", ["paragraph: 1 < 2 && 3 > 2"]),
        ("<p>a<!-- not\nthis -->b</p>", ["paragraph: ab"]),
        ("<p>a\x00\x0bb\ud800c</p>", ["paragraph: abc"]),
        ("<b><i>a</b>b</i>", ["paragraph: ab"]),
    ],
)
def test_broken_markup_loses_no_words(text: str, expected: list[str]):
    assert outline(convert_page(text)) == expected


def test_a_cdata_cut_in_two_is_one_text():
    found = convert_page(
        '<ac:structured-macro ac:name="code"><ac:plain-text-body>'
        "<![CDATA[if (a[b[0]]]]><![CDATA[> 1) x();]]></ac:plain-text-body></ac:structured-macro>"
    )
    assert words(one(found, "codeBlock")) == "if (a[b[0]]> 1) x();"


def test_a_stray_end_does_not_let_out_what_a_macro_holds():
    """An end of a cell inside a macro closes nothing: what a macro hid would come out."""
    cell = f"<table><tr><th>h</th></tr><tr><td>{macro('info', 'a</td>b</p>')}c</td></tr></table>"
    assert grid(one(convert_page(cell), "table")) == [["h"], ["ab\nc"]]
    guarded = convert_page(cell.replace("info", "show-if"))
    assert "b" not in "".join(text for text, _ in runs(guarded.content) if "[" not in text)
    # One that never ends keeps all that follows.
    assert "b" in words(convert_page("<p>a</p>" + macro("info", "§").split("§")[0] + "b").content)


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("storage", "<ul><li>a" * 3000),
        ("storage", "<table><tr><td>a" * 400),
        ("storage", macro("info", "§").split("§")[0] * 1500 + "a"),
        ("storage", "<" * 50_000),
        ("storage", "<!--" * 5000 + "<p a='" * 5000),
        ("storage", "<table>" + f"<tr>{'<td colspan="9999" rowspan="0">a</td>' * 30}</tr>" * 30),
        ("wiki", "*" * 9000 + " a"),
        ("wiki", "*a " * 9000),
        ("wiki", "{{a " * 9000),
        ("wiki", "{panel:title=a}" * 2000 + "a" + "{panel}" * 2000),
        ("wiki", "{color:red}*_-+" * 4000),
    ],
)
def test_no_text_stops_the_import(kind: str, text: str):
    started = time.perf_counter()
    found = convert_page(text, kind=kind)
    assert time.perf_counter() - started < 10
    assert "text.failed" not in codes(found)


def test_a_bug_of_ours_still_gives_the_words(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(convert.Converter, "tree", lambda self, text: 1 / 0)
    found = convert_page("<p>one &amp; <b>two</b></p><p>three</p>")
    assert outline(found) == ["paragraph: one & two\nthree"]
    assert codes(found) == {"text.failed"}


# --- Tables -----------------------------------------------------------------


def test_a_table_with_merged_cells_colours_and_widths():
    found = convert_page(
        '<table><colgroup><col style="width: 100.0px;"/><col style="width: 200.0px;"/></colgroup>'
        '<tbody><tr><th>A</th><th data-highlight-colour="#e3fcef">B</th></tr>'
        '<tr><td rowspan="2">1</td><td style="text-align: right;">2</td></tr>'
        '<tr><td>3</td></tr><tr><td colspan="2">4</td></tr></tbody></table>'
    )
    table = one(found, "table")
    assert grid(table) == [["A", "B"], ["1", "2"], ["1", "3"], ["4", "4"]]
    head = nodes(table, "tableHeader")
    assert [cell["attrs"]["backgroundColor"] for cell in head] == ["default", "green"]
    assert [cell["attrs"]["colwidth"] for cell in head] == [[100], [200]]
    cells = nodes(table, "tableCell")
    assert cells[1]["attrs"]["textAlignment"] == "right"
    assert cells[3]["attrs"]["colwidth"] == [100, 200]
    assert not found.lost


def test_a_table_the_editor_would_repair_is_a_grid_already():
    found = convert_page(
        "<table><tr><td>a</td><td>b</td><td>c</td></tr><tr><td>d</td></tr><tr></tr>"
        '<tr><td colspan="7" rowspan="9">e</td></tr></table>'
    )
    # Four of the seven columns of the last cell, and the empty row, are nowhere to be seen.
    assert grid(one(found, "table")) == [["a", "b", "c"], ["d", "", ""], ["e", "e", "e"]]


def test_an_empty_row_still_counts_for_the_cells_above():
    found = convert_page(
        '<table><tr><td rowspan="2">a</td><td>b</td></tr><tr></tr>'
        "<tr><td>c</td><td>d</td></tr></table>"
    )
    assert grid(one(found, "table")) == [["a", "b"], ["c", "d"]]


def test_blocks_in_a_cell_become_its_lines():
    found = convert_page(
        "<table><tr><th>x</th></tr><tr><td><p>a</p><ul><li>b</li><li>c<ol><li>d</li></ol></li>"
        '</ul><p><ac:image><ri:attachment ri:filename="shot.png"/></ac:image></p></td></tr></table>'
    )
    assert grid(one(found, "table"))[1] == [
        "a\n• b\n• c\n\u00a0\u00a0\u00a01. d\nshot.png",
    ]
    # A cell shows no picture: its name is there and the picture is under the table.
    assert outline(found)[1] == "image"
    assert {loss.detail["block"] for loss in found.lost} == {"image", "list"}


def test_a_table_in_a_table_keeps_its_words():
    inner = "<table><tr><td>b</td><td>c</td></tr><tr><td>d</td><td>e</td></tr></table>"
    found = convert_page(f"<table><tr><th>a</th></tr><tr><td>{inner}</td></tr></table>")
    assert grid(one(found, "table")) == [["a"], ["b | c\nd | e"]]
    assert codes(found) == {"table.nested"}


def test_a_table_used_as_a_layout_becomes_columns():
    found = convert_page(
        f"<table><tr><td>{macro('info', '<p>a</p>')}</td><td><p>b</p></td></tr></table>"
    )
    assert outline(found) == [
        "columnList",
        "  column",
        "    callout: a",
        "  column",
        "    paragraph: b",
    ]
    assert codes(found) == {"table.as_layout"}


# --- Layouts ----------------------------------------------------------------


def test_layouts():
    def section(kind: str, *cells: str) -> str:
        inside = "".join(f"<ac:layout-cell>{cell}</ac:layout-cell>" for cell in cells)
        return f'<ac:layout-section ac:type="{kind}">{inside}</ac:layout-section>'

    found = convert_page(
        f"<ac:layout>{section('single', '<p>a</p>')}"
        f"{section('two_left_sidebar', '<p>b</p>', '')}</ac:layout>"
    )
    assert outline(found) == [
        "paragraph: a",
        "columnList",
        "  column",
        "    paragraph: b",
        "  column",
        "    paragraph",
    ]
    assert [column["attrs"]["width"] for column in nodes(found.content, "column")] == [0.6, 1.4]


def test_columns_in_columns_come_one_after_the_other():
    inner = macro("section", macro("column", "<p>a</p>") + macro("column", "<p>b</p>"))
    found = convert_page(
        macro("section", macro("column", inner) + macro("column", "<p>c</p>", width="20%"))
    )
    assert outline(found) == [
        "columnList",
        "  column",
        "    paragraph: a",
        "    paragraph: b",
        "  column",
        "    paragraph: c",
    ]
    assert codes(found) == {"layout.nested"}


# --- Links ------------------------------------------------------------------


def link(target: str, body: str = "", anchor: str = "") -> str:
    where = f' ac:anchor="{anchor}"' if anchor else ""
    return f"<p><ac:link{where}>{target}{body}</ac:link></p>"


def test_a_link_that_reads_as_its_page_is_a_mention():
    plan = '<ri:page ri:space-key="DOC" ri:content-title="Plan"/>'
    said = "<ac:plain-text-link-body><![CDATA[Plan]]></ac:plain-text-link-body>"
    for text in (link(plan), link(plan, said)):
        found = convert_page(text)
        assert one(found, "pageMention")["attrs"] == {"pageId": PLAN}
        assert found.links[0] == ("page", "DOC:Plan", f"/pages/{PLAN}")


def test_the_space_in_a_label_stays_around_the_mention():
    found = convert_page(
        '<p>the<ac:link><ri:page ri:content-title="Plan"/><ac:plain-text-link-body>'
        "<![CDATA[\u00a0Plan]]></ac:plain-text-link-body></ac:link> page</p>"
    )
    assert outline(found) == ["paragraph: the [page] page"]


def test_a_link_with_words_of_its_own_is_a_link():
    body = "<ac:link-body>the <em>plan</em></ac:link-body>"
    found = convert_page(link('<ri:page ri:content-title="Plan"/>', body, anchor="Costs"))
    assert runs(found.content) == [
        ("the ", [f"link=/pages/{PLAN}"]),
        ("plan", ["italic", f"link=/pages/{PLAN}"]),
    ]
    assert codes(found) == {"link.anchor"}


def test_a_link_to_a_page_that_is_not_there_is_its_title():
    found = convert_page(link('<ri:page ri:content-title="Gone"/>'))
    assert runs(found.content) == [("Gone", [])]
    assert found.lost == [("link.missing", {"to": "page", "count": 1}, "missing")]


@pytest.mark.parametrize(
    ("target", "text", "href"),
    [
        ('<ri:blog-post ri:content-title="Plan" ri:posting-day="2020/01/02"/>', "[page]", None),
        ('<ri:content-entity ri:content-id="4242"/>', "4242", f"/pages/{PLAN}"),
        ('<ri:space ri:space-key="DOC"/>', "DOC", f"/pages/{HOME}"),
        ('<ri:attachment ri:filename="deck.pdf"/>', "deck.pdf", file_url("deck.pdf")),
        ('<ri:url ri:value="https://example.com/a?b=1&amp;c=2"/>', None, None),
        ('<ri:shortcut ri:key="GOOGLE" ri:parameter="syna"/>', "syna@GOOGLE", None),
        ('<ri:user ri:userkey="key-ada"/>', "[person]", None),
        ('<ri:user ri:username="bruno"/>', "@Bruno Neri", None),
        ('<ri:user ri:userkey="key-unknown"/>', None, None),
    ],
)
def test_every_kind_of_target(target: str, text: str | None, href: str | None):
    found = convert_page(link(target))
    shown = words(found.content)
    if "ri:url" in target:
        assert runs(found.content) == [
            ("https://example.com/a?b=1&c=2", ["link=https://example.com/a?b=1&c=2"])
        ]
    elif "key-unknown" in target:
        # The key of an account says nothing to who reads, and is not shown.
        assert shown
        assert "key-unknown" not in shown
        assert codes(found) == {"user.unknown"}
    else:
        assert shown == text
    if href:
        assert runs(found.content)[0][1] == [f"link={href}"]


def test_a_file_of_another_page():
    site = Site()
    convert_page(
        link(
            '<ri:attachment ri:filename="deck.pdf">'
            '<ri:page ri:space-key="DOC" ri:content-title="Plan"/></ri:attachment>'
        ),
        site,
    )
    assert site.asked == [("deck.pdf", "DOC", "Plan", None)]


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        (f"{WIKI}/display/DOC/Plan", f"/pages/{PLAN}"),
        ("/confluence/display/DOC/Plan#Plan-Costs", f"/pages/{PLAN}"),
        (f"{WIKI}/pages/viewpage.action?pageId=4242", f"/pages/{PLAN}"),
        (f"{WIKI}/pages/viewpage.action?spaceKey=DOC&amp;title=Plan", f"/pages/{PLAN}"),
        (f"{WIKI}/spaces/DOC/pages/4242/Plan", f"/pages/{PLAN}"),
        (f"{WIKI}/download/attachments/4242/deck.pdf?version=1", file_url("deck.pdf")),
        # Not imported: the address of the old site, for as long as it answers.
        (f"{WIKI}/display/DOC/Gone", f"{WIKI}/display/DOC/Gone"),
        ("https://example.com/x", "https://example.com/x"),
        ("mailto:ada@example.com", "mailto:ada@example.com"),
        ("javascript:alert(1)", None),
        ("#Costs", None),
    ],
)
def test_addresses_written_by_hand(address: str, expected: str | None):
    found = convert_page(f'<p><a href="{address}">words</a></p>')
    assert runs(found.content) == [("words", [f"link={expected}"] if expected else [])]


def test_a_link_around_a_status_keeps_the_status():
    found = convert_page(
        f'<p><a href="https://example.com">{macro("status", title="ok", colour="Green")}</a></p>'
    )
    assert runs(found.content) == [
        ("ok", ["backgroundColor=green", "bold", "link=https://example.com"])
    ]


# --- Pictures and the small things ------------------------------------------


def test_images():
    found = convert_page(
        '<p>a<ac:image ac:width="250" ac:align="center" ac:title="A shot">'
        '<ri:attachment ri:filename="shot.png"/></ac:image>b</p>'
        '<ac:image ac:thumbnail="true"><ri:url ri:value="https://example.com/far.png"/></ac:image>'
    )
    assert outline(found) == ["paragraph: a", "image", "paragraph: b", "image"]
    near, far = (node["attrs"] for node in nodes(found.content, "image"))
    assert near["url"] == file_url("shot.png")
    assert (near["previewWidth"], near["textAlignment"], near["caption"]) == (
        250,
        "center",
        "A shot",
    )
    assert (far["url"], far["previewWidth"]) == ("https://example.com/far.png", 300)


def test_an_image_that_is_not_there_says_its_name():
    text = '<ac:image><ri:attachment ri:filename="lost.png"/></ac:image>'
    assert outline(convert_page(text)) == ["paragraph: [Image not found: lost.png]"]
    italian = convert_page(text, language="it")
    assert outline(italian) == ["paragraph: [Immagine non trovata: lost.png]"]
    assert codes(italian) == {"attachment.missing"}


def test_the_icons_of_the_site_are_no_pictures():
    icons = f"{WIKI}/images/icons"
    found = convert_page(
        f'<p>a<img src="{icons}/linkext7.gif"/> <img src="{icons}/emoticons/smile.png"/></p>'
    )
    assert outline(found) == ["paragraph: a 🙂"]
    # The arrow beside a link says nothing, and the report says it is gone.
    assert [(loss.code, loss.severity) for loss in found.lost] == [("image.address", "missing")]


_ICONS = {
    f'<ac:image><ri:url ri:value="{WIKI}/images/icons/emoticons/check.png"/></ac:image>': "✅",
    f'<ac:image><ri:url ri:value="{WIKI}/images/icons/emoticons/error.gif"/></ac:image>': "❌",
    f'<img src="{WIKI}/images/icons/emoticons/help_16.png"/>': "❓",
    '<img class="emoticon" src="/s/en/1/_/images/icons/emoticons/add.svg"/>': "\u2795",
    '<img src="/images/icons/emoticons/star_yellow.png?v=2"/>': "⭐",
    f'<img src="{WIKI}/images/icons/emoticons/hammock.png"/>': ":hammock:",
    '<img src="https://jira.example.com/jira/images/icons/priority_major.gif"/>': ":major:",
    '<img class="emoticon emoticon-cross" src="https://cdn.example.com/1.png"/>': "❌",
    '<img class="emoticon" src="https://cdn.example.com/1.png" alt="(party)"/>': "(party)",
    '<img src="https://cdn.example.com/emoji/64x64/2705.png" alt=":done:"/>': "✅",
    '<img src="https://pic.example.com/icon-warning-16x16.png" width="16"/>': "⚠️",
    '<ac:image ac:height="20"><ri:attachment ri:filename="greenTick.png"/></ac:image>': "✅",
    '<ac:emoticon ac:name="blue-star" ac:emoji-shortname=":cross_mark:"/>': "❌",
    '<ac:emoticon ac:name="blue-star" ac:emoji-shortname=":our_logo:"/>': ":our_logo:",
}


@pytest.mark.parametrize("icon", _ICONS)
@pytest.mark.parametrize(
    "place",
    [
        "<p>{}</p>",
        "<table><tbody><tr><td>{}</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></tbody></table>",
        "<ul><li><p>{}</p></li></ul>",
        "<pre>{}</pre>",
        "<details><summary>{}</summary></details>",
        '<p><a href="https://example.com">{}</a></p>',
    ],
)
def test_a_small_picture_is_the_sign_it_shows(place: str, icon: str):
    text = place.format(icon)
    for found in (convert_page(text), to_comment(Text("storage", text), Site())):
        assert _ICONS[icon] in json.dumps(found.content, ensure_ascii=False)
        assert not codes(found) - {"attachment.missing"}


def test_a_picture_that_is_no_sign_stays_a_picture():
    for text in (
        '<img src="https://pic.example.com/images/icons/plan.png"/>',
        '<img src="https://pic.example.com/check.png" width="400"/>',
        '<img src="https://pic.example.com/star.png"/>',
        '<img src="https://pic.example.com/emoji/2024.png"/>',
    ):
        assert outline(convert_page(text))[0].startswith("image"), text


@pytest.mark.parametrize(
    "place",
    [
        "{}",
        "<p>a {}</p>",
        "<table><tbody><tr><td>{}</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></tbody></table>",
        "<table><tbody><tr><th>{}</th></tr><tr><td><ul><li>{}</li></ul></td></tr></tbody></table>",
        "<table><caption>{}</caption><tbody><tr><td>b</td></tr></tbody></table>",
        "<h2>{}</h2>",
        "<ul><li>{}</li></ul>",
        "<pre>a {}</pre>",
        "<details><summary>{}</summary>b</details>",
        '<ac:link><ri:page ri:content-title="Plan"/><ac:link-body>{}</ac:link-body></ac:link>',
        '<ac:image><ri:attachment ri:filename="a.png"/><ac:caption>{}</ac:caption></ac:image>',
        '<ac:structured-macro ac:name="footnote"><ac:rich-text-body>{}</ac:rich-text-body>'
        "</ac:structured-macro>",
    ],
)
@pytest.mark.parametrize(
    "thing",
    [
        "<hr/>",
        '<time datetime="2024-05-06"/>',
        "<img/>",
        '<img src="data:image/png;base64,AAAA"/>',
        '<img src="/images/icons/linkext7.gif"/>',
        '<iframe src="https://example.com/f"></iframe>',
        '<input type="checkbox" checked="checked"/>',
        "<ac:emoticon/>",
        '<ac:link><ri:user ri:userkey="nobody"/></ac:link>',
        '<ac:structured-macro ac:name="toc"/>',
        '<ac:structured-macro ac:name="children"/>',
    ],
)
def test_what_holds_no_words_is_there_or_in_the_report(place: str, thing: str):
    def shown(found: Converted) -> str:
        return re.sub(r'"id": "[^"]*"', "", json.dumps(found.content))

    with_it, without = place.replace("{}", thing), place.replace("{}", "")
    for found, empty in (
        (convert_page(with_it), convert_page(without)),
        (
            to_comment(Text("storage", with_it), Site()),
            to_comment(Text("storage", without), Site()),
        ),
    ):
        assert shown(found) != shown(empty) or codes(found) - codes(empty)


def test_a_link_in_code_is_under_it():
    marker = '<ac:inline-comment-marker ac:ref="known">guide</ac:inline-comment-marker>'
    found = convert_page(
        f'<pre>git clone <a href="https://git.example.com/a.git">git.example.com/a.git</a>\n'
        f'see the <a href="https://docs.example.com/a?b=1&amp;c=2">{marker}</a> '
        '<a href="mailto:help@example.com">us</a></pre><p>after</p>'
    )
    assert outline(found) == [
        "codeBlock: git clone git.example.com/a.git\nsee the guide us",
        "paragraph: guide us",
        "paragraph: after",
    ]
    linked = [
        (name, marks) for name, marks in runs(found.content) if any("link" in m for m in marks)
    ]
    assert linked == [
        ("guide", ["link=https://docs.example.com/a?b=1&c=2"]),
        ("us", ["link=mailto:help@example.com"]),
    ]
    assert [(loss.code, loss.detail["count"]) for loss in found.lost] == [("link.no_place", 3)]
    assert len(found.links) == 3


def test_the_address_of_a_link_is_never_dropped():
    address = "https://docs.example.com/guide"
    link = f'<a href="{address}">guide</a>'
    picture = "<ac:image>{}<ac:caption><p>the {}</p></ac:caption></ac:image>"
    own = f'<ri:url ri:value="{WIKI}/images/icons/emoticons/check.png"/>'
    for text in (
        f"<pre>the {link}</pre>",
        f"<table><tbody><tr><td><pre>the {link}</pre></td><td>b</td></tr></tbody></table>",
        picture.format('<ri:attachment ri:filename="a.png"/>', link),
        picture.format(own, link),
        f'<p><a href="{address}"><time datetime="2024-05-06"/></a></p>',
        f'<map><area href="{address}" alt="guide"/></map>',
    ):
        for found in (convert_page(text), to_comment(Text("storage", text), Site())):
            assert address in json.dumps(found.content), text
            assert [link.href for link in found.links if link.kind == "web"].count(address) == 1


def test_the_caption_of_an_icon_stays():
    icon = f'<ri:url ri:value="{WIKI}/images/icons/emoticons/check.png"/>'
    found = convert_page(f"<ac:image>{icon}<ac:caption><p>Ready</p></ac:caption></ac:image>")
    assert outline(found) == ["paragraph: ✅ Ready"]


def test_a_button_of_a_form_is_no_word_of_the_page():
    form = '<form><input type="hidden" value="k"/><input type="submit" value="Go"/></form>'
    found = convert_page(macro("html", plain=form))
    assert outline(found) == ["paragraph: [Confluence macro not carried over: HTML]"]


def test_emoticons_dates_and_placeholders():
    found = convert_page(
        '<p><ac:emoticon ac:name="tick"/> <ac:emoticon ac:name="blue-star" '
        'ac:emoji-shortname=":rocket:" ac:emoji-fallback="🚀"/> <time datetime="2024-05-06"/> '
        "<ac:placeholder>Say who</ac:placeholder></p>"
    )
    assert outline(found) == ["paragraph: ✅ 🚀 [2024-05-06] Say who"]
    assert codes(found) == {"template.placeholder"}


def test_inline_comments_over_marks_and_elements():
    def marked(text: str, ref: str = "known") -> str:
        return f'<ac:inline-comment-marker ac:ref="{ref}">{text}</ac:inline-comment-marker>'

    found = convert_page(
        f"<p>a {marked('b <strong>c</strong>')}</p><ul><li>{marked('d')}</li></ul>"
        f"<p>{marked('e', 'other')}{marked('', 'empty')}</p>"
    )
    key = document.anchor_key(THREAD)
    assert runs(found.content) == [
        ("a ", []),
        ("b ", [f"{key}={THREAD}"]),
        ("c", ["bold", f"{key}={THREAD}"]),
        ("d", [f"{key}={THREAD}"]),
        ("e", []),
    ]
    # What no thread is known for is said as well; a marker with no words holds no passage.
    assert found.markers == ["known", "other"]


def test_the_new_editor_of_the_cloud():
    found = convert_page(
        '<ac:adf-extension><ac:adf-node type="panel"><ac:adf-attribute key="panel-type">note'
        "</ac:adf-attribute><ac:adf-content><p>a</p></ac:adf-content></ac:adf-node>"
        "<ac:adf-fallback><p>a</p></ac:adf-fallback></ac:adf-extension>"
        '<ac:adf-extension><ac:adf-node type="decision-list"><ac:adf-node type="decision-item">'
        "<ac:adf-content>b</ac:adf-content></ac:adf-node></ac:adf-node></ac:adf-extension>"
    )
    assert outline(found) == ["callout: a", "callout: b"]
    assert [n["attrs"]["tone"] for n in nodes(found.content, "callout")] == ["note", "decision"]


# --- Macros -----------------------------------------------------------------

# What a macro needs to show all it can.
_FULL: dict[str, dict[str, Any]] = {
    "anchor": {"params": {"_": "here"}},
    "button": {"params": {"label": "Go", "url": "https://example.com"}},
    "children": {},
    "date": {"params": {"date": "2024-05-06"}},
    "diagram": {"params": {"name": "flow"}},
    "excerpt_include": {"params": {"_": "Shared"}},
    "file": {"params": {"name": "deck.pdf"}},
    "image": {"params": {"src": "https://example.com/a.png"}},
    "include": {"params": {"_": "Shared"}},
    "jira": {"params": {"key": "OPS-7"}},
    "link": {"params": {"url": "https://example.com", "text": "a"}},
    "math": {"plain": "a^2"},
    "math_inline": {"plain": "a^2"},
    "redirect": {"params": {"location": "https://example.com"}},
    "report": {},
    "roadmap": {"params": {"source": urllib.parse.quote('{"lanes": [{"title": "a"}]}')}},
    "status": {"params": {"title": "a"}},
    "user": {"params": {"user": "bruno"}},
    "widget": {"params": {"url": "https://www.youtube.com/watch?v=abc"}},
}
_PLAIN = {"code", "csv", "html", "markdown", "source", "tasklist", "wiki", "hidden"}


@pytest.mark.parametrize("name", sorted(macros.MACROS))
def test_the_table_of_the_macros_says_what_happens(name: str):
    """The analyser promises what this table says: here is that it is kept."""
    spec = macros.MACROS[name]
    given = _FULL.get(spec.how)
    if given is None:
        given = {"plain": "<p>a</p>"} if spec.how in _PLAIN else {"body": "<p>a</p>"}
    if spec.how in ("section", "tabs"):
        inner = "column" if spec.how == "section" else "tab"
        given = {"body": macro(inner, "<p>a</p>", title="t")}
    call = macro(name, given.get("body"), given.get("plain"), **given.get("params", {}))
    if spec.how == "jira" and spec.options:
        call = macro(name, jql="project = OPS")
    if spec.title == "Create from Template":
        call = macro(name, buttonLabel="New")
    if spec.how in ("diagram", "source") and spec.outcome == "missing":
        call = macro(name, documentId="1")
    site = Site(
        bodies={"Shared": Text("storage", macro("excerpt", "<p>s</p>"))},
        databases=dict.fromkeys(
            [one.options.get("kind", "") for one in macros.MACROS.values()], REPORT
        ),
    )
    found = convert_page(f"<p>before</p>{call}<p>after</p>", site)
    lines = outline(found)
    assert (lines[0], lines[-1]) == ("paragraph: before", "paragraph: after")
    held = bool(given.get("body") or given.get("plain"))
    if spec.how != "widget" or spec.outcome == "same":
        assert dict(found.macros)[name] == macros.outcome(name, body=held)
        # What hides its words from everybody is not what it was once it has some.
        assert macros.outcome(name) == spec.outcome or spec.how == "hidden"
    said = [loss for loss in found.lost if loss.detail.get("macro") == name]
    assert bool(said) == (dict(found.macros)[name] != "same")
    (use, *_) = macros.macros_in(Text("storage", call))
    assert use.name == name


def test_boxes():
    found = convert_page(
        macro("info", "<p>a</p><ul><li>b</li></ul>", title="Title")
        + macro("note", "c")
        + macro("panel", "<p>d</p>", title="P", bgColor="#e3fcef")
        + macro("warning", "", title="only a title")
        + macro("tip", "")
    )
    assert outline(found) == [
        "callout: Title",
        "  paragraph: a",
        "  bulletListItem: b",
        "callout: c",
        "callout: P",
        "  paragraph: d",
        "callout: only a title",
    ]
    assert [(n["attrs"]["tone"], n["attrs"]["color"]) for n in nodes(found.content, "callout")] == [
        ("note", "blue"),
        ("warning", "amber"),
        ("note", "green"),
        ("warning", "red"),
    ]


def test_code():
    found = convert_page(
        macro("code", plain="\n  int a = 1;\n\n", language="java", title="Main.java")
        + macro("code", plain="x", language="js", collapse="true")
        + macro("noformat", plain="*raw*")
    )
    assert outline(found) == [
        "paragraph: Main.java",
        "codeBlock:   int a = 1;",
        "toggleListItem: Source",
        "  codeBlock: x",
        "codeBlock: *raw*",
    ]
    assert [n["attrs"]["language"] for n in nodes(found.content, "codeBlock")] == [
        "java",
        "javascript",
        "text",
    ]


def test_expand_and_quote():
    found = convert_page(macro("expand", "<p>a</p>", title="More") + macro("quote", "<p>b</p>"))
    assert outline(found) == ["toggleListItem: More", "  paragraph: a", "quote: b"]


@pytest.mark.parametrize(
    ("colour", "expected"),
    [("Green", "green"), ("Yellow", "yellow"), ("Red", "red"), ("Blue", "blue"), ("", "gray")],
)
def test_a_status_keeps_its_colour(colour: str, expected: str):
    found = convert_page(f"<p>a {macro('status', title='DONE', colour=colour)} b</p>")
    assert runs(found.content) == [
        ("a ", []),
        ("DONE", [f"backgroundColor={expected}", "bold"]),
        (" b", []),
    ]


def test_sections_and_columns():
    found = convert_page(
        macro(
            "section",
            f"<p>{macro('column', '<p>a</p>', width='25%')}</p>{macro('column', '<p>b</p>')}",
        )
    )
    assert outline(found) == [
        "columnList",
        "  column",
        "    paragraph: a",
        "  column",
        "    paragraph: b",
    ]
    assert [column["attrs"]["width"] for column in nodes(found.content, "column")] == [0.5, 1.5]


def test_lists_that_make_themselves():
    found = convert_page(
        macro("toc") + macro("children") + macro("children", depth="3") + macro("pagetree")
    )
    assert outline(found) == ["tableOfContents", "childPages", "childPages", "childPages"]
    assert [outcome for _, outcome in found.macros] == ["same", "same", "changed", "changed"]


def test_the_children_of_another_page_are_a_link_to_it():
    target = '<ac:link><ri:page ri:content-title="Plan"/></ac:link>'
    found = convert_page(macro("children", page=target))
    assert not nodes(found.content, "childPages")
    assert one(found, "pageMention")
    assert found.macros == [("children", "missing")]


def test_an_anchor_leaves_only_the_text():
    found = convert_page(f"<p>{macro('anchor', _='costs')}Costs</p>")
    assert outline(found) == ["paragraph: Costs"]
    assert found.lost == [("macro.changed", {"macro": "anchor", "count": 1}, "changed")]


def test_excerpts_and_page_properties():
    found = convert_page(
        f"<p>a {macro('excerpt', '<p>b</p>', **{'atlassian-macro-output-type': 'INLINE'})} c</p>"
        + macro("details", "<table><tr><th>Owner</th><td>Ada</td></tr></table>")
        + macro("excerpt", "<p>d</p>", hidden="true")
    )
    assert outline(found) == [
        "paragraph: a b c",
        "table: OwnerAda",
        "toggleListItem: Hidden on the original page",
        "  paragraph: d",
    ]


def test_an_included_page_is_a_copy_of_its_text():
    body = (
        f'<p>s</p><p><ac:image><ri:attachment ri:filename="flow.png"/></ac:image></p>{macro("toc")}'
    )
    site = Site(bodies={"Shared": Text("storage", body)})
    target = '<ac:link><ri:page ri:space-key="DOC" ri:content-title="Shared"/></ac:link>'
    found = convert_page(macro("include", _=target), site)
    assert outline(found) == ["paragraph: s", "image", "tableOfContents"]
    # A file without a page is one of the page it was written in.
    assert site.asked == [("flow.png", "DOC", "Shared", None)]


def test_a_page_that_includes_itself_stops():
    site = Site(bodies={"Loop": Text("storage", f"<p>a</p>{macro('include', _='Loop')}")})
    found = convert_page(macro("include", _="Loop"), site)
    assert outline(found)[0] == "paragraph: a"
    assert ("include", "missing") in found.macros
    many = Text("storage", "".join(macro("include", _=f"P{n}") for n in range(30)))
    site = Site(bodies={f"P{n}": many for n in range(30)})
    assert len(convert_page(macro("include", _="P0"), site).macros) < 10_000


def test_an_excerpt_is_taken_out_of_its_page():
    body = (
        f"<p>private</p>{macro('excerpt', '<p>first</p>')}"
        f"{macro('excerpt', '<p>two</p>', name='B')}"
    )
    site = Site(bodies={"Shared": Text("storage", body)})

    def shown(**params: str) -> str:
        return words(
            convert_page(macro("excerpt-include", **{"nopanel": "true", **params}), site).content
        )

    assert shown(_="Shared") == "first"
    assert shown(_="Shared", name="b") == "two"
    # Never the whole page when the excerpt is not there.
    site.bodies = {"Shared": Text("storage", "<p>private</p>")}
    assert "private" not in shown(_="Shared")


def test_what_cannot_be_included_is_a_link_with_a_note():
    found = convert_page(macro("include", _="Plan"))
    assert one(found, "pageMention")
    assert found.macros == [("include", "missing")]


def test_jira():
    site = Site(databases={"jira": REPORT})
    found = convert_page(
        f"<p>see {macro('jira', key='OPS-7')} and {macro('jira', key='OPS-8')}</p>"
        + macro("jira", jqlQuery="project = OPS"),
        site,
    )
    assert runs(found.content) == [
        ("see ", []),
        ("OPS-7", [f"link=/pages/{ROW}"]),
        (" and OPS-8", []),
    ]
    assert one(found, "databaseView")["attrs"] == {"databaseId": REPORT, "viewId": ""}
    assert site.asked == [("jira", {"jqlquery": "project = OPS"})]


def test_the_issues_of_a_query():
    view = str(uuid.UUID(int=9))
    site = Site(databases={"jira": f"{REPORT}/{view}"})
    address = "https://jira.example.com/issues/?jql=project%20%3D%20OPS&amp;filter=12"
    found = convert_page(macro("jiraissues", url=address, columns="key,summary"), site)
    assert one(found, "databaseView")["attrs"] == {"databaseId": REPORT, "viewId": view}
    ((_, asked),) = site.asked
    assert (asked["jqlquery"], asked["filterid"]) == ("project = OPS", "12")
    assert asked["columns"] == "key,summary"
    # The number of them is no table.
    counted = convert_page(f"<p>{macro('jira', jql='project = OPS', count='true')} open</p>", site)
    assert nodes(counted.content, "databaseView") == []
    assert "project = OPS" in words(counted.content)
    assert counted.macros == [("jira", "missing")]


def test_a_report_without_a_database_says_what_it_was():
    found = convert_page(macro("detailssummary", cql="label = decision"))
    assert outline(found) == [
        "paragraph: [Confluence macro not carried over: Page Properties Report]"
    ]
    assert found.lost[0].severity == "missing"


def test_people_and_files():
    attachment = '<ri:attachment ri:filename="{}"/>'
    found = convert_page(
        macro("profile", user='<ri:user ri:userkey="key-ada"/>')
        + macro("view-file", name=attachment.format("deck.pdf"))
        + macro("multimedia", name=attachment.format("clip.mp4"))
        + macro("viewxls", name=attachment.format("lost.xls"))
        + macro("attachments")
    )
    assert outline(found) == [
        "paragraph: [person]",
        "file",
        "video",
        "paragraph: [File not found: lost.xls]",
        *["file"] * len(Site.names),
    ]
    assert dict(found.macros)["viewxls"] == "missing"


def test_a_gallery_shows_the_pictures_of_the_page():
    found = convert_page(macro("gallery", exclude="flow.png", title="Shots"))
    assert outline(found) == ["paragraph: Shots", "image"]


@pytest.mark.parametrize("name", ["drawio", "gliffy", "mockup"])
def test_a_diagram_is_the_picture_kept_with_it(name: str):
    found = convert_page(macro(name, diagramName="flow", name="flow", width="640"))
    assert one(found, "image")["attrs"]["url"] == file_url("flow.png")
    assert one(found, "image")["attrs"]["previewWidth"] == 640
    # The names it was looked for with are no files that are missing.
    lost = convert_page(macro(name, diagramName="gone", name="gone"))
    assert codes(lost) == {"macro.missing"}
    assert "gone" in words(lost.content)


def test_diagrams_written_as_text():
    found = convert_page(
        macro("plantuml", plain="@startuml\na -> b\n@enduml") + macro("mermaid", plain="graph TD")
    )
    assert [n["attrs"]["language"] for n in nodes(found.content, "codeBlock")] == [
        "plantuml",
        "mermaid",
    ]


def test_formulas():
    found = convert_page(
        macro("mathblock", plain="$$ a^2 $$") + f"<p>so {macro('mathinline', body='b')}</p>"
    )
    assert one(found, "math")["attrs"] == {"expression": "a^2"}
    assert outline(found)[1] == "paragraph: so b"


def test_pages_of_the_web():
    found = convert_page(
        macro("widget", url='<ri:url ri:value="http://youtube.com/watch?v=abc"/>')
        + macro("iframe", src="https://example.com/board")
        + macro("iframe", src="http://example.com/old")
    )
    assert outline(found) == ["embed", "bookmark", "paragraph: http://example.com/old"]
    assert one(found, "embed")["attrs"]["url"] == "https://youtube.com/watch?v=abc"
    assert one(found, "bookmark")["attrs"]["url"] == "https://example.com/board"


def test_a_roadmap_is_a_table():
    plan = {
        "title": "2025",
        "timeline": {"displayOption": "MONTH"},
        "lanes": [
            {
                "title": "Web",
                "bars": [{"title": "Launch", "startDate": "2025-01-10 00:00:00", "duration": 2.04}],
            }
        ],
    }
    source = urllib.parse.quote(json.dumps(plan))
    found = convert_page(macro("roadmap", source=source))
    assert outline(found)[0] == "paragraph: 2025"
    assert grid(one(found, "table"))[1] == ["Web", "Launch", "2025-01-10", "2 month", ""]
    assert convert_page(macro("roadmap", source="%7Bbroken")).macros == [("roadmap", "missing")]


def test_tables_from_text_and_apps():
    table = "<table><tr><th>a</th></tr><tr><td>1</td></tr></table>"
    found = convert_page(
        macro("csv", plain='x;y\n1;"2;3"')
        + macro("table-filter", table)
        + macro("table-chart", table)
        + macro("chart", table, title="Sales")
    )
    assert [grid(node) for node in nodes(found.content, "table")] == [
        [["x", "y"], ["1", "2;3"]],
        *[[["a"], ["1"]]] * 3,
    ]


@pytest.mark.parametrize(("group", "tab"), [("navitabs", "navitab"), ("ui-tabs", "ui-tab")])
def test_tabs(group: str, tab: str):
    inside = macro(tab, "<p>a</p>", title="One") + macro(tab, "<p>b</p>", title="Two")
    assert outline(convert_page(macro(group, inside))) == [
        "tabs",
        "  tab: One",
        "    paragraph: a",
        "  tab: Two",
        "    paragraph: b",
    ]
    assert outline(convert_page(macro(tab, "<p>a</p>", title="Alone"))) == [
        "toggleListItem: Alone",
        "  paragraph: a",
    ]


GUARDS = ("show-if", "secret", "acme-hide-from-group", "protected-content", "members-only")


def _says(found: Converted, word: str) -> bool:
    return word in json.dumps(found.content) + repr(found.lost) + repr(found.links)


def _missing(found: Converted) -> list[str]:
    return [loss.detail.get("macro", "") for loss in found.lost if loss.severity == "missing"]


@pytest.mark.parametrize("name", [*GUARDS, "hide-if", "private"])
def test_what_only_some_could_read_does_not_come(name: str):
    """A page of Syna has the same readers for all of it: a part some of them could not read in
    Confluence is not in the page, nor in the report, and the report says it is missing."""
    found = convert_page(f"<p>a</p>{macro(name, '<p>salary</p>', group='board')}<p>b</p>")
    assert not _says(found, "salary")
    assert _missing(found) == [name]
    assert found.macros == [(name, "missing")] == [(name, macros.outcome(name, body=True))]
    assert "some people" in words(found.content)
    assert words(found.content).endswith("b")


@pytest.mark.parametrize("name", GUARDS)
@pytest.mark.parametrize(
    "around",
    [
        "<table><tbody><tr><td>{}</td></tr></tbody></table>",
        "<ul><li>a<ul><li>{}</li></ul></li></ul>",
        "<h2>t {}</h2>",
        "<pre>{}</pre>",
        '<p><a href="https://example.com">{}</a></p>',
        "<ac:link><ac:link-body>{}</ac:link-body></ac:link>",
        '<p><ac:inline-comment-marker ac:ref="known">{}</ac:inline-comment-marker></p>',
        "<div>" * 120 + "{}" + "</div>" * 120,
        # Handlers that take the words of what is inside them, whatever it is.
        *(
            f'<ac:structured-macro ac:name="{outer}"><ac:rich-text-body>{{}}'
            "</ac:rich-text-body></ac:structured-macro>"
            for outer in (
                "code",
                "markdown",
                "csv",
                "tasklist",
                "wiki",
                "excerpt",
                "toc",
                "redirect",
            )
        ),
        '<ac:structured-macro ac:name="panel"><ac:parameter ac:name="title">{}</ac:parameter>'
        "<ac:rich-text-body><p>a</p></ac:rich-text-body></ac:structured-macro>",
    ],
)
def test_it_does_not_come_from_inside_something_else(name: str, around: str):
    for given in ({"body": "<p>salary</p>"}, {"plain": "salary"}):
        text = around.format(macro(name, **given))
        found = convert_page(text)
        assert not _says(found, "salary")
        assert name in _missing(found)
        assert (name, "missing") in found.macros
        comment = to_comment(Text("storage", text), Site())
        assert not _says(comment, "salary")
        assert name in _missing(comment)


@pytest.mark.parametrize(
    "body",
    [
        # Others inside it, one of its own name, ends that are not ends.
        macro("panel", "<p>a</p>") + "<p>salary</p>",
        macro("show-if", "<p>a</p>") + "<p>salary</p>",
        '<ac:structured-macro ac:name="toc"/><p>salary</p>',
        "</td></div></p><p>salary</p>",
        "<!-- </ac:structured-macro> --><p>salary</p>",
        macro("code", plain="</ac:structured-macro>") + "<p>salary</p>",
        macro("code", plain="</ac:plain-text-body></ac:structured-macro>") + "<p>salary</p>",
    ],
)
def test_it_ends_where_its_own_end_is(body: str):
    found = convert_page(macro("show-if", body) + "<p>after</p>")
    assert not _says(found, "salary")
    assert words(found.content).endswith("after")
    # One that never ends goes on to the end of the page.
    cut = macro("show-if", body).removesuffix("</ac:rich-text-body></ac:structured-macro>")
    assert not _says(convert_page(cut), "salary")


@pytest.mark.parametrize(
    "text",
    [
        "{show-if:group=board}salary{show-if} after",
        "{show-if:group=a}a{show-if:group=b}b{show-if}salary{show-if} after",
        "{secret}salary{secret} after",
        "password:{secret}salary{secret} after",
        "{acme-hide-from-group:x}\nsalary\n{acme-hide-from-group}\nafter",
        "{show-if:x}{code}{show-if}{code} salary{show-if} after",
        "{secret}see {{secret}} salary{secret} after",
        "{{{secret}salary{secret}}} after",
        "costs ${secret}salary{secret} after",
        "a\\\\{secret}salary{secret} after",
        "[{secret}salary{secret}] after",
        "[a|Plan|{secret}salary{secret}] after",
        "{secret}see ${secret} salary{secret} after",
        "{{secret:group=x}}salary{secret} after",
        "|a|{secret}salary{secret}|\nafter",
        "{panel}{show-if:x}salary{panel} salary {show-if} after",
        "{panel:title=a}\n" * 30 + "{show-if:x}salary{show-if}\n" + "{panel}\n" * 30 + "after",
    ],
)
def test_it_does_not_come_from_wiki_markup(text: str):
    inside = macro("unmigrated-wiki-markup", plain=text)
    for found in (wiki(text), convert_page(inside)):
        assert not _says(found, "salary")
        assert len(_missing(found)) == 1
        assert "after" in words(found.content)


def test_words_in_braces_are_not_a_macro_that_hides():
    for text in (
        "curl -u {user}:{password}@a and {user}:{password}@b",
        '{"p": "{password}", "q": "{password}"}',
        "?key={secret}&a=1 or ?key={secret}",
        "echo ${secret} and ${secret}",
        "use {{secret}} and {{secret}} twice",
        "only {secret} once",
    ):
        found = wiki(text)
        assert found.lost == []
        assert words(found.content) == text.replace("{{secret}}", "secret")


def test_it_does_not_come_with_another_page():
    guarded = macro("show-if", macro("excerpt", "<p>salary</p>"))
    for body in (guarded, macro("excerpt", macro("secret", "<p>salary</p>"))):
        for name in ("include", "excerpt-include"):
            found = convert_page(
                macro(name, _="Shared"), Site(bodies={"Shared": Text("storage", body)})
            )
            assert not _says(found, "salary")
            assert _missing(found)


def test_it_does_not_come_from_the_new_editor():
    def extension(key: str) -> str:
        return (
            '<ac:adf-extension><ac:adf-node type="bodied-extension">'
            f'<ac:adf-attribute key="extension-key">{key}</ac:adf-attribute>'
            "<ac:adf-content><p>salary</p></ac:adf-content></ac:adf-node>"
            "<ac:adf-fallback><p>salary</p></ac:adf-fallback></ac:adf-extension>"
        )

    found = convert_page(extension("show-if"))
    assert not _says(found, "salary")
    assert _missing(found) == ["show-if"]
    assert "salary" in words(convert_page(extension("acme-box")).content)


@pytest.mark.parametrize("name", GUARDS)
def test_it_does_not_come_after_a_bug_of_ours(name: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(convert.Converter, "convert", lambda self, text: 1 / 0)
    for kind, text in (
        ("storage", f"<p>one</p>{macro(name, '<p>salary</p>')}<p>two</p>"),
        ("wiki", f"one\n{{{name}:x}}salary{{{name}}}\ntwo"),
    ):
        found = convert_page(text, kind=kind)
        assert " ".join(outline(found)).replace("paragraph: ", "").split() == ["one", "two"]
        assert _missing(found) == [name]
    monkeypatch.setattr(convert.Converter, "tree", lambda self, text, **_: 1 / 0)
    found = convert_page(text, kind="wiki")
    assert words(found.content) == ""
    assert codes(found) == {"text.failed", "text.hidden"}
    assert set(found.macros) == {(name, "missing")}


@pytest.mark.parametrize("name", sorted(macros.MACROS))
def test_a_body_is_on_the_page_or_the_report_says_it_is_not(name: str):
    """Also for the macros that have none in Confluence, where somebody typed one."""
    for text in (macro(name, "<p>zebra</p>"), macro(name, plain="zebra")):
        for found in (convert_page(text), to_comment(Text("storage", text), Site())):
            assert "zebra" in json.dumps(found.content) or name in _missing(found)
    assert "zebra" in json.dumps((held := wiki(f"{{{name}}}zebra{{{name}}}")).content) or (
        name in _missing(held)
    )


def test_a_hidden_comment_is_in_the_report():
    found = convert_page("<p>a</p>" + macro("htmlcomment", plain="to do"))
    assert outline(found) == ["paragraph: a"]
    assert _missing(found) == ["htmlcomment"]
    # Without words there is nothing to say.
    assert convert_page(macro("scroll-pagebreak")).lost == []


def test_an_unknown_macro_keeps_its_body_or_leaves_its_name():
    found = convert_page(
        macro("acme-box", "<p>a</p>", title="Box") + macro("acme-raw", plain="b\nc") + macro("acme")
    )
    assert outline(found) == [
        "paragraph: Box",
        "paragraph: a",
        "codeBlock: b\nc",
        "paragraph: [Confluence macro not carried over: acme]",
    ]
    assert [macros.outcome("acme", body=body) for body in (True, False)] == ["changed", "missing"]
    assert codes(found) == {"macro.unknown"}


def test_macros_of_the_old_format():
    found = convert_page(
        '<ac:macro ac:name="info"><ac:rich-text-body><p>a</p></ac:rich-text-body></ac:macro>'
        '<p><ac:macro ac:name="anchor"><ac:default-parameter>x</ac:default-parameter></ac:macro>'
        "b</p>"
    )
    assert outline(found) == ["callout: a", "paragraph: b"]


def test_other_languages_in_a_page():
    found = convert_page(
        macro("html", plain="<h2>a</h2><script>evil()</script><p>b</p>")
        + macro("markdown", plain="## c\n\n- d")
        + macro("unmigrated-wiki-markup", plain="h3. e\n\n[Plan]")
    )
    assert outline(found) == [
        "h2: a",
        "paragraph: b",
        "h2: c",
        "bulletListItem: d",
        "h3: e",
        "paragraph: [page]",
    ]


def test_macros_in_reads_without_converting():
    text = macro("section", macro("column", macro("acme"))) + macro("code", plain="{toc}")
    uses = [(use.name, use.body) for use in macros.macros_in(Text("storage", text))]
    assert uses == [("section", True), ("column", True), ("acme", False), ("code", True)]
    assert [use.name for use in macros.macros_in(Text("wiki", "{toc}\n{info}a{info}"))] == [
        "toc",
        "info",
    ]
    assert not list(macros.macros_in(Text("plain", "{toc}")))


# --- Wiki markup ------------------------------------------------------------


def test_wiki_blocks():
    found = wiki(
        "h2. Title\n\nOne *line*\nand another\n\n* a\n** b\n*# c\n# d\n\nbq. said\n----\n"
        "|| H || I ||\n| 1 | two\nlines |\n\n{quote}\nq\n{quote}"
    )
    assert outline(found) == [
        "h2: Title",
        "paragraph: One line\nand another",
        "bulletListItem: a",
        "  bulletListItem: b",
        "  numberedListItem: c",
        "numberedListItem: d",
        "quote: said",
        "divider",
        "table: HI1two\nlines",
        "quote: q",
    ]


def test_wiki_marks():
    found = wiki("*b* _i_ -s- +u+ {{m}} x{^}2{^} {color:red}r *rb*{color} a{*}b{*}c ??cited??")
    assert [(text, marks) for text, marks in runs(found.content) if marks] == [
        ("b", ["bold"]),
        ("i", ["italic"]),
        ("s", ["strike"]),
        ("u", ["underline"]),
        ("m", ["code"]),
        ("r ", ["textColor=red"]),
        ("rb", ["bold", "textColor=red"]),
        ("b", ["bold"]),
        ("cited", ["italic"]),
    ]
    assert "x²" in words(found.content)


@pytest.mark.parametrize(
    "text",
    [
        "some_snake_case and a_b",
        "git log --oneline --all",
        "2 * 3 * 4 = 24, 5 - 3 - 1",
        "GET /users/{id}/orders/{status}",
        "array[0] = list[index]",
        "a {code} that never ends",
        "[INFO] [main] started",
        "use {braces} or !important; now",
        "C:\\temp\\new",
        "well-known, state-of-the-art",
        "10:30 (see p. 4) ${HOME}",
        # A sign that touches a word is no markup: without it the number would be another.
        "x^2^ and 2^n^+1, 10^6 of 10^9^",
        "7.4.1~22 to 7.4.1~30, H~2~O, ~5 to ~6",
        "^3.2.0 or ^4.1.0, ~3.2, ~4.0",
        "2031-05-06-07, 5-3-1, 1+1+2, C++ and +5+3",
        "2*3*4 and *.md, *.txt",
        "/opt/-old-er/_new_er/~me~2/*all*er",
        "v1_2_3 and 1_v, what??why??no",
        "~/one and ~/two, a^b^c^d",
    ],
)
def test_wiki_text_that_is_no_markup_stays_as_typed(text: str):
    found = wiki(text)
    assert words(found.content) == text
    assert not any(marks for _, marks in runs(found.content))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("m{^}2{^} and m{^}3^, H{~}2{~}O", "m² and m³, H₂O"),
        ("up ^2^, down ~2~, (^3^)", "up ², down ₂, (³)"),
        # No small characters for these: the signs say what the words alone would not.
        ("10{^}ab{^} is ^cd^ and x{~}ef{~}", "10^ab^ is ^cd^ and x~ef~"),
    ],
)
def test_wiki_words_above_and_below_the_line(text: str, expected: str):
    found = wiki(text)
    assert words(found.content) == expected
    assert codes(found) == ({"style.script"} if "^" in expected else set())


@pytest.mark.parametrize(
    "text",
    ["Thing{_}xy_ z", "Thing{_}xy{_}s", "(_xy{_}s", "a{_}xy_, b_c_d", "snake_case{_}xy{_}s_t"],
)
def test_wiki_signs_in_braces_mark_a_part_of_a_word(text: str):
    found = wiki(text)
    assert [run for run, marks in runs(found.content) if marks == ["italic"]] == ["xy"]
    assert "{" not in words(found.content)


@pytest.mark.parametrize(
    "picture", ["!shot.png!", "!shot.png|thumbnail!", "!shot.png|width=30,alt=m!"]
)
@pytest.mark.parametrize("place", ["{}", "see {} here", "* {}", "|a|{}|"])
def test_wiki_pictures_that_are_links(picture: str, place: str):
    for address in ("https://example.com/map", "somewhere/else", "^deck.pdf"):
        found = wiki(place.format(f"[{picture}|{address}]"))
        text = words(found.content)
        assert [image["attrs"]["name"] for image in nodes(found.content, "image")] == ["shot.png"]
        assert not set("[]|!") & set(text)
        assert address.strip("^") in json.dumps(found.content)
        assert found.lost
    names = Site(pages=dict.fromkeys([(None, picture)], PLAN))
    alone = wiki(place.format(f"[{picture}]"), names)
    assert one(alone, "image")
    assert not nodes(alone.content, "pageMention")
    found = wiki(place.format(f"[{picture}|^gone.pdf]"))
    assert one(found, "image")
    assert "attachment.missing" in codes(found)
    assert "[" not in words(found.content)


def test_wiki_macros():
    found = wiki(
        "{code:java|title=A.java}\nint *a*;\n{code}\n{noformat}{color:red}x{color}{noformat}\n"
        "{panel:title=P|bgColor=#ffebe6}\nin *side*\n{panel}\n{info}note{info}\n"
        "{expand:More}e{expand}"
    )
    assert outline(found) == [
        "paragraph: A.java",
        "codeBlock: int *a*;",
        "codeBlock: {color:red}x{color}",
        "callout: P",
        "  paragraph: in side",
        "callout: note",
        "toggleListItem: More",
        "  paragraph: e",
    ]
    assert nodes(found.content, "codeBlock")[0]["attrs"]["language"] == "java"


def test_wiki_links():
    found = wiki(
        "[site|https://example.com/a_b_c] https://example.com/x. [OPS-7|https://example.com/t] "
        "OPS-7 OPS-8 [~key-ada] [^deck.pdf] [mail|mailto:a@example.com]"
    )
    assert words(found.content) == (
        "site https://example.com/x. OPS-7 OPS-7 OPS-8 [person] deck.pdf mail"
    )
    links = [(text, marks[0]) for text, marks in runs(found.content) if marks]
    assert links == [
        ("site", "link=https://example.com/a_b_c"),
        ("https://example.com/x", "link=https://example.com/x"),
        ("OPS-7", "link=https://example.com/t"),
        ("OPS-7", f"link=/pages/{ROW}"),
        ("deck.pdf", f"link={file_url('deck.pdf')}"),
        ("mail", "link=mailto:a@example.com"),
    ]


def test_wiki_images_and_escapes():
    found = wiki("before !shot.png|width=300! after \\*not bold\\* \\{code\\} one\\\\two")
    assert outline(found) == [
        "paragraph: before",
        "image",
        "paragraph: after *not bold* {code} one\\\\two",
    ]
    assert one(found, "image")["attrs"]["previewWidth"] == 300
    assert outline(wiki("one \\\\ two")) == ["paragraph: one\ntwo"]


def test_plain_text_keeps_its_lines():
    found = convert_page("a\nb *c*\n\n<d>", kind="plain")
    assert outline(found) == ["paragraph: a\nb *c*", "paragraph: <d>"]


# --- Comments ---------------------------------------------------------------


def test_a_comment_is_one_run_of_text():
    found = to_comment(
        Text(
            "storage",
            "<p>a <strong>b</strong></p><ul><li>c</li></ul>"
            f'<p><span style="color: red;">d</span> <a href="{WIKI}/display/DOC/Plan">e</a></p>'
            '<p><ac:link><ri:user ri:userkey="key-ada"/></ac:link></p>',
        ),
        Site(),
    )
    assert found.content[0] == {"type": "text", "text": "a "}
    assert found.content[1] == {"type": "text", "text": "b", "marks": [{"type": "bold"}]}
    assert "".join(words(node) for node in found.content) == "a b\n\n• c\n\nd e\n\n[person]"
    # Comments have no colours, and link only to the web.
    assert "comment.link" in codes(found)
    CommentWrite(body=found.content)


def test_a_comment_links_inside_syna_with_the_whole_address():
    text = Text(
        "storage",
        f'<p><a href="{WIKI}/display/DOC/Plan">a</a> <a href="//example.com/x">b</a> '
        '<ac:link><ri:attachment ri:filename="deck.pdf"/><ac:link-body>c</ac:link-body></ac:link>'
        "</p>",
    )

    def linked(found: Converted) -> list[str]:
        marks = [mark for node in found.content for mark in node.get("marks", ())]
        CommentWrite(body=found.content)
        return [mark["attrs"]["href"] for mark in marks if mark["type"] == "link"]

    found = to_comment(text, Site(), site="https://syna.example.com")
    assert linked(found) == [
        f"https://syna.example.com/pages/{PLAN}",
        "https://example.com/x",
        f"https://syna.example.com{file_url('deck.pdf')}",
    ]
    assert found.lost == []
    without = to_comment(text, Site())
    assert linked(without) == ["https://example.com/x"]
    assert codes(without) == {"comment.link"}


def test_a_comment_without_words_is_empty():
    found = to_comment(Text("storage", "<p> </p>"), Site())
    assert found.content == [] == comment_parts(found.content)


def test_a_comment_too_long_is_cut_where_a_line_ends():
    lines = [f"line {number} " + "word " * 40 for number in range(120)]
    found = to_comment(Text("plain", "\n".join(lines)), Site())
    parts = comment_parts(found.content)
    assert len(parts) > 1
    said = []
    for part in parts:
        CommentWrite(body=part)
        assert len(part) <= MAX_BODY_NODES
        assert sum(len(words(node)) for node in part) <= MAX_BODY_CHARACTERS
        assert words(part[0]).startswith("line")
        said.extend("".join(words(node) for node in part).split())
    assert said == "\n".join(lines).split()
    endless = comment_parts(to_comment(Text("plain", "x" * 25_000), Site()).content)
    assert sum(len(words(node)) for part in endless for node in part) == 25_000


# --- Page properties --------------------------------------------------------


def test_the_properties_of_a_page():
    down = (
        "<table><tbody><tr><th>Owner:</th><td>"
        '<ac:link><ri:user ri:userkey="key-ada"/></ac:link></td></tr>'
        '<tr><th>State</th><td><ac:structured-macro ac:name="status">'
        '<ac:parameter ac:name="title">DONE</ac:parameter></ac:structured-macro></td></tr>'
        '<tr><th>Due</th><td><time datetime="2024-03-01"/></td></tr>'
        "<tr><th>Links</th><td><ul><li>one</li>"
        '<li><ac:link><ri:page ri:content-title="Plan"/></ac:link></li></ul></td></tr>'
        "<tr><th>State</th><td>again</td></tr></tbody></table>"
    )
    across = (
        "<table><tbody><tr><th>Owner</th><th>State</th></tr>"
        "<tr><td>Bo</td><td>OPEN</td></tr><tr><td>Cy</td><td></td></tr></tbody></table>"
    )
    text = Text(
        "storage",
        macro("details", f"<p>before</p>{down}", hidden="true")
        + macro("details", across, id="second")
        + macro("show-if", macro("details", "<table><tr><th>Pay</th><td>9</td></tr></table>")),
    )
    first = {"Owner": "@Ada", "State": "DONE", "Due": "2024-03-01", "Links": "• one\n• Plan"}
    second = [{"Owner": "Bo", "State": "OPEN"}, {"Owner": "Cy", "State": ""}]
    assert page_properties(text, Site()) == [first, *second]
    assert page_properties(text, Site(), name="Second") == second
    assert page_properties(Text("wiki", "{details}\n||Owner|Bo|\n{details}"), Site()) == [
        {"Owner": "Bo"}
    ]
    assert page_properties(Text("storage", macro("details", "<p>no table</p>")), Site()) == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ('label = "Plan" and space = currentSpace()', Report((("plan",),), spaces=("",))),
        ('label = "a" and label = "b"', Report((("a",), ("b",)))),
        (
            'label in ("a","b") and space in ("OPS", DOC)',
            Report((("a", "b"),), spaces=("OPS", "DOC")),
        ),
        ("(label = a or label = b) and type = page", Report((("a", "b"),), types=("page",))),
        ("parent = 42 AND type = page order by title", Report(parents=("42",), types=("page",))),
        ("ancestor = currentContent()", Report(ancestors=("",))),
        ("label = a and label != b and label not in (c)", Report((("a",),), without=("b", "c"))),
        # What would give other pages is not read at all.
        ("label = a and label = b or label = c", None),
        ("label = a or space = OPS", None),
        ("label = a and creator = currentUser()", None),
        ('label = a and title ~ "x"', None),
        ("label = a and lastmodified > now('-1w')", None),
        ("label = a and type = comment", None),
        ("space = OPS and space = DOC", None),
        ("label = 'my:favourite'", None),
        ("space != OPS", None),
        ("label = ", None),
        ("label = a)", None),
        ("(" * 3000 + "label = a", None),
        ('label = "a', None),
    ],
)
def test_the_pages_a_report_asks_for(query: str, expected: Report | None):
    assert report_of("page-properties-report", {"cql": query}) == expected


def test_a_report_of_before_the_queries():
    here = report_of("page-properties-report", {"label": "plan", "headings": 'A, "b, c",D:'})
    assert here == Report((("plan",),), spaces=("",), headings=("A", "b, c", "D"))
    listed = report_of(
        "content-by-label",
        {"labels": "a, b", "spaces": "OPS", "sort": "modified", "reverse": "true"},
    )
    assert listed == Report((("a", "b"),), spaces=("OPS",), sort="modified", descending=True)
    both = report_of("content-by-label", {"labels": "a b", "operator": "AND", "spaces": "@all"})
    assert both == Report((("a",), ("b",)))
    for params in ({}, {"labels": "a", "author": "bo"}, {"labels": "a", "spaces": "@favourite"}):
        assert report_of("content-by-label", params) is None
    assert report_of("task-report", {"cql": "label = a"}) is None


# --- As Jira writes it ------------------------------------------------------


def test_code_about_storage_format():
    said = "<ac:plain-text-body>a</ac:plain-text-body></ac:structured-macro>"
    found = convert_page(macro("code", plain=said) + "<p>b</p>")
    assert outline(found) == [f"codeBlock: {said}", "paragraph: b"]
    # A section that was cut ends where its macro does.
    cut = macro("code", plain="a").replace("]]>", "") + "<p>b</p>"
    assert outline(convert_page(cut)) == ["codeBlock: a", "paragraph: b"]


def test_what_the_editor_of_jira_writes():
    """Shapes met in public issues, with other words."""
    found = wiki("{color:#d19a66}{{color}{color:#98c379}id{color}{color:#d19a66}}{color} {{color}}")
    assert words(found.content) == "{id} color"
    assert "{color" not in words(found.content)
    assert runs(wiki("a {{}}[b|https://example.com] {{c}}").content) == [
        ("a ", []),
        ("b", ["link=https://example.com"]),
        (" ", []),
        ("c", ["code"]),
    ]
    assert runs(wiki("[a|[https://example.com]] b").content) == [
        ("a", ["link=https://example.com"]),
        (" b", []),
    ]
    assert runs(wiki("[the map[] order|https://example.com/x] b").content) == [
        ("the map[] order", ["link=https://example.com/x"]),
        (" b", []),
    ]
    assert words(wiki("[{color:red}Plan{color}] b").content) == "[Plan] b"
    assert runs(wiki(r"{{m\{a: \[1\]\}}} and C:\dir").content) == [
        ("m{a: [1]}", ["code"]),
        (" and C:\\dir", []),
    ]
