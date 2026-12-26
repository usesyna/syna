"""Markdown to page content and back.

:func:`markdown_to_page_content` turns Markdown (CommonMark with tables,
strikethrough and task lists, optionally Obsidian ``[[wikilinks]]``) into the
ProseMirror JSON of a doc page, the layout described in ``syna.pages.document``:
``document.replace_content(doc, content)`` writes it into a Yjs document.
:func:`page_content_to_markdown` goes the other way, for export.

Toggle lists, callouts, columns and the list of child pages have no Markdown of their own,
so they travel as fenced directives, one per block, closed by a line of at least as many colons::

    :::toggle
    Title of the toggle, with **marks**

    The blocks shown when it opens.
    :::

    :::callout tone=warning
    Text of the callout. Tones: note (the default), decision and warning.
    Optional icon=note|flag|alert|idea|info|check|star|question and
    color=gray|green|amber|red|blue|orange replace what the tone shows.
    :::

    ::::columns
    :::column width=1.4
    Blocks of the first column.
    :::
    :::column
    Blocks of the second column.
    :::
    ::::

    :::child-pages
    :::

    :::image width=320 preview=false
    ![name](/api/v1/attachments/<id>/content)

    Caption of the image
    :::

    :::file
    [report.pdf](/api/v1/attachments/<id>/content)
    :::

The first paragraph of a toggle or a callout is its own text and the blocks after it are
nested in it; ``empty`` in the opening line (``:::toggle empty``) says it has no text of its own.
A directive that holds others opens with more colons than they do. ``width`` is the share of
the row a column takes (1 by default). The parser always reads directives; the writer produces
them only when asked (``directives=True``, which is what keeps a page lossless for agents):
otherwise the blocks of columns are written one column after the other, in reading order,
a toggle or a callout is written as its plain text and the list of child pages, which holds
no text of its own, is left out. ``:::child-pages`` stands for the block that lists the
sub-pages of the page (``childPages``, see ``syna.pages.document``): it holds nothing, so it
is written as the opening line and the closing line, and read as well from its opening line
alone when the next line is not a closing line of the same length. ``:::image`` and ``:::file``
hold an image or a link to the file, then optionally its caption as plain text: ``width`` is
the width of the image preview, ``preview=false`` hides the preview and ``unnamed`` says a file
has no name of its own (its link then shows the address). A file block is always written as a
directive, an image only when it has a caption or such a setting; the target goes through the
image resolver. A directive that does not parse (an unknown name, no closing line, fewer than
two columns) leaves its blocks in the page as plain blocks.

``:::table-of-contents`` and ``:::breadcrumb`` hold nothing, like ``:::child-pages``.
``:::database-filter dates=this_month person=me`` holds nothing either: it is the one filter of
the databases shown in the page, ``dates`` a period of the filters of a view or two days joined
by two dots, ``person`` a user id or ``me``.
``:::embed`` and ``:::bookmark`` hold one link of the web: the first shows it in the page
(a video, a map, a file of Figma or Drive), the second as a card with its title and, in a
second paragraph, its description. ``:::button`` holds one link: what it opens or does.
``::::tabs`` holds ``:::tab`` directives; the first paragraph of each is its title and the
blocks after it are what it shows. A formula is a fenced block of language ``math``, in LaTeX.

Markdown is untrusted input: raw HTML is kept as text, link and image targets go
through resolvers, and only ``http``, ``https``, ``mailto`` and relative
targets are kept by default.

Blocks produced: ``paragraph``, ``heading`` (levels 1 to 3; deeper headings
become level 3), ``bulletListItem``, ``numberedListItem``, ``checkListItem``,
``quote``, ``codeBlock``, ``table``, ``image`` and ``divider``, and from directives
``toggleListItem``, ``callout``, ``childPages`` and ``columnList`` with its ``column`` blocks.
Marks: ``bold``, ``italic``, ``strike``, ``code`` and ``link``.
"""

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock
from markdown_it.rules_inline import StateInline
from markdown_it.tree import SyntaxTreeNode

type Json = dict[str, Any]

# Where a link to another page points; the frontend routes it to the page.
PAGE_LINK_PREFIX = "/pages/"
# The blocks of an embedded whiteboard and database (``syna.pages.document``), written as
# a link line.
WHITEBOARD_BLOCK = "whiteboard"
DATABASE_VIEW_BLOCK = "databaseView"
_EMBEDS = {
    WHITEBOARD_BLOCK: ("whiteboardId", "Whiteboard", "/whiteboards/"),
    DATABASE_VIEW_BLOCK: ("databaseId", "Database", PAGE_LINK_PREFIX),
}
# A synced block (``syna.pages.document``) holds only its id: an export leaves it out.
SYNCED_BLOCK = "syncedBlock"
MAX_HEADING_LEVEL = 3
# The layout block of columns (``syna.pages.document``): its ``column`` elements hold blocks.
COLUMN_LIST = "columnList"
COLUMN = "column"
DATE_MENTION = "dateMention"
TOGGLE = "toggleListItem"
CALLOUT = "callout"
CHILD_PAGES = "childPages"
TABS = "tabs"
TAB = "tab"
BUTTON = "button"
# Blocks that hold nothing and are read from the page around them, by the name of their directive.
_EMPTY_DIRECTIVES = {
    "child-pages": CHILD_PAGES,
    "table-of-contents": "tableOfContents",
    "breadcrumb": "breadcrumb",
}
# The one filter of the databases in the page (``syna.pages.document``): its values are options.
DATABASE_FILTER = "databaseFilter"
_EMPTY_DIRECTIVES["database-filter"] = DATABASE_FILTER
_FILTER_DATES = re.compile(
    r"(?:this|last|next)_(?:week|month|year)|(?:past|next)_[1-9]\d{0,3}_days"
    r"|\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}"
)
_EMPTY_BLOCKS = {kind: name for name, kind in _EMPTY_DIRECTIVES.items()}
# Blocks that show an address of the web: played in the page, or as a card.
_WEB_BLOCKS = ("embed", "bookmark")
MATH = "math"
CALLOUT_TONES = ("note", "decision", "warning")
# An icon and a colour of its own: both empty (the default) follow the tone.
CALLOUT_ICONS = ("note", "flag", "alert", "idea", "info", "check", "star", "question")
CALLOUT_COLORS = ("gray", "green", "amber", "red", "blue", "orange")
# The callout options as page-writing guidance (MCP instructions and tools) names them.
CALLOUT_OPTIONS = (
    f"tone=decision|warning, icon={'|'.join(CALLOUT_ICONS)}, color={'|'.join(CALLOUT_COLORS)}"
)


def callout_attrs(raw: dict[str, object]) -> dict[str, str]:
    """The props of a callout kept from ``raw``: a known tone, and an icon and colour when set."""
    tone = raw.get("tone")
    attrs = {"tone": tone if tone in CALLOUT_TONES else "note"}
    for key, known in (("icon", CALLOUT_ICONS), ("color", CALLOUT_COLORS)):
        if raw.get(key) in known:
            attrs[key] = raw[key]  # type: ignore[assignment]
    return attrs


# How nested directives are written, as the tools that write pages say it.
NESTING_HELP = (
    "A block that holds others opens and closes with more colons than they do: a :::callout "
    "in a column goes in ::::column, inside :::::columns. What does not read as a block is "
    "saved as text, and the result lists it in warnings."
)
_BLOCK_ATTRIBUTES = {"backgroundColor": "default", "textColor": "default", "textAlignment": "left"}
_SAFE_SCHEMES = ("http:", "https:", "mailto:")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_DIRECTIVES = [
    "paragraph",
    "toggle",
    "callout",
    "columns",
    "column",
    "child-pages",
    "table-of-contents",
    "breadcrumb",
    "database-filter",
    "image",
    "file",
    "embed",
    "bookmark",
    "button",
    "tabs",
    "tab",
]
_DIRECTIVE_OPEN = re.compile(
    rf"^(:{{3,}})[ \t]*({'|'.join(sorted(_DIRECTIVES, key=len, reverse=True))})"
    # The braces and quotes of other dialects are read too; the writer never produces them.
    r"(?P<options>(?:[ \t]+[a-z]+(?:=(?:[\w.+-]+|\"[\w.+-]*\"|'[\w.+-]*'))?)*[ \t]*"
    r"|[ \t]*\{(?:[ \t]*[a-z]+(?:=(?:[\w.+-]+|\"[\w.+-]*\"|'[\w.+-]*'))?"
    r"(?:[ \t]+[a-z]+(?:=(?:[\w.+-]+|\"[\w.+-]*\"|'[\w.+-]*'))?)*)?[ \t]*\}[ \t]*)$"
)
_DIRECTIVE_CLOSE = re.compile(r"^(:{3,})[ \t]*$")
_TASK = re.compile(r"^\[([ xX])\](?:\s+|$)")
_INSERTED_ANSWER = "<!-- syna:has_inserted_answer -->"


def mark_inserted_answer(markdown: str) -> str:
    """Carry the publishing restriction when a page body travels as Markdown."""
    return f"{_INSERTED_ANSWER}\n\n{markdown}"


def take_inserted_answer(markdown: str) -> tuple[str, bool]:
    """Separate the leading marker from the body before parsing Markdown."""
    line, _, body = markdown.lstrip().partition("\n")
    if line.rstrip() == _INSERTED_ANSWER:
        return body.removeprefix("\r\n").removeprefix("\n"), True
    return markdown, False


@dataclass(frozen=True, slots=True)
class Image:
    url: str
    name: str = ""


# A link resolves to an href, a reference atom, or just its label (None).
LinkResolver = Callable[[str, bool], str | Json | None]
# ``image(target, wiki)`` returns the image to show, or None when it is not one; it also
# decides the targets of file blocks.
ImageResolver = Callable[[str, bool], Image | None]


def safe_link(target: str, wiki: bool = False) -> str | None:
    """The default link resolver: web, mail and relative links; wikilinks are dropped."""
    target = target.strip()
    if wiki or not target:
        return None
    if _SCHEME.match(target) and not target.lower().startswith(_SAFE_SCHEMES):
        return None
    return target


def safe_image(target: str, wiki: bool = False) -> Image | None:
    """The default image resolver: images on the web only."""
    target = target.strip()
    if wiki or not target.lower().startswith(("http:", "https:")):
        return None
    return Image(target)


# --- Parsing ----------------------------------------------------------------


def _wikilink_rule(state: StateInline, silent: bool) -> bool:
    """``[[target]]``, ``[[target|alias]]`` and ``![[embed]]`` as one ``wikilink`` token."""
    src, pos = state.src, state.pos
    embed = src.startswith("![[", pos)
    if not embed and not src.startswith("[[", pos):
        return False
    start = pos + (3 if embed else 2)
    end = src.find("]]", start)
    if end < 0 or "\n" in src[start:end] or not src[start:end].strip():
        return False
    if not silent:
        target, _, alias = src[start:end].partition("|")
        token = state.push("wikilink", "", 0)
        token.meta = {"target": target.strip(), "alias": alias.strip() or None, "embed": embed}
    state.pos = end + 2
    return True


def _directive_rule(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    """A directive (see the module docstring) as ``directive_open`` and ``directive_close``
    tokens around the blocks it holds; one without a closing line is not a directive."""
    if state.is_code_block(start):
        return False
    first = state.src[state.bMarks[start] + state.tShift[start] : state.eMarks[start]]
    opening = _DIRECTIVE_OPEN.match(first)
    if opening is None:
        return False
    if opening.group(2) in _EMPTY_DIRECTIVES:
        return _empty_rule(state, start, end, silent, opening)
    closing = None
    for line in range(start + 1, end):
        begin, stop = state.bMarks[line] + state.tShift[line], state.eMarks[line]
        if begin < stop and state.sCount[line] < state.blkIndent:
            break
        if state.is_code_block(line):
            continue
        match = _DIRECTIVE_CLOSE.match(state.src[begin:stop])
        if match and len(match.group(1)) >= len(opening.group(1)):
            closing = line
            break
    if closing is None:
        return False
    if silent:
        return True
    attributes = _options(opening)
    parent, last_line = state.parentType, state.lineMax
    state.parentType = "container"
    state.lineMax = closing
    token = state.push("directive_open", "div", 1)
    token.block = True
    token.map = [start, closing]
    token.meta = {"name": opening.group(2), "attributes": attributes}
    state.md.block.tokenize(state, start + 1, closing)
    state.push("directive_close", "div", -1).block = True
    state.parentType, state.lineMax = parent, last_line
    state.line = closing + 1
    return True


def _options(opening: re.Match[str]) -> dict[str, str]:
    """What the opening line of a directive says after its name."""
    attributes: dict[str, str] = {}
    for word in opening.group("options").strip(" \t{}").split():
        name, _, value = word.partition("=")
        attributes[name] = value.strip("\"'")
    return attributes


def filter_attrs(values: Mapping[str, Any]) -> dict[str, str]:
    """The dates and the person a ``databaseFilter`` block keeps, without what is neither."""
    dates, person = (str(values.get(key) or "") for key in ("dates", "person"))
    if person != "me":
        try:
            person = str(uuid.UUID(person))
        except ValueError:
            person = ""
    return {"dates": dates if _FILTER_DATES.fullmatch(dates) else "", "person": person}


def _empty_rule(
    state: StateBlock, start: int, end: int, silent: bool, opening: re.Match[str]
) -> bool:
    """``:::child-pages`` or another directive that holds nothing: alone on its line, or followed by
    a closing line of the same number of colons."""
    last = start
    if start + 1 < end:
        begin, stop = state.bMarks[start + 1] + state.tShift[start + 1], state.eMarks[start + 1]
        match = _DIRECTIVE_CLOSE.match(state.src[begin:stop])
        same = match is not None and len(match.group(1)) == len(opening.group(1))
        if same and state.sCount[start + 1] >= state.blkIndent:
            last = start + 1
    if silent:
        return True
    token = state.push("directive_open", "div", 1)
    token.block = True
    token.map = [start, last]
    token.meta = {"name": opening.group(2), "attributes": _options(opening)}
    state.push("directive_close", "div", -1).block = True
    state.line = last + 1
    return True


def _parser(wikilinks: bool) -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    md.block.ruler.before(
        "fence",
        "directive",
        _directive_rule,
        {"alt": ["paragraph", "reference", "blockquote", "list"]},
    )
    if wikilinks:
        md.inline.ruler.before("link", "wikilink", _wikilink_rule)
    return md


def _container(content: Json, children: list[Json] | None = None) -> Json:
    nodes = [content]
    if children:
        nodes.append({"type": "blockGroup", "content": children})
    return {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": nodes}


def _block(kind: str, inline: list[Json] | None = None, **attrs: Any) -> Json:
    node: Json = {"type": kind, "attrs": {**_BLOCK_ATTRIBUTES, **attrs}}
    if inline:
        node["content"] = inline
    return node


def _text(text: str, marks: list[Json]) -> Json:
    node: Json = {"type": "text", "text": text}
    if marks:
        node["marks"] = sorted(marks, key=lambda mark: mark["type"])
    return node


def _merge(nodes: list[Json]) -> list[Json]:
    """Join adjacent text nodes with the same marks and drop empty ones."""
    merged: list[Json] = []
    for node in nodes:
        if node["type"] == "text":
            if not node["text"]:
                continue
            last = merged[-1] if merged else None
            if last and last["type"] == "text" and last.get("marks") == node.get("marks"):
                last["text"] += node["text"]
                continue
        merged.append(dict(node))
    return merged


class _Converter:
    def __init__(self, link: LinkResolver, image: ImageResolver) -> None:
        self.resolve_link = link
        self.resolve_image = image
        self.in_column = False

    # Inline content: a list of text nodes and hard breaks, with images as
    # ``{"type": "image", ...}`` placeholders that a paragraph turns into blocks.

    def inline(self, node: SyntaxTreeNode, marks: list[Json] | None = None) -> list[Json]:
        marks = marks or []
        out: list[Json] = []
        for child in node.children:
            kind = child.type
            if kind == "text":
                out.append(_text(child.content, marks))
            elif kind in ("softbreak", "hardbreak"):
                # Notes are written line by line: a line break stays one.
                out.append({"type": "hardBreak"})
            elif kind == "code_inline":
                out.append(_text(child.content, [*marks, {"type": "code"}]))
            elif kind == "strong":
                out.extend(self.inline(child, _add(marks, {"type": "bold"})))
            elif kind == "em":
                out.extend(self.inline(child, _add(marks, {"type": "italic"})))
            elif kind == "s":
                out.extend(self.inline(child, _add(marks, {"type": "strike"})))
            elif kind == "link":
                out.extend(self._link(str(child.attrs.get("href", "")), False, child, marks))
            elif kind == "image":
                out.append(self._image(str(child.attrs.get("src", "")), _alt(child), False, marks))
            elif kind == "wikilink":
                out.append(self._wikilink(child.meta, marks))
            else:
                out.append(_text(child.content, marks))
        return out

    def _link(
        self, target: str, wiki: bool, label: SyntaxTreeNode | str, marks: list[Json]
    ) -> list[Json]:
        resolved = self.resolve_link(target, wiki)
        if isinstance(resolved, str) and resolved:
            marks = _add(marks, {"type": "link", "attrs": {"href": resolved}})
        runs = (
            self.inline(label, marks)
            if isinstance(label, SyntaxTreeNode)
            else [_text(label, marks)]
        )
        if isinstance(resolved, dict):
            # An atom takes the formatting of its first run, never the supplied title.
            first = next((run for run in runs if run.get("text")), None)
            styles = first.get("marks", []) if first else marks
            styles = [mark for mark in styles if mark["type"] != "link"]
            atom = {**resolved, "marks": styles} if styles else resolved
            out = [] if first else [atom]
            for run in runs:
                if run is first:
                    out.append(atom)
                elif run["type"] == "image":
                    out.append(run)
            return out
        return runs

    def _image(self, src: str, alt: str, wiki: bool, marks: list[Json]) -> Json:
        image = self.resolve_image(src, wiki)
        if image is not None:
            return {"type": "image", "url": image.url, "name": image.name or alt, "marks": marks}
        # Not an image we can show: a link to it, or its text.
        return self._link(src, wiki, alt or src, marks)[0]

    def _wikilink(self, meta: dict[str, Any], marks: list[Json]) -> Json:
        target, alias = meta["target"], meta["alias"]
        if meta["embed"]:
            return self._image(target, alias or "", True, marks)
        label = alias or target.split("#", 1)[0] or target
        return self._link(target, True, label, marks)[0]

    @staticmethod
    def _flatten(nodes: list[Json]) -> list[Json]:
        """Inline content where an image cannot be a block: its name as a link."""
        flat = []
        for node in nodes:
            if node["type"] == "image":
                link = {"type": "link", "attrs": {"href": node["url"]}}
                flat.append(_text(node["name"] or node["url"], _add(node["marks"], link)))
            else:
                flat.append(node)
        return _merge(flat)

    @staticmethod
    def _apart(nodes: list[Json]) -> tuple[list[Json], list[Json]]:
        """Inline content without its images, and those as blocks to go under or after it."""
        images = [node for node in nodes if node["type"] == "image"]
        if not images:
            return _merge(nodes), []
        inline = _strip_breaks(_merge([node for node in nodes if node["type"] != "image"]))
        if inline and inline[-1]["type"] == "text":
            # The space that parted the text from an image has nothing left to part.
            inline[-1] = {**inline[-1], "text": inline[-1]["text"].rstrip()}
            inline = inline if inline[-1]["text"] else inline[:-1]
        return inline, [_container(_image_block(node["url"], node["name"])) for node in images]

    # Blocks.

    def blocks(self, nodes: list[SyntaxTreeNode]) -> list[Json]:
        out: list[Json] = []
        for node in nodes:
            out.extend(self.block(node))
        return out

    def block(self, node: SyntaxTreeNode) -> list[Json]:
        kind = node.type
        if kind == "paragraph":
            return self._paragraph(node)
        if kind == "heading":
            level = min(int(node.tag[1]), MAX_HEADING_LEVEL)
            inline, images = self._apart(self.inline(node.children[0]))
            return [_container(_block("heading", inline, level=level)), *images]
        if kind in ("bullet_list", "ordered_list"):
            item_kind = "bulletListItem" if kind == "bullet_list" else "numberedListItem"
            return [self._list_item(item, item_kind) for item in node.children]
        if kind == "blockquote":
            inline, images = self._apart(self._quote(node))
            return [_container(_block("quote", inline)), *images]
        if kind in ("fence", "code_block"):
            language = (node.info or "").strip().split(" ")[0] if kind == "fence" else ""
            code = node.content.removesuffix("\n")
            if language == MATH:
                return [_container({"type": MATH, "attrs": {"expression": code.strip()}})]
            content = [{"type": "text", "text": code}] if code else None
            block: Json = {"type": "codeBlock", "attrs": {"language": language or "text"}}
            if content:
                block["content"] = content
            return [_container(block)]
        if kind == "table":
            return [_container(self._table(node))]
        if kind == "hr":
            return [_container({"type": "divider"})]
        if kind == "directive":
            return self._directive(node)
        # Anything else keeps its text.
        text = node.content.strip()
        return [_container(_block("paragraph", [_text(text, [])]))] if text else []

    def _directive(self, node: SyntaxTreeNode) -> list[Json]:
        name, attributes = node.meta["name"], node.meta["attributes"]
        children = list(node.children)
        if name in _EMPTY_DIRECTIVES:
            empty: Json = {"type": _EMPTY_DIRECTIVES[name]}
            if empty["type"] == DATABASE_FILTER:
                empty["attrs"] = filter_attrs(attributes)
            return [_container(empty)]
        if name == TABS and children and all(_is_directive(child, TAB) for child in children):
            return [_container({"type": TABS}, [self._tab(child) for child in children])]
        if name in (*_WEB_BLOCKS, BUTTON):
            web = self._web(name, children)
            return [_container(web)] if web is not None else self.blocks(children)
        if name in ("image", "file"):
            media = self._media(name, attributes, children)
            return [_container(media)] if media is not None else self.blocks(children)
        if name in ("paragraph", "toggle", "callout"):
            inline: list[Json] = []
            images: list[Json] = []
            if "empty" not in attributes and children and children[0].type == "paragraph":
                first = children.pop(0)
                if first.children:
                    inline, images = self._apart(self.inline(first.children[0]))
            if name != "callout":
                own = _block(TOGGLE if name == "toggle" else "paragraph", inline)
            else:
                own = {"type": CALLOUT, "attrs": callout_attrs(attributes)}
                if inline:
                    own["content"] = inline
            return [_container(own, [*images, *self.blocks(children)])]
        if (
            name == "columns"
            and not self.in_column
            and len(children) > 1
            and all(_is_directive(child, "column") for child in children)
        ):
            return [self._columns(children)]
        # A column outside columns, or columns that cannot be: their blocks stay.
        return self.blocks(children)

    def _tab(self, node: SyntaxTreeNode) -> Json:
        """A tab: its first paragraph is the title, as plain text."""
        children, title = list(node.children), ""
        if "empty" not in node.meta["attributes"] and children and children[0].type == "paragraph":
            first = children.pop(0)
            inline = self._flatten(self.inline(first.children[0])) if first.children else []
            title = "".join(part.get("text", " ") for part in inline).strip()
        blocks = self.blocks(children) or [_container(_block("paragraph"))]
        return _container({"type": TAB, "attrs": {"title": title}}, blocks)

    def _web(self, kind: str, children: list[SyntaxTreeNode]) -> Json | None:
        """The block of ``:::embed``, ``:::bookmark`` or ``:::button``: a link of the web alone
        in its first
        paragraph (a bookmark is titled after it) and, for a bookmark, a second one that
        describes the page."""
        if not 1 <= len(children) <= 2 or any(child.type != "paragraph" for child in children):
            return None
        first, *rest = (self.inline(c.children[0]) if c.children else [] for c in children)
        found = _strip_breaks(_merge(first))
        if len(found) != 1 or found[0]["type"] != "text":
            return None
        text = found[0]["text"].strip()
        links = [m for m in found[0].get("marks") or [] if m["type"] == "link"]
        url = links[0]["attrs"]["href"] if links else text
        if kind == BUTTON:
            # The link resolver decides what a button may open.
            return {"type": kind, "attrs": {"label": text, "url": url}} if links else None
        if not url.lower().startswith("https://"):
            return None
        if kind == "embed":
            return {"type": kind, "attrs": {"url": url}}
        about = "".join(node.get("text", " ") for node in (self._flatten(rest[0]) if rest else []))
        title = "" if text == url else text
        return {
            "type": kind,
            "attrs": {"url": url, "title": title, "description": about.strip(), "site": ""},
        }

    def _media(
        self, kind: str, attributes: dict[str, str], children: list[SyntaxTreeNode]
    ) -> Json | None:
        """The block of ``:::image`` or ``:::file``: its first paragraph is nothing but the image
        or the link to the file, and a second one, if any, is the caption."""
        if not 1 <= len(children) <= 2 or any(child.type != "paragraph" for child in children):
            return None
        first, *rest = (self.inline(c.children[0]) if c.children else [] for c in children)
        found = _strip_breaks(_merge(first))
        if len(found) != 1:
            return None
        caption = "".join(
            "\n" if node["type"] == "hardBreak" else node.get("text", "")
            for node in (self._flatten(rest[0]) if rest else [])
        )
        preview = attributes.get("preview") != "false"
        node = found[0]
        if kind == "image":
            if node["type"] != "image":
                return None
            block = _image_block(node["url"], node["name"])
            block["attrs"].update(caption=caption, showPreview=preview)
            width = _preview_width(attributes.get("width"))
            if width is not None:
                block["attrs"]["previewWidth"] = width
            return block
        marks = node.get("marks") or []
        if node["type"] != "text" or len(marks) != 1 or marks[0]["type"] != "link":
            return None
        href = marks[0]["attrs"]["href"]
        target = self.resolve_image(href, False)
        if target is None:
            return None
        attrs: Json = {
            "url": target.url,
            "name": "" if "unnamed" in attributes else node["text"],
            "caption": caption,
            "showPreview": False,
        }
        if not preview:
            attrs["showFilePreview"] = False
        return {"type": "file", "attrs": attrs}

    def _columns(self, columns: list[SyntaxTreeNode]) -> Json:
        self.in_column = True
        try:
            content = []
            for column in columns:
                blocks = self.blocks(list(column.children)) or [_container(_block("paragraph"))]
                width = _column_width(column.meta["attributes"].get("width"))
                content.append(
                    {
                        "type": COLUMN,
                        "attrs": {"id": str(uuid.uuid4()), "width": width},
                        "content": blocks,
                    }
                )
        finally:
            self.in_column = False
        return {"type": COLUMN_LIST, "attrs": {"id": str(uuid.uuid4())}, "content": content}

    def _paragraph(self, node: SyntaxTreeNode) -> list[Json]:
        """A paragraph, split around the images it holds: each image is a block."""
        out: list[Json] = []
        run: list[Json] = []

        def flush() -> None:
            inline = _strip_breaks(_merge(run))
            if inline:
                out.append(_container(_block("paragraph", inline)))
            run.clear()

        for item in self.inline(node.children[0]) if node.children else []:
            if item["type"] == "image":
                flush()
                out.append(_container(_image_block(item["url"], item["name"])))
            else:
                run.append(item)
        flush()
        return out

    def _list_item(self, item: SyntaxTreeNode, kind: str) -> Json:
        children = list(item.children)
        inline: list[Json] = []
        images: list[Json] = []
        if children and children[0].type == "paragraph":
            first = children.pop(0)
            if first.children:
                inline, images = self._apart(self.inline(first.children[0]))
        attrs: dict[str, Any] = {}
        if kind == "bulletListItem" and inline and inline[0]["type"] == "text":
            match = _TASK.match(inline[0]["text"])
            if match:
                kind = "checkListItem"
                attrs["checked"] = match.group(1) != " "
                inline[0] = {**inline[0], "text": inline[0]["text"][match.end() :]}
                inline = _merge(inline)
        return _container(_block(kind, inline, **attrs), [*images, *self.blocks(children)])

    def _quote(self, node: SyntaxTreeNode) -> list[Json]:
        lines: list[list[Json]] = []
        for child in node.walk(include_self=False):
            if child.type == "inline":
                lines.append(self.inline(child))
            elif child.type in ("fence", "code_block"):
                lines.append([_text(child.content.removesuffix("\n"), [{"type": "code"}])])
        inline: list[Json] = []
        for line in lines:
            if inline:
                inline.append({"type": "hardBreak"})
            inline.extend(line)
        return _merge(inline)

    def _table(self, node: SyntaxTreeNode) -> Json:
        rows = []
        for row in (r for section in node.children for r in section.children):
            cells = []
            for cell in row.children:
                inline = self._flatten(self.inline(cell.children[0])) if cell.children else []
                paragraph: Json = {"type": "tableParagraph"}
                if inline:
                    paragraph["content"] = inline
                cells.append(
                    {
                        "type": "tableCell",
                        "attrs": {"colspan": 1, "rowspan": 1},
                        "content": [paragraph],
                    }
                )
            rows.append({"type": "tableRow", "content": cells})
        return {"type": "table", "attrs": {"textColor": "default"}, "content": rows}


def _is_directive(node: SyntaxTreeNode, name: str) -> bool:
    return node.type == "directive" and node.meta["name"] == name


def _column_width(value: str | None) -> float:
    try:
        width = float(value) if value is not None else 1.0
    except ValueError:
        return 1.0
    return width if 0 < width < float("inf") else 1.0


def _preview_width(value: Any) -> int | float | None:
    """The width of an image preview, in pixels, or None when there is none to keep."""
    if isinstance(value, bool):
        return None
    try:
        width = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 < width < float("inf"):
        return None
    return int(width) if width.is_integer() else width


def _add(marks: list[Json], mark: Json) -> list[Json]:
    return [*(m for m in marks if m["type"] != mark["type"]), mark]


def _alt(node: SyntaxTreeNode) -> str:
    return "".join(child.content for child in node.walk(include_self=False) if child.type == "text")


def _strip_breaks(inline: list[Json]) -> list[Json]:
    while inline and inline[0]["type"] == "hardBreak":
        inline = inline[1:]
    while inline and inline[-1]["type"] == "hardBreak":
        inline = inline[:-1]
    return inline


def _image_block(url: str, name: str) -> Json:
    return {
        "type": "image",
        "attrs": {
            "backgroundColor": "default",
            "textAlignment": "left",
            "url": url,
            "name": name,
            "caption": "",
            "showPreview": True,
        },
    }


def table_block(rows: list[list[str]]) -> Json:
    """A table block from rows of plain text cells (the first row is the header)."""
    width = max((len(row) for row in rows), default=0)
    content = []
    for row in rows:
        cells = []
        for value in [*row, *[""] * (width - len(row))]:
            paragraph: Json = {"type": "tableParagraph"}
            if value:
                paragraph["content"] = [{"type": "text", "text": value}]
            cells.append(
                {"type": "tableCell", "attrs": {"colspan": 1, "rowspan": 1}, "content": [paragraph]}
            )
        content.append({"type": "tableRow", "content": cells})
    return _container({"type": "table", "attrs": {"textColor": "default"}, "content": content})


def paragraph_block(text: str) -> Json:
    """A paragraph block holding plain text."""
    return _container(_block("paragraph", [_text(text, [])] if text else None))


def page_content(blocks: list[Json]) -> Json:
    """A doc from blocks (``blockContainer`` nodes); an empty one gets an empty paragraph."""
    if not blocks:
        blocks = [_container(_block("paragraph"))]
    return {"type": "doc", "content": [{"type": "blockGroup", "content": blocks}]}


def markdown_blocks(
    text: str,
    *,
    link: LinkResolver = safe_link,
    image: ImageResolver = safe_image,
    wikilinks: bool = False,
) -> list[Json]:
    """The blocks of :func:`markdown_to_page_content`, to combine with others."""
    tokens = _parser(wikilinks).parse(text.replace("\x00", ""))
    return _Converter(link, image).blocks(SyntaxTreeNode(tokens).children)


# What the opening line of a directive may carry; the others take nothing.
_DIRECTIVE_OPTIONS: dict[str, dict[str, tuple[str, ...] | None]] = {
    "paragraph": {"empty": None},
    "toggle": {"empty": None},
    "callout": {
        "empty": None,
        "tone": CALLOUT_TONES,
        "icon": CALLOUT_ICONS,
        "color": CALLOUT_COLORS,
    },
    "column": {"width": None},
    "tab": {"empty": None},
    "image": {"width": None, "preview": None, "unnamed": None},
    "file": {"width": None, "preview": None, "unnamed": None},
}
_MAX_PROBLEMS = 10


def directive_problems(text: str) -> list[str]:
    """What an author meant as a directive and the page shows as something else, one plain
    sentence each with its line: a line of colons that stayed text, an option that was left
    out, a block that does not hold what it needs. Nothing for text that reads as written."""
    root = SyntaxTreeNode(_parser(False).parse(text.replace("\x00", "")))
    found: list[tuple[int, str]] = []
    for node in root.walk():
        line = node.map[0] + 1 if node.type != "root" and node.map else 0
        if node.type == "inline":
            for offset, written in enumerate(node.content.split("\n")):
                if written.lstrip().startswith(":::"):
                    found.append((line + offset, _unread_directive(written.strip())))
        elif node.type == "directive":
            found += [(line, problem) for problem in _directive_faults(node)]
    problems = [f"line {line}: {problem}" for line, problem in sorted(found)]
    if len(problems) > _MAX_PROBLEMS:
        more = len(problems) - _MAX_PROBLEMS
        problems = [*problems[:_MAX_PROBLEMS], f"and {more} more like these"]
    return problems


def _unread_directive(written: str) -> str:
    """Why a line that opens or closes a directive stayed text."""
    shown = written if len(written) <= 80 else f"{written[:80]}…"
    if _DIRECTIVE_CLOSE.match(written):
        return f"{shown!r} closes no block and stays as text"
    if _DIRECTIVE_OPEN.match(written):
        return (
            f"{shown!r} stays as text: its block is never closed. Close it with a line of at "
            "least as many colons, alone on the line. A block that holds others opens and "
            "closes with more colons than they do"
        )
    name = re.match(r":{3,}[ \t]*([\w-]*)", written)
    word = name.group(1) if name else ""
    if word in _DIRECTIVES:
        known = ", ".join(_DIRECTIVE_OPTIONS.get(word, {})) or "none"
        return (
            f"{shown!r} stays as text: options are written name=value, without "
            f"spaces in them, and the text goes on the next line. Options of {word}: {known}"
        )
    return f"{shown!r} stays as text: there is no such block. Blocks: {', '.join(_DIRECTIVES)}"


def _directive_faults(node: SyntaxTreeNode) -> list[str]:
    name, attributes = node.meta["name"], node.meta["attributes"]
    options = _DIRECTIVE_OPTIONS.get(name, {})
    faults = []
    for key, value in attributes.items():
        if key not in options:
            known = ", ".join(options) or "none"
            faults.append(f":::{name} has no option {key}, left out. Its options: {known}")
        elif (allowed := options[key]) is not None and value not in allowed:
            faults.append(
                f":::{name} {key}={value} is not known, left out. {key} is one of: "
                f"{', '.join(allowed)}"
            )
    held = node.children
    if name == "columns" and (
        len(held) < 2 or not all(_is_directive(child, "column") for child in held)
    ):
        faults.append(
            "::::columns needs two or more :::column blocks and nothing else: its blocks were "
            "written one after the other"
        )
    if name == TABS and not (held and all(_is_directive(child, TAB) for child in held)):
        faults.append(
            "::::tabs holds only :::tab blocks: its blocks were written one after the other"
        )
    return faults


def markdown_to_page_content(
    text: str,
    *,
    link: LinkResolver = safe_link,
    image: ImageResolver = safe_image,
    wikilinks: bool = False,
) -> Json:
    """The ProseMirror JSON of a doc page holding the Markdown ``text``.

    ``link`` and ``image`` decide what links and images point to (see
    :func:`safe_link` and :func:`safe_image`); ``wikilinks`` parses the Obsidian
    syntax and hands the targets to the resolvers with ``wiki=True``.
    """
    return page_content(markdown_blocks(text, link=link, image=image, wikilinks=wikilinks))


# --- Back to Markdown -------------------------------------------------------

_MARK_ORDER = ("bold", "italic", "strike", "link")
_MARK_DELIMITERS = {"bold": ("**", "**"), "italic": ("*", "*"), "strike": ("~~", "~~")}
_ESCAPE = re.compile(r"([\\`*_\[\]<>~|])")
_ENTITY = re.compile(r"&(?=#?[a-zA-Z0-9]+;)")
_LINE_START = re.compile(r"^([^\S\n]*)([#>+=-]|:(?=::)|\d+(?=[.)]))", re.MULTILINE)


def _escape(text: str) -> str:
    return _ENTITY.sub(r"\\&", _ESCAPE.sub(r"\\\1", text))


def _code_span(text: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    if (
        text.startswith("`")
        or text.endswith("`")
        or (text[:1] == text[-1:] == " " and text.strip())
    ):
        text = f" {text} "
    return f"{fence}{text}{fence}"


def _opener(mark: Json) -> str:
    return "[" if mark["type"] == "link" else _MARK_DELIMITERS[mark["type"]][0]


def _destination(href: Any) -> str:
    href = str(href or "")
    if re.search(r"[\s()<>]", href):
        href = "<" + href.replace("<", "%3C").replace(">", "%3E") + ">"
    return href


def _closer(mark: Json) -> str:
    if mark["type"] == "link":
        return f"]({_destination((mark.get('attrs') or {}).get('href'))})"
    return _MARK_DELIMITERS[mark["type"]][1]


def _inline_markdown(nodes: list[Json], *, in_table: bool = False) -> str:
    out = ""
    stack: list[Json] = []

    def close_to(depth: int) -> None:
        nonlocal out
        if len(stack) <= depth:
            return
        trailing = out[len(out.rstrip(" ")) :]
        out = out.rstrip(" ")
        while len(stack) > depth:
            out += _closer(stack.pop())
        out += trailing

    for index, node in enumerate(nodes):
        if node.get("type") == "hardBreak":
            close_to(0)
            out += "\\\n"
            continue
        if node.get("type") != "text":
            out += _escape(_plain(node))
            continue
        text = node.get("text", "")
        marks = {mark["type"]: mark for mark in node.get("marks", [])}
        code = "code" in marks
        if not text.strip() and not code:
            out += text
            continue
        wanted = [marks[name] for name in _MARK_ORDER if name in marks]
        if "link" in marks and len(wanted) > 1:
            # Brackets and parentheses are punctuation. Against a word an emphasis
            # delimiter outside the link cannot open or close respectively.
            before = nodes[index - 1].get("text", "")[-1:] if index else ""
            following = nodes[index + 1] if index + 1 < len(nodes) else {}
            after = following.get("text", "")[:1]
            touches_next = bool(after) and not after.isspace()
            if (before and not before.isspace()) or touches_next:
                # Already-open marks can span the link if they can continue or close after it.
                outer = []
                for mark in stack:
                    if mark not in wanted[:-1] or (
                        touches_next and mark not in following.get("marks", [])
                    ):
                        break
                    outer.append(mark)
                inner = [mark for mark in wanted[:-1] if mark not in outer]
                wanted = [*outer, marks["link"], *inner]
        keep = 0
        while keep < min(len(stack), len(wanted)) and stack[keep] == wanted[keep]:
            keep += 1
        close_to(keep)
        leading = text[: len(text) - len(text.lstrip(" "))] if not code else ""
        out += leading
        for mark in wanted[keep:]:
            if mark["type"] == "link" and out.endswith("!"):
                # A literal exclamation mark next to the label would open an image.
                out = out[:-1] + r"\!"
            out += _opener(mark)
            stack.append(mark)
        if code:
            out += _code_span(text.replace("|", r"\|") if in_table else text)
        else:
            out += _escape(text[len(leading) :])
        if node.get("atom") and "link" in marks:
            # End only the link, so outer marks continue into the following text.
            close_to(stack.index(marks["link"]))
    close_to(0)
    return out


def _plain(node: Json) -> str:
    if node.get("type") == "text":
        return node.get("text", "")
    if node.get("type") == "hardBreak":
        return "\n"
    if node.get("type") == DATE_MENTION:
        value = (node.get("attrs") or {}).get("date")
        return value[:16].replace("T", " ") if isinstance(value, str) else ""
    return "".join(_plain(child) for child in node.get("content", []))


def _escape_line_starts(text: str) -> str:
    def escape(match: re.Match[str]) -> str:
        space, marker = match.groups()
        # A digit is not a character Markdown escapes: the dot or parenthesis after it is.
        return space + (marker + "\\" if marker[0].isdigit() else "\\" + marker)

    return _LINE_START.sub(escape, text)


def _indent(text: str, width: int) -> str:
    pad = " " * width
    return "\n".join(pad + line if line else line for line in text.split("\n"))


def _table_markdown(table: Json) -> str:
    rows = [
        [
            _inline_markdown(
                [n for paragraph in cell.get("content", []) for n in paragraph.get("content", [])],
                in_table=True,
            ).replace("\n", " ")
            or " "
            for cell in row.get("content", [])
        ]
        for row in table.get("content", [])
    ]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [" "] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "|".join(["---"] * width) + "|"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows[1:])
    return "\n".join(lines)


def _block_markdown(block: Json, number: int, directives: bool = False) -> tuple[str, int]:
    """One block without its children; returns the text and the indent of its children."""
    kind = block.get("type")
    attrs = block.get("attrs") or {}
    inline = block.get("content", [])
    if directives and kind in ("image", "file"):
        return _media_markdown(block), 0
    if kind == "paragraph":
        return _escape_line_starts(_inline_markdown(inline)), 0
    if kind == "heading":
        level = int(attrs.get("level") or 1)
        text = _inline_markdown(inline).replace("\\\n", " ")
        return "#" * max(1, min(level, 6)) + " " + text, 0
    if kind == "bulletListItem":
        return "- " + _escape_line_starts(_inline_markdown(inline)), 2
    if kind == "checkListItem":
        box = "[x]" if attrs.get("checked") else "[ ]"
        return f"- {box} " + _escape_line_starts(_inline_markdown(inline)), 2
    if kind == "numberedListItem":
        marker = f"{number}. "
        return marker + _escape_line_starts(_inline_markdown(inline)), len(marker)
    if kind == "quote":
        text = _escape_line_starts(_inline_markdown(inline))
        return "\n".join("> " + line if line else ">" for line in text.split("\n")), 0
    if kind == "codeBlock":
        code = _plain(block)
        fence = "`" * max(3, max((len(r) for r in re.findall(r"`+", code)), default=0) + 1)
        language = attrs.get("language") or ""
        language = "" if language == "text" else language
        return f"{fence}{language}\n{code}\n{fence}", 0
    if kind == "table":
        return _table_markdown(block), 0
    if kind == "image":
        name = attrs.get("caption") or attrs.get("name") or ""
        return f"![{_escape(name)}]({_destination(attrs.get('url'))})", 0
    if kind in ("file", "video", "audio"):
        name = attrs.get("name") or attrs.get("url") or ""
        return f"[{_escape(name)}]({_destination(attrs.get('url'))})", 0
    if kind == "divider":
        return "---", 0
    if kind == MATH:
        expression = str(attrs.get("expression") or "").strip()
        fence = "`" * max(3, max((len(r) for r in re.findall(r"`+", expression)), default=0) + 1)
        return (f"{fence}{MATH}\n{expression}\n{fence}" if expression else ""), 0
    if kind == BUTTON:
        url, text = str(attrs.get("url") or ""), " ".join(str(attrs.get("label") or "").split())
        if not url:
            return "", 0
        line = f"[{_escape(text or url)}]({_destination(url)})"
        if directives:
            return _directive_markdown(kind, line), 0
        # What it does in the app means nothing elsewhere: its words stay.
        return (line if safe_link(url) else _escape(text)), 0
    if kind in _WEB_BLOCKS:
        url = str(attrs.get("url") or "")
        if not url:
            return "", 0
        title = " ".join(str(attrs.get("title") or "").split())
        about = " ".join(str(attrs.get("description") or "").split())
        line = f"[{_escape(title or url)}]({_destination(url)})"
        if not directives:
            return line, 0
        body = f"{line}\n\n{_escape_line_starts(_escape(about))}" if about else line
        return _directive_markdown(kind, body), 0
    if kind in _EMBEDS:
        # Only the address: whether the reader may see the title is not known here.
        attribute, label, prefix = _EMBEDS[kind]
        try:
            target = uuid.UUID(str(attrs.get(attribute)))
        except ValueError:
            return "", 0
        return f"[{label}]({prefix}{target})", 0
    return _escape_line_starts(_escape(_plain(block))), 0


def _media_markdown(block: Json) -> str:
    """An image or a file block that reads back as it is (see the module docstring)."""
    kind = block["type"]
    attrs = block.get("attrs") or {}
    url = str(attrs.get("url") or "")
    name = str(attrs.get("name") or "")
    header = [kind]
    if kind == "image":
        line = f"![{_escape(name)}]({_destination(url)})"
        width = _preview_width(attrs.get("previewWidth"))
        if width is not None:
            header.append(f"width={width}")
        preview = attrs.get("showPreview")
    else:
        line = f"[{_escape(name or url)}]({_destination(url)})"
        if not name:
            header.append("unnamed")
        preview = attrs.get("showFilePreview")
    if preview is False:
        header.append("preview=false")
    caption = attrs.get("caption")
    caption_markdown = _literal(caption) if isinstance(caption, str) else ""
    if kind == "image" and len(header) == 1 and not caption_markdown:
        return line
    body = "\n\n".join(part for part in (line, caption_markdown) if part)
    return _directive_markdown(" ".join(header), body)


def _literal(text: str) -> str:
    """Plain text that reads back as it is: its lines are joined by hard breaks, and the spaces
    at either end of a line or of the text, which Markdown drops or reads as code, are written
    as character references."""

    def ends(value: str) -> tuple[str, str, str]:
        inner = value.strip()
        start = value[: len(value) - len(value.lstrip())]
        return start, inner, value[len(start) + len(inner) :]

    def references(value: str) -> str:
        return "".join(f"&#{ord(char)};" for char in value)

    start, inner, end = ends(text)
    lines = []
    for line in inner.split("\n"):
        before, words, after = ends(line)
        lines.append(_escape_line_starts(references(before) + _escape(words) + references(after)))
    return references(start) + "\\\n".join(lines) + references(end)


_LIST_ITEMS = ("bulletListItem", "numberedListItem", "checkListItem")
_DIRECTIVE_COLONS = re.compile(r"^[ \t]*(:{3,})", re.MULTILINE)


def _directive_markdown(header: str, body: str) -> str:
    """A directive: opened with more colons than any directive or line of colons it holds."""
    longest = max((len(run) for run in _DIRECTIVE_COLONS.findall(body)), default=2)
    fence = ":" * (longest + 1)
    return f"{fence}{header}\n{body}\n{fence}" if body else f"{fence}{header}\n{fence}"


def _text_directive(block: Json, nested: Json | None) -> str:
    """An inline body and its child group, kept together across a Markdown round trip."""
    inline = _escape_line_starts(_inline_markdown(block.get("content", [])))
    children = _group_markdown(nested, True) if nested is not None else ""
    name = {TOGGLE: "toggle", CALLOUT: "callout", "paragraph": "paragraph"}[block["type"]]
    header = [name]
    if name == "callout":
        attrs = callout_attrs(block.get("attrs") or {})
        if attrs["tone"] != "note":
            header.append(f"tone={attrs['tone']}")
        header.extend(f"{key}={attrs[key]}" for key in ("icon", "color") if key in attrs)
    if not inline:
        header.append("empty")
    body = "\n\n".join(part for part in (inline, children) if part)
    return _directive_markdown(" ".join(header), body)


def _empty_markdown(block: Json, nested: Json | None, directives: bool) -> str:
    """A block that holds nothing, such as the list of sub-pages: a directive of its
    own, or nothing when directives are not written. Blocks nested under it come after it,
    at the same level."""
    inner = _group_markdown(nested, directives) if nested is not None else ""
    header = [_EMPTY_BLOCKS[block["type"]]]
    if block["type"] == DATABASE_FILTER:
        kept = filter_attrs(block.get("attrs") or {})
        header.extend(f"{key}={value}" for key, value in kept.items() if value)
    text = _directive_markdown(" ".join(header), "") if directives else ""
    return "\n\n".join(part for part in (text, inner) if part)


def _tabs_markdown(block: Json, nested: Json | None, directives: bool) -> str:
    """Tabs, or one of them: its title, then its blocks. Without directives the title of
    each is in bold and its blocks follow, in reading order."""
    inner = _group_markdown(nested, directives) if nested is not None else ""
    if block["type"] == TABS:
        return _directive_markdown(TABS, inner) if directives else inner
    title = _escape(" ".join(str((block.get("attrs") or {}).get("title") or "").split()))
    if not directives:
        return "\n\n".join(part for part in (f"**{title}**" if title else "", inner) if part)
    body = "\n\n".join(part for part in (_escape_line_starts(title), inner) if part)
    return _directive_markdown(TAB if title else f"{TAB} empty", body)


def _columns_markdown(columns: Json) -> str:
    parts = []
    for column in columns.get("content", []):
        width = (column.get("attrs") or {}).get("width")
        header = "column"
        if isinstance(width, int | float) and not isinstance(width, bool) and width != 1:
            header += f" width={str(width).removesuffix('.0')}"
        parts.append(_directive_markdown(header, _group_markdown(column, True)))
    return _directive_markdown("columns", "\n".join(parts))


def _group_markdown(
    group: Json, directives: bool = False, label: Callable[[Json], str | None] | None = None
) -> str:
    """The blocks of a group; ``label`` gives a line written before a block of the group,
    shown even for an empty paragraph."""
    parts: list[str] = []
    previous: str | None = None
    number = 0
    for container in group.get("content", []):
        line = label(container) if label is not None else None
        if container.get("type") == COLUMN_LIST:
            if directives:
                if parts:
                    parts.append("\n\n")
                parts.append(_labelled(line, _columns_markdown(container)))
                previous = None
                continue
            # Layout only: each column is written as blocks of its own, one after the other.
            for column in container.get("content", []):
                inner = _group_markdown(column)
                if inner:
                    parts.append(("\n\n" if parts else "") + inner)
            previous = None
            continue
        children = container.get("content", [])
        block = next((c for c in children if c.get("type") != "blockGroup"), None)
        nested = next((c for c in children if c.get("type") == "blockGroup"), None)
        if block is None:
            continue
        kind = block.get("type")
        number = number + 1 if kind == "numberedListItem" and previous == kind else 1
        if kind in _EMPTY_BLOCKS:
            text = _empty_markdown(block, nested, directives)
        elif kind in (TABS, TAB):
            text = _tabs_markdown(block, nested, directives)
        elif directives and (kind in (TOGGLE, CALLOUT) or (kind == "paragraph" and nested)):
            text = _text_directive(block, nested)
        else:
            text, indent = _block_markdown(block, number, directives)
            if nested is not None:
                inner = _group_markdown(nested, directives)
                if inner:
                    all_items = all(
                        any(c.get("type") in _LIST_ITEMS for c in child.get("content", []))
                        for child in nested.get("content", [])
                    )
                    separator = "\n" if all_items else "\n\n"
                    if kind in _LIST_ITEMS and not block.get("content") and inner.startswith("!["):
                        # What follows a blank line under an item without text is not in it.
                        text = text.rstrip() + " " + _indent(inner, indent or 4).lstrip()
                    else:
                        text = text + separator + _indent(inner, indent or 4)
        if not text.strip() and kind in (
            "paragraph",
            SYNCED_BLOCK,
            MATH,
            *_EMPTY_BLOCKS,
            BUTTON,
            *_WEB_BLOCKS,
            *_EMBEDS,
        ):
            previous = kind
            if line is None:
                continue
            text = ""
        # Items of one list stay together; a list of another kind starts after a blank line.
        tight = (
            previous in _LIST_ITEMS
            and kind in _LIST_ITEMS
            and (previous == "numberedListItem") == (kind == "numberedListItem")
        )
        if parts:
            parts.append("\n" if tight else "\n\n")
        parts.append(_labelled(line, text))
        previous = kind
    return "".join(parts)


def _labelled(line: str | None, text: str) -> str:
    if line is None:
        return text
    return f"{line}\n{text}" if text else line


def page_content_to_markdown(
    content: Json | None,
    *,
    directives: bool = False,
    label: Callable[[Json], str | None] | None = None,
) -> str:
    """Markdown of the ProseMirror JSON of a doc page (``Page.content_json``).

    With ``directives``, toggle lists, callouts and columns are written as directives that
    :func:`markdown_to_page_content` reads back (see the module docstring). ``label`` gives
    a line written before a top-level block (or None for no line).
    """
    if not content:
        return ""
    groups = [node for node in content.get("content", []) if node.get("type") == "blockGroup"]
    text = "\n\n".join(_group_markdown(group, directives, label) for group in groups)
    return text + "\n" if text else ""


def without_lines(text: str, line: re.Pattern[str]) -> str:
    """``text`` without the lines ``line`` matches in full, but for the lines of code blocks."""
    text = re.sub(r"\r\n?", "\n", text)
    code: set[int] = set()
    for token in _parser(False).parse(text):
        if token.type in ("fence", "code_block") and token.map:
            code.update(range(*token.map))
    lines = text.split("\n")
    return "\n".join(
        each for number, each in enumerate(lines) if number in code or not line.fullmatch(each)
    )
