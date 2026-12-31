"""What each macro becomes. ``macros`` says which function carries which macro.

A handler writes into the flow and says how it went: a macro whose page or file is not there
ends lower than the table foresaw. The converter keeps the count, so no handler has to.
"""

import csv
import io
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, unquote, urlsplit

from syna.atlassian_import.model import Text
from syna.atlassian_import.text import Json, Outgoing, Unsaid
from syna.atlassian_import.text import blocks as b
from syna.atlassian_import.text.blocks import PLAIN, Marks, with_mark
from syna.atlassian_import.text.macros import MACROS, Macro, Outcome, guards, hides, known
from syna.atlassian_import.text.markup import Node, clean, unescape
from syna.atlassian_import.text.tables import Cell

if TYPE_CHECKING:
    from syna.atlassian_import.text.storage import Converter, Flow

_ISSUE_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]*-\d+")
# Parameters that name what a macro shows, for the note that stands for it.
_NAMES = ("title", "name", "diagramname", "label", "text", "filename", "file", "url", "page", "")
# Those that name a page.
_PAGES = ("page", "pagetitle", "pagewithexcerpt", "root", "rootpage", "startpage", "parent")


@dataclass(slots=True)
class Call:
    """A macro as the page calls it."""

    name: str
    spec: Macro | None
    params: dict[str, str] = field(default_factory=dict)
    # The same, for those that hold a pointer (``ri:page``, ``ri:attachment``) or a link.
    nodes: dict[str, Node] = field(default_factory=dict)
    _rich: Node | None = None
    _plain: str | None = None
    # Whether somebody asked for the body: one nobody looked at still has its words to give.
    looked: bool = False

    @property
    def rich(self) -> Node | None:
        self.looked |= self._rich is not None
        return self._rich

    @property
    def plain(self) -> str | None:
        self.looked |= bool(self._plain)
        return self._plain

    @property
    def body(self) -> bool:
        """Whether it holds words or anything else to show."""
        if self._plain and self._plain.strip():
            return True
        parts = self._rich.children if self._rich else ()
        return any(isinstance(part, Node) or part.strip() for part in parts)

    def param(self, *names: str) -> str:
        """The first of these parameters that says something."""
        return next((found for name in names if (found := self.params.get(name))), "")

    def option(self, name: str) -> str:
        return self.spec.options.get(name, "") if self.spec else ""

    def target(self, *names: str) -> Node | None:
        """The pointer inside one of these parameters, or inside any when none is named."""
        for name in names or tuple(self.nodes):
            node = self.nodes.get(name)
            if node is None:
                continue
            for inside in node.walk():
                if inside.tag.startswith("ri:"):
                    return inside
        return None

    def elsewhere(self, *names: str) -> Node | None:
        """The pointer inside one of these parameters, or inside any, that is to another page or
        to a file of one."""
        targets = (self.target(name) for name in names or tuple(self.nodes))
        return next((one for one in targets if one is not None and _is_elsewhere(one)), None)


def _is_elsewhere(pointer: Node) -> bool:
    if pointer.tag == "ri:attachment":
        return next(pointer.nodes(), None) is not None
    return pointer.tag in ("ri:page", "ri:blog-post") and bool(pointer.get("ri:content-title"))


def read_call(node: Node) -> Call:
    name = node.get("ac:name").strip().lower()
    call = Call(name, known(name))
    for child in node.nodes():
        if child.tag in ("ac:parameter", "ac:default-parameter"):
            key = child.get("ac:name").strip().lower()
            words = " ".join(child.text().split())
            pointer = next((part for part in child.walk() if part.tag.startswith("ri:")), None)
            if pointer is not None:
                call.nodes.setdefault(key, child)
                # How another page is called, or a file of it, is not for everybody who reads
                # this one: who needs it asks for the pointer.
                words = "" if _is_elsewhere(pointer) else words or _pointed(pointer)
            call.params.setdefault(key, words)
        elif child.tag == "ac:rich-text-body":
            call._rich = child
        elif child.tag == "ac:plain-text-body":
            call._plain = (call._plain or "") + child.text()
    return call


def _pointed(node: Node) -> str:
    for name in ("content-title", "filename", "value", "username", "userkey", "space-key"):
        if value := node.get(f"ri:{name}"):
            return value
    return ""


def excerpt_in(tree: Node, name: str) -> list[Node | str] | None:
    """What an excerpt of a page holds: the first for "", and for a name no excerpt has, the
    first that says no name."""
    first: Node | None = None
    for node in tree.walk():
        if not _is_macro(node, "excerpt") or node.get("ac:name").strip().lower() == "details":
            continue
        call = read_call(node)
        if call.rich is None:
            continue
        said = call.param("multiexcerptname", "name", "atlassian-macro-excerpt-name", "")
        if not name or said.casefold() == name.casefold():
            return call.rich.children
        first = first or (call.rich if not said else None)
    return first.children if first is not None else None


def macro(c: "Converter", node: Node, marks: Marks, flow: "Flow") -> None:
    call = read_call(node)
    _point_at_pages(c, call)
    how = call.spec.how if call.spec else "condition" if guards(call.name) else "unknown"
    outcome = _HANDLERS[how](c, call, marks, flow)
    if call.body and not call.looked and how not in ("hidden", "quiet"):
        # It has none in Confluence: here it is what somebody wrote in the wrong place.
        _pour(c, call, marks, flow)
    if how == "condition":
        # Counted when the text was read.
        return
    c.met.append((call.name, outcome))
    if outcome != "same":
        code = f"macro.{'unknown' if call.spec is None else outcome}"
        c.lose(code, outcome, macro=call.name[:80])


def count_hidden(c: "Converter", children: list[Node | str]) -> None:
    """Every macro of a text that lost its body because only some could read it: here, and not
    where it is shown, since one inside a title or a piece of code is shown nowhere."""
    for child in children:
        for node in child.walk() if isinstance(child, Node) else ():
            if node.tag in ("ac:structured-macro", "ac:macro") and hides(node.get("ac:name")):
                name = node.get("ac:name").strip().lower()
                code = "macro.missing" if known(name) else "macro.unknown"
                c.met.append((name, "missing"))
                c.lose(code, "missing", macro=name[:80])


# --- Text and boxes ---------------------------------------------------------


def _inside(c: "Converter", call: Call, marks: Marks = PLAIN) -> list[Json]:
    """The body of a macro as blocks."""
    if call.rich is not None:
        return c.blocks(call.rich.children, marks)
    if call.plain and call.plain.strip():
        return c.plain(call.plain)
    return []


def _title(c: "Converter", text: str) -> list[Json]:
    return [b.text_node(" ".join(text.split()), {"bold": {}})] if text.strip() else []


def _callout(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    tone, icon, color = call.option("tone"), call.option("icon"), call.option("color")
    if not icon:
        kind = call.param("type", "style").lower()
        tone, icon, color = _BOXES.get(kind, (tone, icon, color))
        for name in ("bgcolor", "titlebgcolor", "bordercolor", "color", "background"):
            if picked := b.color_name(call.param(name), background=True):
                color = b.CALLOUT_COLOR[picked]
                break
    c.boxed(
        flow,
        _inside(c, call, marks),
        _title(c, call.param("title", "heading")),
        tone or "note",
        icon,
        color,
    )
    return "same"


_BOXES = {
    "error": ("warning", "alert", "red"),
    "danger": ("warning", "alert", "red"),
    "failure": ("warning", "alert", "red"),
    "warning": ("warning", "alert", "amber"),
    "success": ("note", "check", "green"),
    "info": ("note", "info", "blue"),
    "generic": ("note", "info", "blue"),
    "hint": ("note", "idea", "blue"),
    "tip": ("note", "idea", "green"),
}


def _code(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    code = call.plain if call.plain is not None else call.rich.text() if call.rich else ""
    title = _title(c, call.param("title"))
    block = c.block(b.code_node(trim_code(code), language(call.param("language", "lang", ""))))
    if not b.own(block).get("content"):
        block = None
    if call.param("collapse").lower() == "true" and block is not None:
        c.toggle(flow, title or [b.text_node(c.phrase("source"), PLAIN)], [block])
        return "same"
    c.flush(flow)
    if title:
        flow.blocks.append(c.paragraph(title))
    if block is not None:
        flow.blocks.append(block)
    return "same"


def trim_code(code: str) -> str:
    """Without the empty lines around it; the first line keeps its spaces."""
    lines = code.rstrip().split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines)


_LANGUAGES = {
    "": "text",
    "none": "text",
    "plain": "text",
    "txt": "text",
    "actionscript3": "actionscript",
    "as3": "actionscript",
    "html/xml": "xml",
    "html and xml": "xml",
    "xhtml": "html",
    "js": "javascript",
    "ts": "typescript",
    "py": "python",
    "py3": "python",
    "rb": "ruby",
    "c#": "csharp",
    "c-sharp": "csharp",
    "c++": "cpp",
    "cf": "coldfusion",
    "cfm": "coldfusion",
    "pas": "delphi",
    "pascal": "delphi",
    "ps": "powershell",
    "ps1": "powershell",
    "sh": "bash",
    "shell": "bash",
    "vb.net": "vb",
    "vbnet": "vb",
    "yml": "yaml",
    "jfx": "javafx",
    "erl": "erlang",
    "patch": "diff",
    "obj-c": "objectivec",
    "objc": "objectivec",
    "golang": "go",
}


def language(name: str) -> str:
    name = name.strip().lower()
    name = _LANGUAGES.get(name, name)
    return name if re.fullmatch(r"[a-z0-9_#+-]{1,40}", name) else "text"


def _expand(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    title = call.param("title", "label", "") or c.phrase("expand")
    c.toggle(flow, [b.text_node(" ".join(title.split()), PLAIN)], _inside(c, call, marks))
    return "same"


def _quote(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    c.add(flow, *c.quoted(_inside(c, call, marks)))
    return "same"


_LOZENGE = {
    "grey": "gray",
    "gray": "gray",
    "neutral": "gray",
    "default": "gray",
    "red": "red",
    "removed": "red",
    "error": "red",
    "yellow": "yellow",
    "moved": "yellow",
    "current": "yellow",
    "orange": "orange",
    "green": "green",
    "success": "green",
    "blue": "blue",
    "complete": "blue",
    "inprogress": "blue",
    "purple": "purple",
    "new": "purple",
    "pink": "pink",
    "brown": "brown",
}


def lozenge(c: "Converter", title: str, color: str, marks: Marks, flow: "Flow") -> None:
    """A status: its words in bold on its colour."""
    color = color.strip().lower()
    name = _LOZENGE.get(color) or b.color_name(color, background=True) or "gray"
    # With no words Confluence shows the name of the colour.
    title = " ".join(title.split()) or color.upper()
    if title:
        marks = with_mark(marks, "backgroundColor", {"stringValue": name})
        marks = {key: attrs for key, attrs in marks.items() if key != "textColor"}
        flow.text(title, with_mark(marks, "bold"))


def _status(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    title = call.param("title", "status", "text", "name", "value", "")
    lozenge(c, title, call.param("colour", "color", "type"), marks, flow)
    return call.spec.outcome if call.spec else "same"


def _section(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    before: list[Node | str] = []
    cells: list[tuple[list[Node | str], str]] = []
    for part in _unwrapped(call.rich.children if call.rich else [], "column"):
        if isinstance(part, Node) and _is_macro(part, "column"):
            column = read_call(part)
            c.met.append(("column", "same"))
            cells.append((list(column.rich.children) if column.rich else [], column.param("width")))
        elif cells:
            if isinstance(part, Node) or part.strip():
                cells[-1][0].append(part)
        else:
            before.append(part)
    c.add(flow, *c.blocks(before, marks))
    if cells:
        widths = _shares([width for _, width in cells])
        sized = [(children, width) for (children, _), width in zip(cells, widths, strict=True)]
        flow.blocks.extend(c.side_by_side(sized, marks))
    return "same"


def _is_macro(node: Node, how: str) -> bool:
    if node.tag not in ("ac:structured-macro", "ac:macro"):
        return False
    spec = MACROS.get(node.get("ac:name").strip().lower())
    return spec is not None and spec.how == how


def _unwrapped(children: list[Node | str], how: str) -> Iterator[Node | str]:
    """The children, with those macros of a kind that the old editor put in a paragraph."""
    for child in children:
        if (
            isinstance(child, Node)
            and child.tag in ("p", "div", "span")
            and any(_is_macro(part, how) for part in child.nodes())
        ):
            yield from child.children
        else:
            yield child


def _shares(widths: list[str]) -> list[float]:
    """Widths as people wrote them ("30%", "200px") as shares of a row, 1 each by default."""
    known_shares: list[float | None] = []
    for width in widths:
        match = re.match(r"\s*([\d.]+)\s*(%|px)?", width)
        try:
            size = float(match[1]) if match else 0.0
        except ValueError:
            size = 0.0
        known_shares.append((size if match and match[2] == "%" else size / 9.6) or None)
    said = sum(share for share in known_shares if share)
    left = sum(share is None for share in known_shares)
    rest = max((100 - said) / left, 10.0) if left else 0.0
    shares = [share or rest for share in known_shares]
    total = sum(shares)
    return [max(round(share * len(shares) / total, 2), 0.2) for share in shares]


def _column(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    c.add(flow, *_inside(c, call, marks))
    return "same"


def _toc(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    c.add(flow, c.block({"type": "tableOfContents"}))
    return "same"


def _toc_zone(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    place = call.param("location").lower()
    if place != "bottom":
        c.add(flow, c.block({"type": "tableOfContents"}))
    c.add(flow, *_inside(c, call, marks))
    if place == "bottom":
        c.add(flow, c.block({"type": "tableOfContents"}))
    return "changed"


def _anchor(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    # The editor has no place to link to inside a page: the text around it is all there was.
    return "changed"


def _excerpt(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    if call.param("hidden").lower() == "true":
        inside = _inside(c, call, marks)
        if inside:
            c.toggle(flow, [b.text_node(c.phrase("hidden"), {"italic": {}})], inside)
        return "changed"
    _pour(c, call, marks, flow)
    return "same"


def _pour(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> None:
    """The body where the macro was: inside its sentence, when it was in one."""
    if call.rich is None:
        if call.plain and call.plain.strip():
            _pour_plain(c, call.plain, marks, flow)
        return
    parts = [part for part in call.rich.children if isinstance(part, Node) or part.strip()]
    inline = call.param("atlassian-macro-output-type").upper() == "INLINE" or flow.run
    if inline and len(parts) == 1 and isinstance(parts[0], Node) and parts[0].tag == "p":
        c.visit_all(parts[0].children, marks, flow)
        return
    if not flow.in_paragraph:
        c.flush(flow)
    c.visit_all(call.rich.children, marks, flow)
    if not flow.in_paragraph:
        c.flush(flow)


def _pour_plain(c: "Converter", text: str, marks: Marks, flow: "Flow") -> None:
    text = text.strip("\n")
    if "\n" in text.strip():
        c.add(flow, c.block(b.code_node(trim_code(text))))
    else:
        flow.text(text.strip(), marks)


def _body(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    if call.name in ("div", "span", "indent", "pre"):
        marks = c._styled(b.style_of(call.param("style", "")), marks)
    elif title := _title(c, call.param("title", "label")):
        c.add(flow, c.paragraph(title))
    _pour(c, call, marks, flow)
    return call.spec.outcome if call.spec else "changed"


def _color(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    background = bool(call.option("background"))
    name = b.color_name(call.param("color", "colour", "bgcolor", ""), background=background)
    if name:
        kind = "backgroundColor" if background else "textColor"
        marks = with_mark(marks, kind, {"stringValue": name})
    _pour(c, call, marks, flow)
    return "same"


def _align(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    c.flush(flow)
    before = flow.align
    value = call.option("align") or call.param("align", "").lower()
    flow.align = value if value in ("center", "right", "justify") else "left"
    _pour(c, call, marks, flow)
    c.flush(flow)
    flow.align = before
    return "same"


def _strike(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    _pour(c, call, with_mark(marks, "strike"), flow)
    return "same"


def _aside(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    inside = _inside(c, call, marks)
    if inside:
        c.toggle(flow, [b.text_node(c.phrase("scroll_only"), {"italic": {}})], inside)
    return "changed"


def _footnote(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    """A note at the foot of the page, or over a word: in brackets where it is called."""
    lines = b.as_lines(_inside(c, call, marks))
    inline = lines.inline()
    aside = call.param("text", "tooltip", "footnote")
    if aside and inline and call.spec and call.spec.title == "Tooltip":
        # The body is what the reader points at.
        _pour(c, call, marks, flow)
        inline = []
    else:
        # What has no words goes after the sentence.
        flow.icons.extend(lines.media)
    if not inline and aside:
        inline = [b.text_node(" ".join(aside.split()), marks)]
    if inline:
        flow.text(" (", marks)
        _splice(flow, inline)
        flow.text(")", marks)
    return "changed"


def _splice(flow: "Flow", inline: list[Json]) -> None:
    """Nodes that are ready, in the open run."""
    for node in inline:
        if node["type"] == "text":
            flow.run.append(node)
            flow.tail = node["text"][-1]
        else:
            flow.atom(node)


def _divider(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    c.add(flow, c.block({"type": "divider"}))
    return "same"


def _step(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    title = _title(c, call.param("title", "label", "name"))
    c.add(flow, c.block(b.content_node("numberedListItem", title), _inside(c, call, marks)))
    return "changed"


def _tabs(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    tabs: list[Json] = []
    before: list[Node | str] = []
    for part in _unwrapped(call.rich.children if call.rich else [], "tab"):
        if isinstance(part, Node) and _is_macro(part, "tab"):
            tab = read_call(part)
            c.met.append((tab.name, "same"))
            inside = _inside(c, tab, marks) or [c.paragraph([])]
            title = tab.param("title", "label", "name", "")
            tabs.append(c.block({"type": "tab", "attrs": {"title": title[:200]}}, inside))
        elif not tabs:
            before.append(part)
        elif isinstance(part, Node) or part.strip():
            b.nest(tabs[-1], c.blocks([part], marks))
    c.add(flow, *c.blocks(before, marks))
    if tabs:
        flow.blocks.append(c.block({"type": "tabs"}, tabs))
    return "same"


def _tab(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    """A tab outside of its tabs opens and closes on its own."""
    title = call.param("title", "label", "name", "")
    if not title:
        return _body(c, call, marks, flow)
    c.toggle(flow, [b.text_node(title, PLAIN)], _inside(c, call, marks))
    return "changed"


# --- Other pages, people, files ---------------------------------------------


def _children(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    page = call.param("page", "root", "").lower()
    target = call.target("page", "root", "")
    if target is None and page and page not in ("@self", "@home", "@parent", "@none"):
        target = Node("ri:page", _named_page(call.param("page", "root", "")))
    if target is not None and target.get("ri:content-title"):
        # The list of another page: a link to it, where the list is.
        note(c, call, flow, name="")
        c.point(target, "", [], marks, flow)
        if not flow.in_paragraph:
            c.flush(flow)
        return "missing"
    c.add(flow, c.block({"type": "childPages"}))
    deep = call.param("all").lower() == "true" or call.param("depth") not in ("", "1")
    return "changed" if deep or not call.spec else call.spec.outcome


def _named_page(text: str) -> dict[str, str]:
    """``SPACE:Title`` or a title, as wiki markup and old macros name a page."""
    text = text.strip()
    space, colon, title = text.partition(":")
    if colon and title.strip() and re.fullmatch(r"~?[A-Za-z0-9._-]+", space):
        return {"ri:space-key": space, "ri:content-title": title.strip()}
    return {"ri:content-title": text}


def _page_of(call: Call) -> dict[str, str]:
    """The page a macro takes something from."""
    names = ("", "page", "pagetitle", "pagewithexcerpt", "default-parameter")
    target = call.target(*names)
    if target is not None and target.tag in ("ri:page", "ri:blog-post"):
        found = dict(target.attrs)
        if space := call.param("space", "spacekey"):
            found.setdefault("ri:space-key", space)
        return found
    text = call.param("page", "pagetitle", "pagewithexcerpt", "")
    found = _named_page(text) if text else {}
    if found and (space := call.param("space", "spacekey")):
        found.setdefault("ri:space-key", space)
    return found


def _not_included(
    c: "Converter", call: Call, page: dict[str, str], marks: Marks, flow: "Flow"
) -> Outcome:
    note(c, call, flow, name="")
    if page.get("ri:content-title"):
        c.point(Node("ri:page", page), "", [], marks, flow)
    if not flow.in_paragraph:
        c.flush(flow)
    return "missing"


def _include(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    page = _page_of(call)
    title = page.get("ri:content-title", "")
    found = c.included(page.get("ri:space-key") or None, title, None)
    if found is None:
        return _not_included(c, call, page, marks, flow)
    c.add(flow, *found)
    return "changed"


def _excerpt_include(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    page = _page_of(call)
    title = page.get("ri:content-title") or c.home.title or ""
    name = call.param("multiexcerptname", "multiexcerpt-name", "excerptname", "name")
    found = c.included(page.get("ri:space-key") or None, title, name)
    if found is None:
        return _not_included(c, call, page, marks, flow)
    boxed = call.name == "excerpt-include" and call.param("nopanel").lower() != "true"
    if len(found) == 1 and b.own(found[0])["type"] == "paragraph" and flow.in_paragraph:
        _splice(flow, b.own(found[0]).get("content") or [])
    elif boxed:
        c.boxed(flow, found, _title(c, title))
    else:
        c.add(flow, *found)
    return "changed"


def _report(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    found = c.links.database(call.option("kind"), call.params)
    if found is None:
        note(c, call, flow)
        return "missing"
    c.add(flow, database_view(c, found))
    return "changed"


def database_view(c: "Converter", found: str) -> Json:
    """``found``: as :meth:`Links.database` says it, "<database>" or "<database>/<view>"."""
    database_id, _, view_id = found.partition("/")
    return c.block(
        {"type": "databaseView", "attrs": {"databaseId": database_id, "viewId": view_id}}
    )


def _jira(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    if call.option("chart"):
        note(c, call, flow)
        return "missing"
    alone = call.param("")
    key = call.param("key", "issuekey") or (alone if _ISSUE_KEY.fullmatch(alone) else "")
    if key:
        found = c.links.issue(key)
        c.outgoing.append(Outgoing("issue", key, found))
        if found is None:
            c.lose("link.missing", "missing", to="issue")
        flow.text(key, with_mark(marks, "link", {"href": found}) if found else marks)
        return "changed" if found else "missing"
    params = dict(call.params)
    address = call.param("url") or (alone if "://" in alone else "")
    query = _address_query(address)
    said = call.param("jqlquery", "jql") or query.get("jqlquery") or query.get("jql") or ""
    if said := said or (alone if not address else ""):
        params["jqlquery"] = said
    if number := call.param("filterid") or query.get("filter") or query.get("requestid"):
        params["filterid"] = number
    # How many there are, in a sentence: a table of them is something else.
    counts = call.param("count").lower() == "true"
    found = None if counts else c.links.database("jira", params)
    if found is not None:
        c.add(flow, database_view(c, found))
        return "changed"
    note(c, call, flow, name=said or call.param("title") or address or None)
    return "missing"


def _address_query(address: str) -> dict[str, str]:
    try:
        query = parse_qs(urlsplit(unescape(address)).query)
    except ValueError:
        return {}
    return {name.lower(): values[-1] for name, values in query.items()}


def _user(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    target = call.target("user", "")
    name = call.param("user", "username", "")
    if target is not None:
        c.point(target, "", [], marks, flow)
    elif name:
        c.person("", name.removeprefix("~"), marks, flow)
    else:
        note(c, call, flow)
        return "missing"
    return "changed"


def _attachments(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    page = _page_param(call)
    files = c.links.files(
        space_key=page.get("ri:space-key") or c.home.space_key,
        page_title=page.get("ri:content-title") or c.home.title,
    )
    c.flush(flow)
    for file in files:
        flow.blocks.append(c.block(b.media_node("file", file.url, file.name)))
    return "changed"


def _gallery(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    files = c.links.files(space_key=c.home.space_key, page_title=c.home.title)
    only, without = (
        {name.strip().casefold() for name in call.param(key).split(",") if name.strip()}
        for key in ("include", "exclude")
    )
    if title := _title(c, call.param("title")):
        c.add(flow, c.paragraph(title))
    c.flush(flow)
    for file in files:
        name = file.name.casefold()
        picture = (file.media_type or "").startswith("image/") or re.search(
            r"\.(?:png|jpe?g|gif|svg|webp|bmp)$", name
        )
        if picture and name not in without and (not only or name in only):
            flow.blocks.append(c.block(b.image_node(file.url, file.name, width=300)))
    return "changed"


def _file(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    target = call.target("name", "file", "", "url", "attachment", "src") or call.target()
    name = call.param("name", "file", "attachment", "filename", "").removeprefix("^")
    caption = call.param("title", "caption")
    if target is not None and target.tag == "ri:attachment":
        if (page := _page_param(call)) and next(target.nodes(), None) is None:
            target.children.append(Node("ri:page", page))
        file, name = c.file(target), target.get("ri:filename")
    elif target is not None and target.tag == "ri:url":
        show_address(c, flow, target.get("ri:value"))
        return "changed"
    elif re.match(r"https?://", address := call.param("url", "src", "")):
        show_address(c, flow, address)
        return "changed"
    else:
        page = _page_param(call)
        file = c.attachment(
            name,
            page.get("ri:space-key") or c.home.space_key,
            page.get("ri:content-title") or c.home.title,
        )
    if file is None:
        words = c.phrase("file", name=name) if name else c.phrase("macro", title="View File")
        c._text(f" {words} ", with_mark(marks, "italic"), flow)
        return "missing"
    c.show_file(flow, file, caption)
    return call.spec.outcome if call.spec else "same"


def _page_param(call: Call) -> dict[str, str]:
    target = call.target("page", "pagetitle")
    if target is not None:
        return dict(target.attrs)
    page = _named_page(call.param("page")) if call.param("page") else {}
    if page and (space := call.param("space")):
        page.setdefault("ri:space-key", space)
    return page


def _picture(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    address = call.param("src", "url", "")
    if not address:
        return _body(c, call, marks, flow)
    url, name = c._image_address(address, call.param("alt"))
    c.picture(flow, marks, url, name, call.param("title"))
    return "same" if url else "missing"


# The services a page can show in a frame: those of the editor (``embedAddress.ts``).
_FRAMED = re.compile(
    r"(?:www\.|m\.)?(?:youtube\.com|youtube-nocookie\.com|youtu\.be|vimeo\.com"
    r"|player\.vimeo\.com|loom\.com|figma\.com|embed\.figma\.com|maps\.google\.com"
    r"|drive\.google\.com|docs\.google\.com)"
)


def show_address(c: "Converter", flow: "Flow", address: str) -> None:
    """A page of the web in the page: in a frame when the editor can, else as a card."""
    address = address.strip()
    if address.startswith("//"):
        address = f"https:{address}"
    try:
        parts = urlsplit(address)
        host = (parts.hostname or "").lower()
    except ValueError:
        parts, host = urlsplit(""), ""
    framed = bool(_FRAMED.fullmatch(host)) or (
        host in ("google.com", "www.google.com") and parts.path.startswith("/maps")
    )
    if framed and parts.scheme in ("http", "https"):
        address = parts._replace(scheme="https").geturl()
        c.resolve(address)
        c.add(flow, c.block({"type": "embed", "attrs": {"url": address, "height": 400}}))
        return
    found = c.resolve(address)
    if found and found == address and parts.scheme == "https" and "." in host:
        c.add(flow, c.block(b.bookmark_node(address)))
        return
    marks = with_mark(PLAIN, "link", {"href": found}) if found else PLAIN
    if address and not address.lower().startswith(("javascript:", "data:")):
        c._text(f" {address} " if not found else address, marks, flow)


def _widget(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    target = call.target("url", "", "src")
    address = call.param("url", "src", "link", "")
    if target is not None and target.tag == "ri:url":
        address = target.get("ri:value")
    elif re.search(r"[?&]url=(https?[^&]+)", address):
        address = unquote(parse_qs(urlsplit(address).query).get("url", [address])[-1])
    if not re.match(r"(?:https?:)?//", address) and "." in address and "/" in address:
        address = f"https://{address.lstrip('/')}"
    if not re.match(r"(?:https?:)?//", address):
        note(c, call, flow, name=address or None)
        _pour(c, call, marks, flow)
        return "missing"
    show_address(c, flow, address)
    _pour(c, call, marks, flow)
    framed = bool(flow.blocks) and b.own(flow.blocks[-1])["type"] == "embed"
    return "same" if framed else "changed"


def _link(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    words = call.param("text", "linktext", "alias", "title", "", "url")
    target = call.target("url", "link", "page", "")
    if target is not None:
        c.point(target, "", [words] if words else [], marks, flow)
    elif address := call.param("url", "href", "link").strip():
        found = c.resolve(address)
        flow.text(words, with_mark(marks, "link", {"href": found}) if found else marks)
    else:
        flow.text(words, marks)
    _pour(c, call, marks, flow)
    return "changed"


def _redirect(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    c.flush(flow)
    c._text(f"{c.phrase('redirect')} ", with_mark(marks, "italic"), flow)
    target = call.target("location", "", "page", "url")
    if target is not None:
        c.point(target, "", [], marks, flow)
    elif address := call.param("location", "url", "page", "").strip():
        c.link(flow, marks, [], c.resolve(address), address)
    c.flush(flow)
    return "changed"


def _button(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    label = call.param("buttonlabel", "label", "text", "title", "name", "")
    target = call.target("url", "link", "page", "href", "location")
    address = call.param("url", "link", "href").strip()
    if target is not None and target.tag == "ri:url":
        address, target = target.get("ri:value"), None
    if target is None and re.match(r"https://\S+$", address):
        found = c.resolve(address)
        if found == address:
            attrs = {"label": label or address, "url": address}
            c.add(flow, c.block({"type": "button", "attrs": attrs}))
            _pour(c, call, marks, flow)
            return "changed"
    if target is not None or address:
        if target is not None:
            c.point(target, "", [label] if label else [], marks, flow)
        else:
            c.link(flow, marks, [label] if label else [], c.resolve(address), address)
        _pour(c, call, marks, flow)
        return "changed"
    note(c, call, flow, name=label or None)
    _pour(c, call, marks, flow)
    return "missing"


# --- Pictures, formulas, data -----------------------------------------------


def _diagram(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    """A diagram shows as the picture its app keeps among the files of the page."""
    names = [
        call.params[key].strip()
        for key in ("diagramname", "name", "diagramdisplayname", "displayname", "filename", "")
        if call.params.get(key, "").strip()
    ]
    page = _page_param(call)
    where = {
        "space_key": page.get("ri:space-key") or c.home.space_key,
        "page_title": page.get("ri:content-title") or c.home.title,
        "content_id": call.param("pageid", "contentid", "ceoid") or None
        if call.name.startswith("inc-")
        else None,
    }
    for name in names:
        bare = re.sub(r"\.(?:drawio|xml|bmml|vsdx?|png|svg)$", "", name, flags=re.IGNORECASE)
        for candidate in dict.fromkeys(
            (f"{name}.png", f"{bare}.png", f"{name}.svg", f"{bare}.svg", f"{name}.jpg", name)
        ):
            found = c.links.attachment(candidate, **where)
            if found is None:
                continue
            c.outgoing.append(Outgoing("attachment", candidate, found.url))
            if candidate == name and not re.search(r"\.(?:png|svg|jpe?g|gif)$", name):
                c.add(flow, c.block(b.media_node("file", found.url, found.name)))
            else:
                width = re.match(r"\d+", call.param("width"))
                size = int(width[0]) if width and 0 < int(width[0]) < 10_000 else None
                c.add(flow, c.block(b.image_node(found.url, found.name, width=size)))
            return "changed"
    note(c, call, flow, name=names[0] if names else None)
    return "missing"


def _source(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    code = call.plain if call.plain is not None else call.rich.text() if call.rich else ""
    if not code.strip():
        address = call.param("url", "specificationurl", "src")
        note(c, call, flow, name=address)
        return "missing"
    if title := _title(c, call.param("title")):
        c.add(flow, c.paragraph(title))
    c.add(flow, c.block(b.code_node(trim_code(code), call.option("language"))))
    return "changed"


def _formula(call: Call) -> str:
    text = call.plain if call.plain is not None else call.rich.text() if call.rich else ""
    text = (text or call.param("body", "equation", "formula", "")).strip()
    for start, end in (("$$", "$$"), ("\\[", "\\]"), ("\\(", "\\)"), ("$", "$")):
        if len(text) > len(start) + len(end) and text.startswith(start) and text.endswith(end):
            return text[len(start) : -len(end)].strip()
    return text


def _math(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    formula = _formula(call)
    if not formula:
        return "same"
    c.add(flow, c.block({"type": "math", "attrs": {"expression": formula}}))
    return "same"


def _math_inline(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    if formula := _formula(call):
        flow.text(formula, with_mark(marks, "code"))
    return "changed"


def _roadmap(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    """The plan is in a parameter, in JSON: its lanes and bars as a table."""
    try:
        plan = json.loads(unquote(call.param("source")))
        unit = str(plan.get("timeline", {}).get("displayOption", "")).lower()
        rows = [
            [
                str(lane.get("title") or ""),
                str(bar.get("title") or ""),
                str(bar.get("startDate") or "")[:10],
                f"{round(float(bar.get('duration') or 0), 1):g} {unit}".strip(),
                str(bar.get("description") or ""),
            ]
            for lane in plan.get("lanes") or []
            for bar in lane.get("bars") or [{}]
        ]
        markers = [
            ["", str(mark.get("title") or ""), str(mark.get("markerDate") or "")[:10], "", ""]
            for mark in plan.get("markers") or []
        ]
        title = unquote(str(plan.get("title") or ""))
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        note(c, call, flow)
        return "missing"
    if words := _title(c, unquote(call.param("title")) or title):
        c.add(flow, c.paragraph(words))
    head = [c.phrase(key) for key in ("lane", "item", "start", "duration", "description")]
    c.add(flow, *_plain_table(c, [head, *rows, *markers]))
    return "changed"


def _plain_table(c: "Converter", rows: list[list[str]], header: bool = True) -> list[Json]:
    grid = [
        [
            Cell(
                [b.text_node(text, PLAIN)] if (text := " ".join(clean(value).split())) else [],
                header=header and index == 0,
            )
            for value in row
        ]
        for index, row in enumerate(rows)
    ]
    return c.table(grid)


def _csv(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    text = call.plain if call.plain is not None else call.rich.text() if call.rich else ""
    named = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|", "blank": " "}
    mark = call.param("delimiter", "separator")
    mark = named.get(mark.lower(), mark)
    if len(mark) != 1:
        mark = max(",;\t|", key=text.split("\n", 1)[0].count) if text.strip() else ","
    try:
        rows = [row for row in csv.reader(io.StringIO(text.strip()), delimiter=mark) if row]
    except csv.Error:
        rows = []
    if not rows:
        return _source(c, call, marks, flow)
    c.add(flow, *_plain_table(c, rows, call.param("heading", "firstrowisheader") != "false"))
    return "changed"


def _chart(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    """A chart is drawn from the tables it holds: they stay."""
    inside = _inside(c, call, marks)
    if not inside:
        note(c, call, flow)
        return "missing"
    if title := _title(c, call.param("title")):
        c.add(flow, c.paragraph(title))
    c.add(flow, *inside)
    return "changed"


def _html(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    source = call.plain if call.plain is not None else ""
    found = c.blocks(c.read(Text("storage", source)), marks) if source.strip() else []
    if call.rich is not None:
        found.extend(c.blocks(call.rich.children, marks))
    if not found:
        note(c, call, flow)
        return "missing"
    c.add(flow, *found)
    return "changed"


def _table_places(text: str) -> int:
    """The most cells the tables of a markdown text may have. Every row is as wide as the first,
    and up to an empty line each line under a table is one, also with no ``|`` in it."""
    places = widest = lines = 0
    for line in (*re.split(r"\r\n?|\n", text), ""):
        if line.strip(" \t"):
            widest, lines = max(widest, line.count("|") + 1), lines + 1
        else:
            places += widest * lines if widest > 1 else 0
            widest = lines = 0
    return places


def _markdown(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    from syna.pages.markdown import Image, markdown_blocks

    text = call.plain if call.plain is not None else call.rich.text() if call.rich else ""
    if not text.strip():
        if address := call.param("url", "link", ""):
            show_address(c, flow, address)
            return "changed"
        return "same"

    def picture(target: str, wiki: bool) -> Image | None:
        url, name = c._image_address(target, "")
        return Image(url, name) if url else None

    text = clean(text)
    places = _table_places(text)
    if places > c.room:
        c.lose("table.too_large")
        c.add(flow, *c.plain(text))
        return "changed"
    c.room -= places

    def address(target: str, wiki: bool) -> str | None:
        found = c.resolve(target)
        return found.worded if isinstance(found, Unsaid) and not wiki else found

    found = markdown_blocks(text, link=address, image=picture)
    for block in b.walk(found):
        block["attrs"]["id"] = c.ids()
        own = b.own(block)
        if own["type"] == "image":
            own["attrs"].pop("showPreview", None)
    c.add(flow, *found)
    return "same"


def _wiki(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    text = call.plain if call.plain is not None else call.rich.text() if call.rich else ""
    parts = c.read(Text("wiki", text), confluence=True)
    if "inline" in call.name and len(parts) == 1 and isinstance(parts[0], Node):
        parts = parts[0].children if parts[0].tag == "p" else parts
    c.visit_all(parts, marks, flow)
    if "inline" not in call.name:
        c.flush(flow)
    return "same"


def _task_items(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    """The lists of tasks of before Confluence had its own: a line each."""
    text = call.plain if call.plain is not None else call.rich.text() if call.rich else ""
    if title := _title(c, call.param("title", "")):
        c.add(flow, c.paragraph(title))
    c.flush(flow)
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("||"):
            continue
        done = False
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            done, line = cells[0].upper() == "T", " ".join(cells[-1:])
        if line:
            item = b.content_node("checkListItem", [b.text_node(line, PLAIN)], checked=done)
            flow.blocks.append(c.block(item))
    return "changed"


def _date(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    value = call.param("date", "value", "timestamp", "")
    if value.isdigit() and len(value) >= 12:
        value = datetime.fromtimestamp(int(value[:13]) / 1000, UTC).date().isoformat()
    c._time(Node("time", {"datetime": value}, [value]), marks, flow)
    return "same"


# --- What does not come over ------------------------------------------------


def note(c: "Converter", call: Call, flow: "Flow", name: str | None = None) -> None:
    """A line that stands where the macro was, with its name. One known by another page, or by a
    file of it, has a link instead: whoever reads this page may not know how that is called."""
    pointer = None
    if name is None:
        key = next((one for one in _NAMES if call.params.get(one) or call.elsewhere(one)), "")
        name = call.param(key)
        pointer = call.elsewhere(key) or (None if name else call.elsewhere())
        if key == "" and pointer is None and (page := _page_here(c, call, name)):
            name, pointer = "", Node("ri:page", page)
    title = call.spec.title if call.spec else call.name or "?"
    name = " ".join(name.split())[:300]
    phrase = "macro_named" if name and name != title else "macro"
    marks = with_mark(with_mark(PLAIN, "italic"), "textColor", {"stringValue": "gray"})
    if not flow.in_paragraph:
        c.flush(flow)
    c._text(f" {c.phrase(phrase, title=title, name=name)} ", marks, flow)
    if pointer is not None:
        c.point(pointer, "", [], PLAIN, flow)
    if not flow.in_paragraph and flow.run and call.name not in ("include", "excerpt-include"):
        c.flush(flow)


def _page_here(c: "Converter", call: Call, words: str) -> dict[str, str]:
    """The page these words of a macro name, {} when they are not those of one that is known."""
    page = _named_page(words) if words else {}
    if page and (space := call.param("space", "spacekey")):
        page.setdefault("ri:space-key", space)
    title = page.get("ri:content-title", "")
    return page if title and c.has_page(page.get("ri:space-key") or None, title) else {}


def _point_at_pages(c: "Converter", call: Call) -> None:
    """Have what names a page in words, as wiki markup and old macros do, as a pointer to it. The
    parameter without a name is one when it says the space too: it may be anything else."""
    for key in (*_PAGES, ""):
        words = call.params.get(key, "")
        if key in call.nodes or not (key or re.match(r"~?[A-Za-z0-9._-]+:\s*[^/\s]", words)):
            continue
        if page := _page_here(c, call, words):
            call.nodes[key] = Node("ac:parameter", {}, [Node("ri:page", page)])
            call.params[key] = ""


def _note(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    note(c, call, flow)
    _pour(c, call, marks, flow)
    return "missing"


def _form(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    return _note(c, call, marks, flow)


def _condition(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    if not flow.in_paragraph:
        c.flush(flow)
    grey = with_mark(with_mark(PLAIN, "italic"), "textColor", {"stringValue": "gray"})
    c._text(f" {c.phrase('condition')} ", grey, flow)
    if not flow.in_paragraph:
        c.flush(flow)
    return "missing"


def _hidden(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    """Nothing to see, there or here. A body was hidden from everybody, and the report says it."""
    return "missing" if call.body or call.spec is None else call.spec.outcome


def _unknown(c: "Converter", call: Call, marks: Marks, flow: "Flow") -> Outcome:
    if call.rich is None and not (call.plain and call.plain.strip()):
        note(c, call, flow)
        return "missing"
    if title := _title(c, call.param("title")):
        c.add(flow, c.paragraph(title))
    _pour(c, call, marks, flow)
    return "changed"


type _Handler = Callable[["Converter", Call, Marks, "Flow"], Outcome]
_HANDLERS: dict[str, _Handler] = {
    "align": _align,
    "anchor": _anchor,
    "aside": _aside,
    "attachments": _attachments,
    "body": _body,
    "button": _button,
    "callout": _callout,
    "chart": _chart,
    "children": _children,
    "code": _code,
    "color": _color,
    "column": _column,
    "condition": _condition,
    "csv": _csv,
    "date": _date,
    "diagram": _diagram,
    "divider": _divider,
    "excerpt": _excerpt,
    "excerpt_include": _excerpt_include,
    "expand": _expand,
    "file": _file,
    "footnote": _footnote,
    "form": _form,
    "gallery": _gallery,
    "hidden": _hidden,
    "html": _html,
    "image": _picture,
    "include": _include,
    "jira": _jira,
    "link": _link,
    "markdown": _markdown,
    "math": _math,
    "math_inline": _math_inline,
    "note": _note,
    "quiet": _hidden,
    "quote": _quote,
    "redirect": _redirect,
    "report": _report,
    "roadmap": _roadmap,
    "section": _section,
    "source": _source,
    "status": _status,
    "step": _step,
    "strike": _strike,
    "tab": _tab,
    "tabs": _tabs,
    "tasklist": _task_items,
    "toc": _toc,
    "toc_zone": _toc_zone,
    "unknown": _unknown,
    "user": _user,
    "widget": _widget,
    "wiki": _wiki,
}
