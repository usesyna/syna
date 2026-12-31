"""Storage format, and the HTML around it, to the blocks of a Syna page.

One walk over the tree of ``markup``. What is inline gathers in a run (:class:`Flow`) until a
block ends it, whatever the nesting: old pages hold lists inside bold, panels inside paragraphs
and comments that start in one element and end in another. The macros are in ``handlers``.
"""

import re
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from unicodedata import category
from urllib.parse import unquote, urlsplit

from syna.atlassian_import.model import Text
from syna.atlassian_import.text import (
    Converted,
    File,
    Json,
    Links,
    Loss,
    Outgoing,
    Unsaid,
    handlers,
    wiki,
)
from syna.atlassian_import.text import blocks as b
from syna.atlassian_import.text.blocks import PLAIN, Marks, with_mark
from syna.atlassian_import.text.macros import hides
from syna.atlassian_import.text.markup import MAX_LENGTH, Node, clean, parse
from syna.atlassian_import.text.sites import Address, read_address
from syna.atlassian_import.text.tables import MAX_PLACES, Cell, lay_out
from syna.atlassian_import.text.words import EMOTICONS, phrase, raised, sign_of
from syna.pages.document import anchor_key

_SPACE = re.compile(r"[ \t\n\f]+")
_NBSP = re.compile(r"(?<![\u00a0 «])\u00a0(?![\u00a0 :;!?»%€])")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")

_HEADINGS = {f"h{level}": level for level in range(1, 7)}
# What ends a paragraph and starts nothing of its own.
_DIVISIONS = frozenset(
    {
        "div",
        "section",
        "article",
        "header",
        "footer",
        "main",
        "nav",
        "aside",
        "address",
        "center",
        "figure",
        "figcaption",
        "fieldset",
        "form",
        "legend",
        "ac:rich-text-body",
        "ac:layout-cell",
        "ac:adf-content",
        "ac:adf-fallback",
        "ac:adf-fragment",
        "caption",
    }
)
_MARKS = {
    "strong": "bold",
    "b": "bold",
    "th": "bold",
    "em": "italic",
    "i": "italic",
    "cite": "italic",
    "var": "italic",
    "dfn": "italic",
    "u": "underline",
    "ins": "underline",
    "s": "strike",
    "del": "strike",
    "strike": "strike",
    "code": "code",
    "tt": "code",
    "kbd": "code",
    "samp": "code",
}
# Nothing of these is for who reads the page.
_UNSEEN = frozenset(
    {
        "script",
        "style",
        "head",
        "title",
        "meta",
        "link",
        "col",
        "colgroup",
        "template",
        "ac:parameter",
        "ac:default-parameter",
        "ac:task-id",
        "ac:task-uuid",
        "ac:task-status",
        "ac:adf-attribute",
        "ac:adf-mark",
        "ac:inline-comment-marker-id",
        "at:declarations",
    }
)
# Attributes of a cell that say its colour, and the names Confluence gives to some.
_HIGHLIGHT = re.compile(r"\bhighlight-(#?\w+)")
# A picture this small is an icon in the text: it goes after the sentence, not in its middle.
_ICON_SIZE = 48
_THUMBNAIL_WIDTH = 300
_PAGE_WIDTH = 760
_IMAGE_NAME = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|bmp|ico|avif|tiff?)$", re.IGNORECASE)
_VIDEO_NAME = re.compile(r"\.(?:mp4|m4v|webm|mov|ogv)$", re.IGNORECASE)
_AUDIO_NAME = re.compile(r"\.(?:mp3|wav|ogg|oga|m4a|aac|flac)$", re.IGNORECASE)
_SECTION_WIDTHS = {
    "two_left_sidebar": (0.6, 1.4),
    "two_right_sidebar": (1.4, 0.6),
    "three_with_sidebars": (0.6, 1.8, 0.6),
    "three_left_sidebars": (0.75, 0.75, 1.5),
    "three_right_sidebars": (1.5, 0.75, 0.75),
}
_ICONS = "/images/icons/"
_SITES = ("/confluence", "/wiki", "/jira", "/_")
_NOT_IN_ICONS = re.compile(r"[^\w./-]")
_ICON_FILE = re.compile(r"(?P<folder>(?:[\w.-]*+/)*+)(?P<name>[\w-]++)\.\w++")
# What the editor drew in the place of a macro or of a file that was not there.
_PLACEHOLDER = "/plugins/servlet/confluence/placeholder/"
# The folders whose icons say something the text around them does not.
_TELLING = re.compile(r"\b(?:emoticons|priorities|statuses|issuetypes)/$")
# The pictures of emojis are named by their characters.
_EMOJI = re.compile(r"(?P<codes>[0-9a-f]{4,6}(?:-[0-9a-f]{2,6})*+)\.(?:png|svg|gif)", re.IGNORECASE)
# Elements that show something and hold no words.
_DRAWN = frozenset(
    {
        "ac:image",
        "area",
        "audio",
        "embed",
        "hr",
        "iframe",
        "img",
        "input",
        "object",
        "time",
        "video",
    }
)
# How deep pages may include each other, and how many a page may hold in all.
MAX_INCLUDES = 5
MAX_INCLUDED = 200
# And how much text in all: a short page can ask for a long one many times.
MAX_INCLUDED_LENGTH = 4 * MAX_LENGTH


class Flow:
    """The blocks of one container as they come, with the run of text still open."""

    __slots__ = ("align", "blocks", "icons", "in_paragraph", "indent", "run", "tail")

    def __init__(self) -> None:
        self.blocks: list[Json] = []
        self.run: list[Json] = []
        # Icons met in the open run, for after it.
        self.icons: list[Json] = []
        # The last character of the run; "" where a line starts.
        self.tail = ""
        self.align = "left"
        self.indent = 0
        self.in_paragraph = False

    def text(self, text: str, marks: Marks) -> None:
        if self.tail in ("", " "):
            text = text.lstrip(" ")
        if text:
            self.run.append(b.text_node(text, marks))
            self.tail = text[-1]

    def line_break(self) -> None:
        self.run.append(b.BREAK)
        self.tail = ""

    def atom(self, node: Json) -> None:
        self.run.append(node)
        self.tail = "x"


@dataclass(slots=True)
class Home:
    """Where what a text points to is looked for when it does not say: None is the page itself,
    another one is that of an included text."""

    space_key: str | None = None
    title: str | None = None


@dataclass(slots=True)
class Converter:
    links: Links
    ids: b.Ids
    language: str = "en"
    outgoing: list[Outgoing] = field(default_factory=list)
    markers: dict[str, None] = field(default_factory=dict)
    met: list[tuple[str, str]] = field(default_factory=list)
    home: Home = field(default_factory=Home)
    # What is being included, to stop at a page that includes itself.
    including: list[tuple[str | None, str, str | None]] = field(default_factory=list)
    included_count: int = 0
    included_length: int = 0
    # How many places the tables of the page may still take.
    room: int = MAX_PLACES
    # The page has places where not everything may go.
    in_columns: bool = False
    in_heading: bool = False
    # Whether what is read goes where only words can: people and pages are named, not mentioned.
    words_only: bool = False
    _losses: dict[tuple[Any, ...], int] = field(default_factory=dict)
    _threads: dict[str, str | None] = field(default_factory=dict)

    # --- What the import says of itself ---

    def lose(self, code: str, severity: str = "changed", **detail: Any) -> None:
        key = (code, severity, tuple(sorted(detail.items())))
        self._losses[key] = self._losses.get(key, 0) + 1

    def losses(self) -> list[Loss]:
        return [
            Loss(code, {**dict(detail), "count": count}, severity)
            for (code, severity, detail), count in self._losses.items()
        ]

    def forget(self) -> None:
        """Start again, after a conversion that stopped half way."""
        for said in (self.outgoing, self.markers, self.met, self._losses):
            said.clear()

    def result(self, content: Any) -> Converted:
        return Converted(content, self.losses(), self.outgoing, list(self.markers), self.met)

    def phrase(self, key: str, **values: str) -> str:
        return phrase(key, self.language, **values)

    # --- Blocks ---

    def convert(self, text: Text) -> list[Json]:
        """The blocks of a text of any format."""
        if text.format == "plain":
            return self.plain(text.text)
        return self.blocks(self.read(text))

    def tree(self, text: Text, *, confluence: bool = False) -> Node:
        source = clean(text.text)
        self._measure(source)
        if text.format == "wiki":
            return wiki.parse(source, self, confluence=confluence)
        tree = parse(source)
        if "ac:adf-extension" in text.text:
            _shut_extensions(tree)
        return tree

    def read(self, text: Text, *, confluence: bool = False) -> list[Node | str]:
        """What a text holds, with what it does not show counted."""
        children = self.tree(text, confluence=confluence).children
        handlers.count_hidden(self, children)
        return children

    def has_page(self, space_key: str | None, title: str) -> bool:
        return self.links.page(space_key or self.home.space_key, title) is not None

    def has_issue(self, key: str) -> bool:
        return self.links.issue(key) is not None

    def _measure(self, source: str) -> None:
        """No text is read past its first million characters: the readers stop there."""
        if len(source) > MAX_LENGTH:
            self.lose("text.too_long", "missing")

    def plain(self, source: str) -> list[Json]:
        out = []
        source = clean(source)
        self._measure(source)
        for part in re.split(r"\n[ \t]*\n", source[:MAX_LENGTH]):
            flow = Flow()
            for index, line in enumerate(part.strip("\n").split("\n")):
                if index:
                    flow.line_break()
                flow.text(line.rstrip().replace("\t", "    "), PLAIN)
            self.flush(flow)
            out.extend(flow.blocks)
        return out

    def block(self, content: Json, children: list[Json] | None = None) -> Json:
        return b.container(self.ids, content, children)

    def paragraph(self, inline: list[Json], align: str = "left") -> Json:
        return self.block(b.content_node("paragraph", inline, textAlignment=align))

    def blocks(self, children: list[Node | str], marks: Marks = PLAIN) -> list[Json]:
        """The blocks of a container, on their own."""
        flow = Flow()
        self.visit_all(children, marks, flow)
        self.flush(flow)
        return flow.blocks

    def flush(self, flow: Flow) -> None:
        """End the open paragraph, if there is one."""
        inline = b.trimmed(flow.run)
        if inline:
            block = self.paragraph(inline, flow.align)
            self._put(flow.blocks, block, flow.indent)
        flow.blocks.extend(flow.icons)
        flow.run, flow.icons, flow.tail = [], [], ""

    def add(self, flow: Flow, *blocks: Json) -> None:
        self.flush(flow)
        flow.blocks.extend(blocks)

    @staticmethod
    def _put(blocks: list[Json], block: Json, indent: int) -> None:
        """At the end, or under the last block when the paragraph was moved to the right."""
        for _ in range(indent):
            last = blocks[-1] if blocks else None
            if last is None or b.own(last)["type"] not in b.TEXTUAL:
                break
            inside = b.nested(last)
            if not inside:
                b.nest(last, [block])
                return
            blocks = inside
        blocks.append(block)

    # --- The walk ---

    def visit_all(self, children: list[Node | str], marks: Marks, flow: Flow) -> None:
        for child in children:
            if isinstance(child, str):
                self._text(child, marks, flow)
            else:
                self.visit(child, marks, flow)

    def _text(self, text: str, marks: Marks, flow: Flow) -> None:
        text = _SPACE.sub(" ", text)
        if "\u00a0" in text:
            # Most were typed by the old editor, not by a person: a search for two words must
            # find them. Those that French wants, and those in a row, stay.
            text = _NBSP.sub(" ", text)
        flow.text(text, marks)

    def visit(self, node: Node, marks: Marks, flow: Flow) -> None:
        tag = node.tag
        if tag in _UNSEEN:
            return
        if handler := _ELEMENTS.get(tag):
            handler(self, node, marks, flow)
        elif tag in _DIVISIONS:
            self.flush(flow)
            style = b.style_of(node.get("style"))
            before = flow.align
            flow.align = _alignment(node, style, "center" if tag == "center" else before)
            self.visit_all(node.children, self._styled(style, marks), flow)
            self.flush(flow)
            flow.align = before
        elif tag.startswith("ri:"):
            # A pointer on its own, left behind by an old conversion.
            self._link(Node("ac:link", {}, [node]), marks, flow)
        else:
            self.visit_all(node.children, self._inline_marks(node, marks), flow)

    # --- Text ---

    def _inline_marks(self, node: Node, marks: Marks) -> Marks:
        if kind := _MARKS.get(node.tag):
            marks = with_mark(marks, kind)
        elif node.tag == "font" and (color := b.color_name(node.get("color"))):
            marks = with_mark(marks, "textColor", {"stringValue": color})
        elif node.tag == "mark":
            marks = with_mark(marks, "backgroundColor", {"stringValue": "yellow"})
        if style := node.get("style"):
            marks = self._styled(b.style_of(style), marks)
        return marks

    @staticmethod
    def _styled(style: Mapping[str, str], marks: Marks) -> Marks:
        if not style:
            return marks
        if value := style.get("color"):
            color = b.color_name(value)
            if color:
                marks = with_mark(marks, "textColor", {"stringValue": color})
            elif "textColor" in marks:
                marks = {key: attrs for key, attrs in marks.items() if key != "textColor"}
        ground = style.get("background-color") or style.get("background")
        if ground and (color := b.color_name(ground, background=True)):
            marks = with_mark(marks, "backgroundColor", {"stringValue": color})
        weight = style.get("font-weight", "")
        if weight in ("bold", "bolder") or (weight.isdigit() and int(weight) >= 600):
            marks = with_mark(marks, "bold")
        if style.get("font-style") in ("italic", "oblique"):
            marks = with_mark(marks, "italic")
        line = style.get("text-decoration", "") + style.get("text-decoration-line", "")
        if "underline" in line:
            marks = with_mark(marks, "underline")
        if "line-through" in line:
            marks = with_mark(marks, "strike")
        return marks

    def _paragraph(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        style = b.style_of(node.get("style"))
        before = flow.align, flow.indent, flow.in_paragraph
        flow.align = _alignment(node, style, flow.align)
        flow.indent = _indentation(style)
        flow.in_paragraph = True
        self.visit_all(node.children, self._styled(style, marks), flow)
        self.flush(flow)
        flow.align, flow.indent, flow.in_paragraph = before

    def _heading(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        style = b.style_of(node.get("style"))
        before, self.in_heading = self.in_heading, True
        blocks = self.blocks(node.children, self._styled(style, marks))
        self.in_heading = before
        align = _alignment(node, style, flow.align)
        level = _HEADINGS[node.tag]
        for block in blocks:
            own = b.own(block)
            if own["type"] == "paragraph":
                inline = b.without_whole_bold(own.get("content") or [])
                block["content"][0] = b.content_node(
                    "heading", inline, level=level, isToggleable=False, textAlignment=align
                )
            flow.blocks.append(block)

    def _break(self, node: Node, marks: Marks, flow: Flow) -> None:
        flow.line_break()

    def _rule(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.add(flow, self.block({"type": "divider"}))

    def _raised(self, node: Node, marks: Marks, flow: Flow) -> None:
        """Superscript and subscript: as the characters that look so, where they exist. In wiki
        markup the others keep the signs they were written with: "10^ab^" is not "10ab"."""
        text = node.text()
        found = raised(text, below=node.tag == "sub")
        if found is not None and not any(True for _ in node.nodes()):
            self._text(found, marks, flow)
            return
        if text.strip():
            self.lose("style.script")
        sign = node.get("sign")
        self._text(sign, marks, flow)
        self.visit_all(node.children, marks, flow)
        self._text(sign, marks, flow)

    def _pre(self, node: Node, marks: Marks, flow: Flow) -> None:
        anchors = {key: attrs for key, attrs in marks.items() if key.startswith("commentAnchor")}
        run: list[Json] = []
        links: list[Node] = []

        def gather(children: list[Node | str], marks: Marks) -> None:
            for child in children:
                if isinstance(child, str):
                    if child:
                        run.append(b.text_node(child, marks))
                elif child.tag == "br":
                    run.append(b.text_node("\n", marks))
                elif child.tag == "ac:inline-comment-marker":
                    gather(child.children, self._anchored(child, marks))
                elif child.tag not in _UNSEEN:
                    if child.tag == "a" and child.get("href").strip():
                        # Its words alone: a comment on them stays in the code.
                        links.append(Node("a", {"href": child.get("href")}, [child.text()]))
                    gather(child.children, marks)

        # A picture or a macro inside: as text it would go, so the element is read as any other.
        if any(
            inner.tag in _DRAWN or (inner.tag.startswith("ac:") and inner.tag != _MARKER)
            for inner in node.walk()
        ):
            self.flush(flow)
            for block in self.blocks(node.children, with_mark(marks, "code")):
                flow.blocks.append(block)
            return
        gather(node.children, anchors)
        run = b.merged(run)
        if run:
            run[0]["text"] = run[0]["text"].removeprefix("\n")
            run[-1]["text"] = run[-1]["text"].rstrip()
        run = [part for part in run if part["text"]]
        self.flush(flow)
        if run:
            code = b.code_node("", "text")
            code["content"] = run
            flow.blocks.append(self.block(code))
        if links:
            inside = [node for link in links for node in b.as_lines(self.blocks([link])).inline()]
            flow.blocks.extend(self._links_under(inside, b.words_of(run)))

    def _links_under(self, inline: list[Json], said: str) -> list[Json]:
        """The links among ``inline`` for the line under a place that holds words alone, such as
        code. Those whose address is in ``said``, the words of that place, are only counted."""
        out: list[Json] = []
        for node in b.merged(inline):
            marks = {mark["type"]: mark.get("attrs", {}) for mark in node.get("marks") or []}
            if node["type"] != "pageMention":
                if "link" not in marks:
                    continue
                address = re.sub(r"^(?:https?://|mailto:)", "", marks["link"]["href"])
                if address.rstrip("/").casefold() in said.casefold():
                    self.lose("link.no_place")
                    continue
            self.lose("link.no_place")
            out.extend([b.text_node(" ", PLAIN), node] if out else [node])
        return [self.paragraph(out)] if b.trimmed(out) else []

    # --- Lists ---

    def _list(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        ordered = node.tag == "ol"
        kind = "numberedListItem" if ordered else "bulletListItem"
        tasks = "inline-task-list" in node.get("class")
        if ordered and flow.blocks and b.own(flow.blocks[-1])["type"] == kind:
            # Two lists in a row count from one each; the editor would go on counting.
            flow.blocks.append(self.paragraph([]))
        items: list[Json] = []
        for child in node.children:
            if isinstance(child, str):
                if child.strip():
                    items.append(self._item([child], marks, kind))
            elif child.tag == "li":
                if tasks or child.get("data-inline-task-id"):
                    checked = "checked" in child.get("class").split()
                    items.append(
                        self._item(child.children, marks, "checkListItem", checked=checked)
                    )
                else:
                    style = b.style_of(child.get("style"))
                    items.append(self._item(child.children, self._styled(style, marks), kind))
            else:
                # A list straight in a list: it belongs to the item before it.
                inside = self.blocks([child], marks)
                if items and child.tag in ("ul", "ol"):
                    b.nest(items[-1], inside)
                else:
                    items.extend(inside)
        if ordered and items and b.own(items[0])["type"] == kind:
            start = node.get("start")
            if start.isdigit() and int(start) != 1:
                items[0]["content"][0]["attrs"]["start"] = int(start)
        flow.blocks.extend(items)

    def _item(self, children: list[Node | str], marks: Marks, kind: str, **attrs: Any) -> Json:
        return self.headed(self.blocks(children, marks), kind, **attrs)

    def headed(self, inside: list[Json], kind: str, **attrs: Any) -> Json:
        """A block whose own text is the first paragraph of ``inside``, the rest nested in it."""
        inline: list[Json] = []
        if inside and b.own(inside[0])["type"] == "paragraph":
            first = inside.pop(0)
            own = b.own(first)
            inline = own.get("content") or []
            if own["attrs"]["textAlignment"] != "left":
                attrs = {"textAlignment": own["attrs"]["textAlignment"], **attrs}
            inside = [*b.nested(first), *inside]
        return self.block(b.content_node(kind, inline, **attrs), inside)

    def _loose_item(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.add(flow, self._item(node.children, marks, "bulletListItem"))

    def _definition(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        if node.tag == "dt":
            self.visit_all(node.children, with_mark(marks, "bold"), flow)
            self.flush(flow)
            return
        for block in self.blocks(node.children, marks):
            self._put(flow.blocks, block, 1)

    def _task_list(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        for child in node.children:
            if isinstance(child, str):
                if child.strip():
                    flow.blocks.extend(self.blocks([child], marks))
            elif child.tag == "ac:task":
                flow.blocks.append(self._task(child, marks))
            else:
                inside = self.blocks([child], marks)
                if flow.blocks:
                    b.nest(flow.blocks[-1], inside)
                else:
                    flow.blocks.extend(inside)

    def _task(self, node: Node, marks: Marks) -> Json:
        status = node.child("ac:task-status")
        done = status is not None and status.text().strip().lower() == "complete"
        body = [child for child in node.children if isinstance(child, str) or child is not status]
        return self._item(body, marks, "checkListItem", checked=done)

    def _loose_task(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.add(flow, self._task(node, marks))

    def _quote(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        flow.blocks.extend(self.quoted(self.blocks(node.children, marks)))

    def quoted(self, inside: list[Json]) -> list[Json]:
        """A quote holds text: its paragraphs become its lines, the rest goes under it."""
        out: list[Json] = []
        run: list[Json] = []

        def close() -> None:
            inline = b.trimmed(run)
            if inline:
                out.append(self.block(b.quote_node(inline)))
            run.clear()

        for block in inside:
            own = b.own(block)
            if own["type"] == "paragraph" and own.get("content"):
                if run:
                    run.append(b.BREAK)
                run.extend(own["content"])
                if below := b.nested(block):
                    close()
                    b.nest(out[-1], below)
                continue
            close()
            if out and b.own(out[-1])["type"] == "quote" and block["type"] != "columnList":
                b.nest(out[-1], [block])
            else:
                out.append(block)
        close()
        return out

    def _details(self, node: Node, marks: Marks, flow: Flow) -> None:
        summary = node.child("summary")
        title = b.as_lines(self.blocks(summary.children, marks) if summary else [])
        rest = [child for child in node.children if child is not summary]
        self.toggle(flow, title.inline(), [*title.media, *self.blocks(rest, marks)])

    def toggle(self, flow: Flow, title: list[Json], inside: list[Json]) -> None:
        self.add(flow, self.block(b.content_node("toggleListItem", title), inside))

    # --- Tables ---

    def _table(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        rows = list(table_rows(node))
        for caption in (child for child in node.nodes() if child.tag == "caption"):
            flow.blocks.extend(self.blocks(caption.children, with_mark(marks, "bold")))
        filled = [row for row in rows if row]
        if not filled:
            return

        def read(row: list[Node]) -> list[tuple[Node, list[Json]]]:
            return [(cell, self._cell_blocks(cell, marks)) for cell in row]

        only = read(filled[0]) if len(filled) == 1 else None
        if only and self._is_layout(only):
            self.lose("table.as_layout")
            cells = [blocks for _, blocks in only]
            if len(cells) == 1:
                flow.blocks.extend(cells[0])
            else:
                flow.blocks.append(b.columns(self.ids, cells, [1.0] * len(cells)))
            return
        after: list[Json] = []
        kinds: set[str] = set()
        # A row at a time: the blocks of all cells of a long table would take far more memory.
        grid = [
            [self._cell(cell, blocks, after, kinds) for cell, blocks in (row and only) or read(row)]
            for row in rows
        ]
        flow.blocks.extend(self.table(grid, _column_widths(node)))
        flow.blocks.extend(after)
        for kind in sorted(kinds):
            self.lose("table.nested" if kind == "table" else "table.cell_block", block=kind)

    def table(self, rows: list[list[Cell]], widths: list[int | None] | None = None) -> list[Json]:
        """A table as a block, if any cell is left. Past what one page has room for, a row is one
        cell with all its words."""
        node, places = lay_out(rows, widths, self.room)
        if places is None:
            self.lose("table.too_large")
        else:
            self.room -= places
        return [self.block(node)] if node is not None else []

    def _cell_blocks(self, node: Node, marks: Marks) -> list[Json]:
        style = b.style_of(node.get("style"))
        style.pop("background-color", None)
        style.pop("background", None)
        columns, self.in_columns = self.in_columns, True
        blocks = self.blocks(node.children, self._styled(style, marks))
        self.in_columns = columns
        return blocks

    def _is_layout(self, row: list[tuple[Node, list[Json]]]) -> bool:
        """Whether a table of one row was there to put things side by side, or in a box, before
        Confluence had layouts: it holds what no cell can."""
        if len(row) > 5 or any(cell.tag == "th" for cell, _ in row):
            return False
        if len(row) > 1 and self.in_columns:
            return False
        return any(
            b.own(block)["type"] not in ("paragraph", "heading")
            for _, blocks in row
            for block in blocks
        )

    def _cell(self, node: Node, blocks: list[Json], after: list[Json], kinds: set[str]) -> Cell:
        """A cell holds one run of text: its blocks become lines, and what is no text at all
        goes under the table."""
        aligned = {b.own(block).get("attrs", {}).get("textAlignment") for block in blocks}
        lines = b.as_lines(blocks)
        kinds |= lines.kinds
        for block in lines.media:
            if b.own(block)["type"] == "image" and _is_icon(b.own(block)):
                continue
            after.append(block)
        style = b.style_of(node.get("style"))
        align = _alignment(node, style, aligned.pop() if len(aligned) == 1 else "left")
        return Cell(
            content=lines.inline(),
            header=node.tag == "th",
            colspan=_span(node.get("colspan"), 1),
            rowspan=_span(node.get("rowspan"), 1),
            background=_cell_color(node, style),
            align=align or "left",
        )

    def _loose_cell(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        flow.blocks.extend(self.blocks(node.children, marks))

    # --- Layouts ---

    def _layout_section(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.flush(flow)
        cells = [child for child in node.nodes() if child.tag == "ac:layout-cell"]
        stray = [
            child
            for child in node.children
            if isinstance(child, str) or child.tag != "ac:layout-cell"
        ]
        flow.blocks.extend(self.blocks(stray, marks))
        widths = _SECTION_WIDTHS.get(node.get("ac:type"))
        if widths is None or len(widths) != len(cells):
            widths = (1.0,) * len(cells)
        flow.blocks.extend(
            self.side_by_side(
                [(cell.children, width) for cell, width in zip(cells, widths, strict=True)], marks
            )
        )

    def side_by_side(self, cells: list[tuple[list[Node | str], float]], marks: Marks) -> list[Json]:
        """Columns; one after the other where columns already are."""
        nested = self.in_columns
        self.in_columns = nested or len(cells) > 1
        read = [self.blocks(children, marks) for children, _ in cells]
        self.in_columns = nested
        if len(cells) < 2 or nested:
            if len(cells) > 1:
                self.lose("layout.nested")
            return [block for blocks in read for block in blocks]
        return [b.columns(self.ids, read, [width for _, width in cells])]

    # --- Links ---

    def link(
        self,
        flow: Flow,
        marks: Marks,
        label: list[Node | str],
        href: str | None,
        fallback: str,
        *,
        title: str | None = None,
    ) -> None:
        """A link with its label, or its words alone when there is nowhere to go. ``title``: that
        of the page it goes to. A link that reads as it becomes a mention, which follows the page
        when it is renamed."""
        written = "".join(_all_text(label))
        words = " ".join(written.split())
        if words and isinstance(href, Unsaid):
            self.lose("link.missing", "missing", to="page")
            href, title = href.worded, None
        inner = with_mark(marks, "link", {"href": href}) if href else marks
        pictures = any(
            node.tag in ("ac:image", "img")
            for child in label
            if isinstance(child, Node)
            for node in child.walk()
        )
        # What a mention cannot show, beside the title of its page.
        more = any(
            node.tag in _DRAWN or node.tag.startswith("ac:")
            for child in label
            if isinstance(child, Node)
            for node in child.walk()
        )
        if href and title is not None and not (more or self.in_heading or self.words_only):
            page_id = _page_id(href)
            if page_id and (not words or words.casefold() == " ".join(title.split()).casefold()):
                # The spaces at the ends of the label are those of the sentence.
                if written[:1].isspace():
                    flow.text(" ", marks)
                self.mention(flow, marks, page_id)
                if words and written[-1:].isspace():
                    flow.text(" ", marks)
                return
        before = len(flow.run), len(flow.blocks), len(flow.icons)
        self.visit_all(label, inner, flow)
        if (len(flow.run), len(flow.blocks), len(flow.icons)) == before:
            # A label may hold no words and still show something, such as a status.
            self._text(fallback, inner, flow)
            return
        blocks = (len(flow.blocks), len(flow.icons)) != before[1:]
        if href and not words and not blocks and not any(map(_linked, flow.run[before[0] :])):
            # A date alone cannot be a link either.
            self._text(f" {title or fallback or href}", inner, flow)
        if pictures and not words and href and blocks:
            # A picture cannot be a link: the address stays under it.
            self.lose("image.link")
            self.flush(flow)
            self._text(title or fallback or href, inner, flow)
            self.flush(flow)

    def mention(self, flow: Flow, marks: Marks, page_id: str) -> None:
        node: Json = {"type": "pageMention", "attrs": {"pageId": page_id}}
        styles = [{"type": kind} for kind in ("bold", "italic", "strike") if kind in marks]
        if styles:
            node["marks"] = styles
        flow.atom(node)

    def _anchor(self, node: Node, marks: Marks, flow: Flow) -> None:
        """``<a href>``: a link of the web, or an address of the site written by hand."""
        style = {
            key: value
            for key, value in b.style_of(node.get("style")).items()
            if key not in ("color", "text-decoration")
        }
        marks = self._styled(style, marks)
        href = node.get("href").strip()
        if not href:
            self.visit_all(node.children, marks, flow)
            return
        found = self.resolve(href)
        self.link(flow, marks, node.children, found, href)
        if found is None and not href.startswith("#"):
            address = _hidden_address(href, "".join(_all_text(node.children)))
            if address:
                self._text(f" ({address})", marks, flow)

    def resolve(self, href: str) -> str | None:
        """Where an address of the source goes now. One that is not of the site stays as it is;
        None when nothing safe or existing is behind it."""
        if href.startswith("#"):
            self.outgoing.append(Outgoing("anchor", href, None))
            self.lose("link.anchor")
            return None
        address = read_address(href, self.links.base_url)
        if address is None:
            if re.match(r"(?i)https?://[^\s/]|mailto:\S", href):
                self.outgoing.append(Outgoing("web", href, href))
                return href
            if href.startswith("//"):
                return self.resolve(f"https:{href}")
            self.outgoing.append(Outgoing("web", href, None))
            self.lose("link.address", scheme=urlsplit(href).scheme[:16] if ":" in href else "")
            return None
        return self._go(address, href)

    def _go(self, address: Address, href: str) -> str | None:
        """An address of the site itself."""
        kind, target, found = address.kind, address.target, None
        if kind == "content":
            found = self.links.content(target)
        elif kind in ("page", "blog"):
            found = self.links.page(address.space_key, target)
        elif kind == "space":
            found = self.links.page(target, "")
        elif kind == "attachment":
            file = self.links.attachment(target, content_id=address.content_id)
            found = file.url if file else None
        elif kind == "issue":
            found = self.links.issue(target)
        absolute = address.absolute
        self.outgoing.append(Outgoing(kind, target or href, found))
        if found is None:
            if kind == "issue" and absolute:
                # An issue that was not imported is still in its Jira.
                return absolute
            self.lose("link.missing", "missing", to=kind)
            # The address of the old site, for as long as it answers.
            return absolute if kind != "attachment" else None
        if address.fragment:
            self.lose("link.anchor")
        return found

    def _link(self, node: Node, marks: Marks, flow: Flow) -> None:
        """``ac:link``: to anything Confluence knows by name."""
        body = node.child("ac:link-body", "ac:plain-text-link-body")
        target = next((child for child in node.nodes() if child.tag.startswith("ri:")), None)
        label: list[Node | str] = body.children if body is not None else []
        if body is None:
            label = [
                child
                for child in node.children
                if child is not target and not (isinstance(child, str) and not child.strip())
            ]
        self.point(target, node.get("ac:anchor"), label, marks, flow)

    def point(
        self,
        target: Node | None,
        anchor: str,
        label: list[Node | str],
        marks: Marks,
        flow: Flow,
    ) -> None:
        if target is None:
            # To a place of this page, or to the page itself.
            self.outgoing.append(Outgoing("anchor", f"#{anchor}", None))
            self.lose("link.anchor")
            self.link(flow, marks, label, None, anchor)
            return
        kind = target.tag.removeprefix("ri:")
        if kind in ("page", "blog-post"):
            title = target.get("ri:content-title")
            space = target.get("ri:space-key") or None
            named = title or self.home.title or ""
            found = self.links.page(space or self.home.space_key, title) if title or space else None
            outgoing = "page" if kind == "page" else "blog"
            self.outgoing.append(Outgoing(outgoing, f"{space or ''}:{title}", found))
            if found is None:
                self.lose("link.missing", "missing", to=outgoing)
            elif anchor:
                self.lose("link.anchor")
            self.link(flow, marks, label, found, title or space or anchor, title=named or None)
        elif kind == "attachment":
            name = target.get("ri:filename")
            file = self.file(target)
            self.link(flow, marks, label, file.url if file else None, name)
        elif kind == "url":
            address = target.get("ri:value")
            found = self.resolve(address)
            self.link(flow, marks, label, found, address)
        elif kind == "user":
            self.person(
                target.get("ri:userkey") or target.get("ri:account-id"),
                target.get("ri:username"),
                marks,
                flow,
                label,
            )
        elif kind == "space":
            key = target.get("ri:space-key")
            found = self.links.page(key, "")
            self.outgoing.append(Outgoing("space", key, found))
            if found is None:
                self.lose("link.missing", "missing", to="space")
            self.link(flow, marks, label, found, key)
        elif kind == "content-entity":
            content_id = target.get("ri:content-id")
            found = self.links.content(content_id)
            self.outgoing.append(Outgoing("content", content_id, found))
            if found is None:
                self.lose("link.missing", "missing", to="content")
            self.link(flow, marks, label, found, content_id)
        elif kind == "shortcut":
            word = f"{target.get('ri:parameter')}@{target.get('ri:key')}"
            self.outgoing.append(Outgoing("shortcut", word, None))
            self.lose("link.shortcut", key=target.get("ri:key"))
            self.link(flow, marks, label, None, word)
        else:
            self.lose("link.unknown", "missing", to=kind[:40])
            self.link(flow, marks, label, None, " ".join(target.attrs.values()))

    def person(
        self,
        key: str,
        username: str,
        marks: Marks,
        flow: Flow,
        label: list[Node | str] | None = None,
    ) -> None:
        found = None
        for name in (key, username):
            found = found or (self.links.person(name) if name else None)
        user_id = found.user_id if found else None
        self.outgoing.append(
            Outgoing("user", key or username, f"user:{user_id}" if user_id else None)
        )
        if found is None:
            self.lose("user.unknown", "missing")
        elif user_id is None:
            self.lose("user.without_account")
        if label and "".join(_all_text(label)).strip():
            self.visit_all(label, marks, flow)
        elif user_id and not self.words_only:
            flow.atom({"type": "userMention", "attrs": {"userId": user_id}})
        else:
            name = found.name if found else username or self.phrase("someone")
            self._text(f"@{name}", marks, flow)

    # --- Files and pictures ---

    def file(self, target: Node) -> File | None:
        """The attachment ``ri:attachment`` names, of this page or of the one inside it."""
        name = target.get("ri:filename")
        within = next(target.nodes(), None)
        space, title, content_id = self.home.space_key, self.home.title, None
        if within is not None:
            if within.tag == "ri:content-entity":
                content_id = within.get("ri:content-id") or None
            elif within.get("ri:content-title"):
                title = within.get("ri:content-title")
                space = within.get("ri:space-key") or space
        return self.attachment(name, space, title, content_id)

    def attachment(
        self,
        name: str,
        space_key: str | None = None,
        page_title: str | None = None,
        content_id: str | None = None,
    ) -> File | None:
        found = None
        if name:
            found = self.links.attachment(
                name, space_key=space_key, page_title=page_title, content_id=content_id
            )
        self.outgoing.append(Outgoing("attachment", name, found.url if found else None))
        if found is None:
            self.lose("attachment.missing", "missing")
        return found

    def _image(self, node: Node, marks: Marks, flow: Flow) -> None:
        target = next((child for child in node.nodes() if child.tag.startswith("ri:")), None)
        caption = node.child("ac:caption")
        lines = b.as_lines(self._plainly(caption.children) if caption else [])
        words = b.words_of(lines.inline())
        under = [*lines.media, *self._links_under(lines.inline(), words)]
        words = words or node.get("ac:title")
        width = _pixels(node.get("ac:width") or node.get("ac:original-width"))
        if not node.get("ac:width") and node.get("ac:thumbnail") == "true":
            width = _THUMBNAIL_WIDTH
        height = _pixels(node.get("ac:height"))
        align = node.get("ac:align")
        url, name = "", node.get("ac:alt")
        if target is not None and target.tag == "ri:attachment":
            name = target.get("ri:filename")
            file = self.file(target)
            url = file.url if file else ""
        elif target is not None and target.tag == "ri:url":
            if self._own_icon(target.get("ri:value"), name, marks, flow):
                if words:
                    self._text(f" {words}", marks, flow)
                if under:
                    self.add(flow, *under)
                return
            url, name = self._image_address(target.get("ri:value"), name)
        self.picture(flow, marks, url, name, words, width, height, align)
        if under:
            self.add(flow, *under)

    def _plainly(self, children: list[Node | str]) -> list[Json]:
        before, self.words_only = self.words_only, True
        blocks = self.blocks(children)
        self.words_only = before
        return blocks

    def _html_image(self, node: Node, marks: Marks, flow: Flow) -> None:
        style = b.style_of(node.get("style"))
        width = _pixels(node.get("width") or style.get("width", ""))
        height = _pixels(node.get("height") or style.get("height", ""))
        source, said = node.get("src").strip(), node.get("alt") or node.get("title")
        if re.search("emotic|emoji", node.get("class")):
            names = (
                node.get("data-emoji-short-name"),
                node.get("data-emoticon-name"),
                *re.findall(r"\bemoticon-([\w-]+)", node.get("class")),
                _file_name(source),
                said,
            )
            fallback = node.get("data-emoji-fallback")
            sign = fallback if fallback and not fallback.startswith(":") else _emoji(source)
            sign = sign or next(filter(None, map(sign_of, names)), None) or said
            if sign:
                self._text(sign, marks, flow)
                return
        if self._own_icon(source, said, marks, flow):
            return
        if not source:
            if said:
                self._text(said, marks, flow)
            else:
                self.lose("image.address", "missing")
            return
        url, name = self._image_address(source, node.get("alt"))
        self.picture(flow, marks, url, name, node.get("title"), width, height, node.get("align"))

    def _own_icon(self, address: str, alt: str, marks: Marks, flow: Flow) -> bool:
        """The icons of Confluence and Jira themselves, which pages carry as pictures: the
        character for what they are, or their name. False when it is a picture like any other."""
        address = address.strip()
        sign = _emoji(address)
        site, found = _site_icon(address)
        if found is not None and sign is None:
            name, folder = found["name"], found["folder"]
            sign = sign_of(name)
            if sign is None and (_TELLING.search(folder) or name.startswith("priority_")):
                sign = alt or f":{name.removeprefix('priority_')}:"
            own = site or address.startswith(("/", f"{self.links.base_url}/"))
        else:
            own = _PLACEHOLDER in address
        if sign is None and not own:
            return False
        if sign or alt:
            self._text(sign or alt, marks, flow)
        else:
            self.lose("image.address", "missing")
        return True

    def _image_address(self, address: str, name: str) -> tuple[str, str]:
        """Where a picture is: in Syna when it was a file of the site, else on the web."""
        address = address.strip()
        read = read_address(address, self.links.base_url)
        last = unquote(address.split("?")[0].rstrip("/").rsplit("/", 1)[-1])[:200]
        if address.startswith("data:"):
            last = ""
        if read is not None and read.kind == "attachment":
            file = self.links.attachment(read.target, content_id=read.content_id)
            self.outgoing.append(Outgoing("attachment", read.target, file.url if file else None))
            if file is not None:
                return file.url, file.name
            self.lose("attachment.missing", "missing")
            return "", name or read.target
        if read is None and re.match(r"(?i)https?://[^\s/]", address):
            self.outgoing.append(Outgoing("web", address, address))
            return address, name or last
        self.lose("image.address", "missing")
        return "", name or last

    def picture(
        self,
        flow: Flow,
        marks: Marks,
        url: str,
        name: str,
        caption: str = "",
        width: int | None = None,
        height: int | None = None,
        align: str = "",
    ) -> None:
        small = min(size for size in (width, height, 9999) if size) <= _ICON_SIZE
        if small and not caption and (sign := sign_of(name)):
            self._text(sign, marks, flow)
            return
        if not url:
            # The place of a picture that is not there, by its name.
            shown = self.phrase("image", name=name) if name else self.phrase("image_unnamed")
            self._text(shown, with_mark(marks, "italic"), flow)
            if caption and caption != name:
                self._text(f" {caption}", marks, flow)
            return
        if name and _VIDEO_NAME.search(name):
            self.add(flow, self.block(b.media_node("video", url, name, caption)))
            return
        align = align if align in ("center", "right") else flow.align
        block = self.block(b.image_node(url, name, caption, width, align))
        if small and flow.run and not caption:
            b.own(block)["attrs"].setdefault("previewWidth", width or height)
            flow.icons.append(block)
            return
        self.add(flow, block)

    def show_file(self, flow: Flow, file: File, caption: str = "") -> None:
        """A file as the block that suits it."""
        kind = "file"
        media = file.media_type or ""
        if media.startswith("image/") or _IMAGE_NAME.search(file.name):
            self.picture(flow, PLAIN, file.url, file.name, caption)
            return
        if media.startswith("video/") or _VIDEO_NAME.search(file.name):
            kind = "video"
        elif media.startswith("audio/") or _AUDIO_NAME.search(file.name):
            kind = "audio"
        self.add(flow, self.block(b.media_node(kind, file.url, file.name, caption)))

    # --- The small things of Confluence ---

    def _emoticon(self, node: Node, marks: Marks, flow: Flow) -> None:
        fallback = node.get("ac:emoji-fallback")
        name, short = node.get("ac:name"), node.get("ac:emoji-shortname")
        if fallback and not fallback.startswith(":"):
            self._text(fallback, marks, flow)
            return
        sign = sign_of(short)
        # Cloud calls "blue-star" every emoji the old editor had no name for.
        if sign is None and not (short and name == "blue-star"):
            sign = EMOTICONS.get(name) or sign_of(name)
        sign = sign or fallback or short or (f":{name}:" if name else "")
        if sign:
            self._text(sign, marks, flow)
        else:
            self.lose("image.address", "missing")

    def _area(self, node: Node, marks: Marks, flow: Flow) -> None:
        """A part of a picture that is a link."""
        label = node.get("alt") or node.get("title")
        self._anchor(Node("a", node.attrs, [label] if label else []), marks, flow)

    def _input(self, node: Node, marks: Marks, flow: Flow) -> None:
        """What a field of a form shows before anybody writes in it. A button says nothing
        here, and the note on the macro it is in says more."""
        kind = node.get("type").lower()
        if kind in ("checkbox", "radio"):
            self._text("☑ " if "checked" in node.attrs else "☐ ", marks, flow)
        elif kind in ("", "text", "number", "date", "email", "url", "tel", "search"):
            self._text(node.get("value") or node.get("placeholder"), marks, flow)

    def _time(self, node: Node, marks: Marks, flow: Flow) -> None:
        day = node.get("datetime")[:10]
        if _is_day(day):
            flow.atom({"type": "dateMention", "attrs": {"date": day, "remind": ""}})
        else:
            self._text(node.get("datetime") or node.text(), marks, flow)

    def _placeholder(self, node: Node, marks: Marks, flow: Flow) -> None:
        """What a template asks to write there: readers of the page did not see it."""
        if "".join(_all_text(node.children)).strip():
            self.lose("template.placeholder")
            grey = with_mark(with_mark(marks, "italic"), "textColor", {"stringValue": "gray"})
            self.visit_all(node.children, grey, flow)

    def _anchored(self, node: Node, marks: Marks) -> Marks:
        """The marks of a passage somebody commented on."""
        marker = node.get("ac:ref")
        if not marker or not "".join(_all_text(node.children)).strip():
            return marks
        self.markers.setdefault(marker)
        if marker not in self._threads:
            self._threads[marker] = self.links.thread(marker)
        thread = self._threads[marker]
        if thread is None:
            return marks
        return with_mark(marks, anchor_key(thread), {"threadId": thread})

    def _marker(self, node: Node, marks: Marks, flow: Flow) -> None:
        self.visit_all(node.children, self._anchored(node, marks), flow)

    def _literal(self, node: Node, marks: Marks, flow: Flow) -> None:
        """A plain text body outside of its macro: its lines as they are."""
        for index, line in enumerate(node.text().strip("\n").split("\n")):
            if index:
                flow.line_break()
            flow.text(line, marks)

    def _frame(self, node: Node, marks: Marks, flow: Flow) -> None:
        address = node.get("src") or node.get("data")
        source = node.child("source")
        if not address and source is not None:
            address = source.get("src")
        if address:
            handlers.show_address(self, flow, address)
        self.visit_all(node.children, marks, flow)

    # --- Cloud ---

    def _extension(self, node: Node, marks: Marks, flow: Flow) -> None:
        """``ac:adf-extension``: the new form, or what stands for it when it is not known."""
        shown = [child for child in node.nodes() if child.tag == "ac:adf-node"]
        if not shown or not any("".join(_all_text([child])).strip() for child in shown):
            self.visit_all(node.children, marks, flow)
            return
        for child in shown:
            self.visit(child, marks, flow)

    def _adf_node(self, node: Node, marks: Marks, flow: Flow) -> None:
        kind = node.get("type")
        said = {
            child.get("key"): child.text().strip()
            for child in node.nodes()
            if child.tag == "ac:adf-attribute"
        }
        body = [
            child
            for child in node.children
            if not (isinstance(child, Node) and child.tag == "ac:adf-attribute")
        ]
        if kind == "panel":
            tone, icon, color = _ADF_PANELS.get(said.get("panel-type", ""), ("note", "", ""))
            if picked := b.color_name(said.get("panel-color", ""), background=True):
                color = b.CALLOUT_COLOR[picked]
            self.boxed(flow, self.blocks(body, marks), [], tone, icon, color)
        elif kind == "decision-item":
            self.boxed(flow, self.blocks(body, marks), [], "decision", "", "")
        elif kind == "status":
            handlers.lozenge(self, said.get("text", ""), said.get("color", ""), marks, flow)
        else:
            self.visit_all(body, marks, flow)

    def boxed(
        self,
        flow: Flow,
        inside: list[Json],
        title: list[Json],
        tone: str = "note",
        icon: str = "",
        color: str = "",
    ) -> None:
        """A callout: its text is the title, or else the first paragraph."""
        self.flush(flow)
        inline = title
        if not inline and inside and b.own(inside[0])["type"] == "paragraph":
            first = inside.pop(0)
            inline = b.own(first).get("content") or []
            inside = [*b.nested(first), *inside]
        if inline or inside:
            flow.blocks.append(self.block(b.callout_node(inline, tone, icon, color), inside))

    # --- Macros ---

    def _macro(self, node: Node, marks: Marks, flow: Flow) -> None:
        handlers.macro(self, node, marks, flow)

    def included(self, space_key: str | None, title: str, excerpt: str | None) -> list[Json] | None:
        """The blocks of another page, or of an excerpt of it: None also when the page is there
        and the excerpt is not, so that a page is never shown where only a part of it was."""
        space_key = space_key or self.home.space_key
        key = (space_key, title, excerpt)
        if (
            not title
            or key in self.including
            or len(self.including) >= MAX_INCLUDES
            or self.included_count >= MAX_INCLUDED
            or self.included_length > MAX_INCLUDED_LENGTH
        ):
            return None
        self.included_count += 1
        text = self.links.include(space_key, title, excerpt)
        if text is None:
            return None
        self.included_length += len(text.text)
        if self.included_length > MAX_INCLUDED_LENGTH:
            return None
        before, self.home = self.home, Home(space_key, title)
        # The comments of that page are not of this one.
        markers, threads = self.markers, self._threads
        self.markers, self._threads = {}, _NoThreads()
        self.including.append(key)
        try:
            if excerpt is None:
                return self.convert(text)
            if text.format == "plain":
                return None
            found = handlers.excerpt_in(self.tree(text), excerpt)
            if found is None:
                return None
            handlers.count_hidden(self, found)
            return self.blocks(found)
        finally:
            self.including.pop()
            self.home, self.markers, self._threads = before, markers, threads


class _NoThreads(dict[str, str | None]):
    def __contains__(self, key: object) -> bool:
        return True

    def __missing__(self, key: str) -> None:
        return None


_ADF_PANELS = {
    "info": ("note", "info", "blue"),
    "note": ("note", "note", "blue"),
    "success": ("note", "check", "green"),
    "tip": ("note", "idea", "green"),
    "warning": ("warning", "alert", "amber"),
    "error": ("warning", "alert", "red"),
}
_MARKER = "ac:inline-comment-marker"
_MACRO = "ac:structured-macro"
type _Handler = Callable[[Converter, Node, Marks, Flow], None]
_ELEMENTS: dict[str, _Handler] = {
    "p": Converter._paragraph,
    **dict.fromkeys(_HEADINGS, Converter._heading),
    "br": Converter._break,
    "hr": Converter._rule,
    "sup": Converter._raised,
    "sub": Converter._raised,
    "pre": Converter._pre,
    "ul": Converter._list,
    "ol": Converter._list,
    "li": Converter._loose_item,
    "dt": Converter._definition,
    "dd": Converter._definition,
    "blockquote": Converter._quote,
    "details": Converter._details,
    "table": Converter._table,
    "td": Converter._loose_cell,
    "th": Converter._loose_cell,
    "a": Converter._anchor,
    "area": Converter._area,
    "img": Converter._html_image,
    "input": Converter._input,
    "iframe": Converter._frame,
    "embed": Converter._frame,
    "object": Converter._frame,
    "video": Converter._frame,
    "audio": Converter._frame,
    "time": Converter._time,
    "ac:layout-section": Converter._layout_section,
    "ac:task-list": Converter._task_list,
    "ac:task": Converter._loose_task,
    "ac:link": Converter._link,
    "ac:image": Converter._image,
    "ac:emoticon": Converter._emoticon,
    "ac:placeholder": Converter._placeholder,
    _MARKER: Converter._marker,
    "ac:plain-text-body": Converter._literal,
    "ac:plain-text-link-body": Converter._literal,
    "ac:adf-extension": Converter._extension,
    "ac:adf-node": Converter._adf_node,
    "ac:structured-macro": Converter._macro,
    "ac:macro": Converter._macro,
}


# --- Reading elements -------------------------------------------------------


def _all_text(children: list[Node | str]) -> Iterator[str]:
    """The words a reader sees in a label."""
    for child in children:
        if isinstance(child, str):
            yield child
        elif child.tag not in _UNSEEN:
            yield from _all_text(child.children)


def words_of(children: list[Node | str]) -> str:
    """The words of a tree with a line for each block, for when nothing better can be made."""
    parts: list[str] = []
    pending: list[Node | str] = list(reversed(children))
    while pending:
        node = pending.pop()
        if isinstance(node, str):
            parts.append(node)
        elif node.tag not in _UNSEEN:
            if node.tag not in _MARKS and node.tag not in ("a", "span"):
                parts.append("\n")
                pending.append("\n")
            pending.extend(reversed(node.children))
    return re.sub(r"\n{3,}", "\n\n", "".join(parts))


def _shut_extensions(tree: Node) -> None:
    """The macros of the new editor that hide their body, as those of the old one: empty. They
    hold it twice, the second time for who cannot draw the first."""
    for node in tree.walk():
        if node.tag != "ac:adf-extension":
            continue
        for part in node.walk():
            if part.get("key") == "extension-key" and hides(name := part.text().strip()):
                node.tag, node.attrs, node.children = _MACRO, {"ac:name": name}, []
                break


def _page_id(href: str) -> str | None:
    last = href.split("#")[0].split("?")[0].rstrip("/").rsplit("/", 1)
    return (
        last[1]
        if len(last) == 2 and last[0].endswith("/pages") and _UUID.fullmatch(last[1])
        else None
    )


def _hidden_address(href: str, words: str) -> str | None:
    """The address of a link that goes nowhere, unless its words already say it."""
    shown = unquote(href)
    if shown.lower().startswith(("javascript:", "data:", "vbscript:", "about:")):
        return None
    if shown.strip("/").casefold() in words.casefold() or href.casefold() in words.casefold():
        return None
    return shown if len(shown) < 500 else None


def _alignment(node: Node, style: Mapping[str, str], default: str) -> str:
    value = (style.get("text-align") or node.get("align")).lower()
    if value in ("center", "right", "justify", "left"):
        return value
    return default if default in ("center", "right", "justify") else "left"


def _indentation(style: Mapping[str, str]) -> int:
    """How many steps to the right: Confluence writes 30 pixels for each."""
    match = re.match(r"([\d.]+)\s*px", style.get("margin-left") or style.get("padding-left") or "")
    try:
        return min(round(float(match[1]) / 30), 6) if match else 0
    except ValueError:
        return 0


def _pixels(value: str) -> int | None:
    match = re.match(r"\s*(\d{1,5})(?:\.\d+)?\s*(px)?\s*$", value)
    size = int(match[1]) if match else 0
    return size or None


def _linked(node: Json) -> bool:
    return any(mark["type"] == "link" for mark in node.get("marks") or [])


def _file_name(address: str) -> str:
    return unquote(re.split(r"[?#]", address)[0].rstrip("/").rsplit("/", 1)[-1])


def _site_icon(address: str) -> tuple[bool, re.Match[str] | None]:
    """The file of an icon that comes with Confluence or Jira, and whether the address says it is
    of one of them."""
    for index, part in enumerate(re.split(r"[?#]", address)):
        odd = max((found.end() for found in _NOT_IN_ICONS.finditer(part)), default=0)
        at = part.find(_ICONS, max(odd - len(_ICONS), 0))
        if at >= 0 and (found := _ICON_FILE.fullmatch(part, at + len(_ICONS))):
            return at == index == 0 or part.endswith(_SITES, 0, at), found
    return False, None


def _emoji(address: str) -> str | None:
    """The emoji a picture is named after, as the sites that serve them do."""
    codes: list[int] = []
    for part in re.split(r"[?#]", address):
        folder, _, name = part.rpartition("/")
        if (found := _EMOJI.fullmatch(name)) and "emoji" in folder.lower():
            codes = [int(code, 16) for code in found["codes"].split("-")]
            break
    if not codes or max(codes) > sys.maxunicode or category(chr(codes[0])) != "So":
        return None
    sign = "".join(map(chr, codes))
    return sign if not any(category(char) == "Cs" for char in sign) else None


def _is_icon(image: Json) -> bool:
    return (image["attrs"].get("previewWidth") or 9999) <= _ICON_SIZE


def _is_day(value: str) -> bool:
    try:
        return bool(_DAY.fullmatch(value)) and date.fromisoformat(value) is not None
    except ValueError:
        return False


def _span(value: str, default: int) -> int:
    value = value.strip()
    return int(value) if value.isdigit() and len(value) < 6 else default


def _cell_color(node: Node, style: Mapping[str, str]) -> str:
    named = _HIGHLIGHT.search(node.get("class"))
    for value in (
        style.get("background-color"),
        style.get("background"),
        node.get("data-highlight-colour"),
        node.get("bgcolor"),
        named[1] if named else None,
    ):
        if value and (color := b.color_name(value, background=True)):
            # Grey is how a header looks anyway.
            return "default" if color == "gray" and node.tag == "th" else color
    return "default"


def table_rows(table: Node) -> Iterator[list[Node]]:
    """The cells of a table row by row. Text left outside of the cells is a cell too."""
    for child in table.children:
        if isinstance(child, str):
            if child.strip():
                yield [Node("td", {}, [child])]
        elif child.tag == "tr":
            row: list[Node] = []
            for cell in child.children:
                if isinstance(cell, str):
                    if cell.strip():
                        row.append(Node("td", {}, [cell]))
                elif cell.tag in ("td", "th"):
                    row.append(cell)
                elif cell.tag not in _UNSEEN:
                    row.append(Node("td", {}, [cell]))
            yield row
        elif child.tag in ("thead", "tbody", "tfoot"):
            yield from table_rows(child)
        elif child.tag in ("td", "th"):
            yield [child]
        elif child.tag != "caption" and child.tag not in _UNSEEN:
            yield [Node("td", {}, [child])]


def _column_widths(table: Node) -> list[int | None]:
    columns = [
        column
        for child in table.nodes()
        if child.tag in ("colgroup", "col")
        for column in ([child] if child.tag == "col" else child.nodes())
    ]
    widths: list[int | None] = []
    for column in columns:
        value = b.style_of(column.get("style")).get("width") or column.get("width")
        width = _pixels(value)
        if width is None and (share := re.match(r"\s*([\d.]+)%", value)):
            try:
                width = round(float(share[1]) * _PAGE_WIDTH / 100) or None
            except ValueError:
                width = None
        widths.extend([width] * min(_span(column.get("span"), 1), 100))
    return widths
