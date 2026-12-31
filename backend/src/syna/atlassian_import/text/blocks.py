"""The blocks and the runs of text of a Syna page (``syna.pages.document``), and what turns
blocks back into lines where only text may go: a table cell, a comment.

The shapes are those the editor writes, attribute by attribute: a document that differs is
"corrected" by the first editor that opens it, as an edit of whoever opened it.
"""

import re
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from syna.atlassian_import.text import Json

# The marks of a run: type to attributes. Never changed in place.
type Marks = dict[str, Json]

PLAIN: Marks = {}
_NAMESPACE = uuid.UUID("0f1b3f0e-3c55-4a0b-9d1c-6f3d1d8f7a21")
_TEXT_BLOCK = {"backgroundColor": "default", "textColor": "default", "textAlignment": "left"}
# What the code mark of the editor does not go with.
_NOT_IN_CODE = ("bold", "italic", "underline", "strike", "textColor", "backgroundColor")
TEXTUAL = frozenset(
    {
        "paragraph",
        "bulletListItem",
        "numberedListItem",
        "checkListItem",
        "toggleListItem",
    }
)
# Blocks nested deeper hang from this level: the server walks a page with recursion.
MAX_NESTING = 24
BREAK: Json = {"type": "hardBreak"}


class Ids:
    """Ids of blocks that are the same each time the same text of the same page is read."""

    def __init__(self, seed: str) -> None:
        self._base = uuid.uuid5(_NAMESPACE, seed)
        self._count = 0

    def __call__(self) -> str:
        self._count += 1
        return str(uuid.uuid5(self._base, str(self._count)))


def with_mark(marks: Marks, kind: str, attrs: Json | None = None) -> Marks:
    return {**marks, kind: attrs or {}}


def text_node(text: str, marks: Marks) -> Json:
    node: Json = {"type": "text", "text": text}
    if marks:
        if "code" in marks:
            # A link says more than the typeface of its words.
            out = ("code",) if "link" in marks else _NOT_IN_CODE
            marks = {kind: attrs for kind, attrs in marks.items() if kind not in out}
        node["marks"] = [
            {"type": kind, "attrs": attrs} if attrs else {"type": kind}
            for kind, attrs in sorted(marks.items())
        ]
    return node


def merged(nodes: Iterable[Json]) -> list[Json]:
    """Runs next to each other with the same marks as one."""
    out: list[Json] = []
    for (is_text, _), group in groupby(nodes, lambda n: (n["type"] == "text", n.get("marks"))):
        run = list(group)
        if is_text and len(run) > 1:
            run = [{**run[0], "text": "".join(node["text"] for node in run)}]
        out.extend(run)
    return out


def without_whole_bold(nodes: list[Json]) -> list[Json]:
    """The run of a heading without the bold that covers all of it: that is how a heading looks,
    and writing it as well says nothing. Bold over a part of it stays."""

    def bold(node: Json) -> bool:
        return any(mark["type"] == "bold" for mark in node.get("marks") or [])

    if not all(bold(node) for node in nodes if node["type"] == "text" and node["text"].strip()):
        return nodes
    out = []
    for node in nodes:
        if bold(node):
            marks = [mark for mark in node["marks"] if mark["type"] != "bold"]
            node = {key: value for key, value in node.items() if key != "marks"}
            if marks:
                node["marks"] = marks
        out.append(node)
    return merged(out)


def trimmed(nodes: list[Json]) -> list[Json]:
    """Without the spaces and the line breaks at both ends, and the spaces before a break."""
    out: list[Json] = []
    for node in nodes:
        if node["type"] == "hardBreak":
            _strip_end(out)
            if not out:
                continue
        out.append(node)
    while True:
        _strip_end(out)
        if not out or out[-1]["type"] != "hardBreak":
            return merged(out)
        out.pop()


def _strip_end(nodes: list[Json]) -> None:
    while nodes and nodes[-1]["type"] == "text":
        text = nodes[-1]["text"].rstrip(" ")
        if text:
            if text != nodes[-1]["text"]:
                nodes[-1] = {**nodes[-1], "text": text}
            return
        nodes.pop()


def words_of(nodes: Iterable[Json]) -> str:
    return "".join(
        " " if node["type"] == "hardBreak" else node.get("text") or node["attrs"].get("date") or ""
        for node in nodes
    )


# --- Blocks -----------------------------------------------------------------


def container(ids: Ids, content: Json, children: list[Json] | None = None) -> Json:
    nodes = [content]
    if children:
        nodes.append({"type": "blockGroup", "content": children})
    return {"type": "blockContainer", "attrs": {"id": ids()}, "content": nodes}


def content_node(kind: str, inline: list[Json] | None = None, **attrs: Any) -> Json:
    """A block of text: a paragraph, a heading, an item of a list."""
    node: Json = {"type": kind, "attrs": {**_TEXT_BLOCK, **attrs}}
    if inline:
        node["content"] = inline
    return node


def quote_node(inline: list[Json]) -> Json:
    node: Json = {"type": "quote", "attrs": {"backgroundColor": "default", "textColor": "default"}}
    if inline:
        node["content"] = inline
    return node


def callout_node(inline: list[Json], tone: str = "note", icon: str = "", color: str = "") -> Json:
    node: Json = {"type": "callout", "attrs": {"tone": tone, "icon": icon, "color": color}}
    if inline:
        node["content"] = inline
    return node


def code_node(code: str, language: str = "text") -> Json:
    node: Json = {"type": "codeBlock", "attrs": {"language": language or "text"}}
    if code:
        node["content"] = [{"type": "text", "text": code}]
    return node


def image_node(
    url: str, name: str, caption: str = "", width: int | None = None, align: str = "left"
) -> Json:
    attrs: Json = {
        "backgroundColor": "default",
        "textAlignment": align,
        "url": url,
        "name": name,
        "caption": caption,
    }
    if width:
        attrs["previewWidth"] = width
    return {"type": "image", "attrs": attrs}


def media_node(kind: str, url: str, name: str, caption: str = "") -> Json:
    """A ``file``, ``video`` or ``audio`` block."""
    attrs: Json = {"backgroundColor": "default", "url": url, "name": name, "caption": caption}
    if kind == "video":
        attrs["textAlignment"] = "left"
    if kind == "file":
        attrs["showFilePreview"] = True
    return {"type": kind, "attrs": attrs}


def bookmark_node(url: str, title: str = "") -> Json:
    return {
        "type": "bookmark",
        "attrs": {"url": url, "title": title, "description": "", "site": "", "image": ""},
    }


def columns(ids: Ids, cells: list[list[Json]], widths: list[float]) -> Json:
    """Blocks side by side; an empty column holds an empty paragraph, as the editor wants."""
    return {
        "type": "columnList",
        "attrs": {"id": ids()},
        "content": [
            {
                "type": "column",
                "attrs": {"id": ids(), "width": width},
                "content": cell or [container(ids, content_node("paragraph"))],
            }
            for cell, width in zip(cells, widths, strict=True)
        ],
    }


def own(block: Json) -> Json:
    """The content of a container; of a row of columns, itself."""
    return block["content"][0] if block["type"] == "blockContainer" else block


def nested(block: Json) -> list[Json]:
    """The blocks inside a container, without making room for any."""
    if block["type"] == "blockContainer" and len(block["content"]) > 1:
        return block["content"][1]["content"]
    return []


def nest(block: Json, children: list[Json]) -> None:
    if not children:
        return
    if len(block["content"]) > 1:
        block["content"][1]["content"].extend(children)
    else:
        block["content"].append({"type": "blockGroup", "content": children})


def limit_nesting(blocks: list[Json], level: int = 1) -> list[Json]:
    """The same blocks in the same order, none deeper than :data:`MAX_NESTING`."""
    out: list[Json] = []
    for block in blocks:
        if block["type"] == "columnList":
            for column in block["content"]:
                column["content"] = limit_nesting(column["content"], level + 1)
            out.append(block)
            continue
        out.append(block)
        inside = nested(block)
        if not inside:
            continue
        inside = limit_nesting(inside, level + 1)
        if level < MAX_NESTING or own(block)["type"] in ("tabs", "tab"):
            block["content"][1]["content"] = inside
        else:
            del block["content"][1:]
            out.extend(inside)
    return out


# --- Blocks as lines --------------------------------------------------------


@dataclass(slots=True)
class Lines:
    """Blocks written as lines of text, for a place that holds nothing else."""

    lines: list[list[Json]] = field(default_factory=list)
    # Whether a line starts a paragraph of its own rather than going on with a list or a table.
    apart: list[bool] = field(default_factory=list)
    # What has no text at all (an image, the list of the sub-pages), for who can put it elsewhere.
    media: list[Json] = field(default_factory=list)
    # The kinds of block that lost their shape.
    kinds: set[str] = field(default_factory=set)

    def add(self, line: list[Json], apart: bool = False) -> None:
        self.lines.append(line)
        self.apart.append(apart)

    def inline(self, *, spaced: bool = False) -> list[Json]:
        """The lines as one run, with an empty line between paragraphs when ``spaced``."""
        out: list[Json] = []
        for index, (line, apart) in enumerate(zip(self.lines, self.apart, strict=True)):
            if index:
                out.append(BREAK)
                if spaced and (apart or self.apart[index - 1]):
                    out.append(BREAK)
            out.extend(line)
        return trimmed(out)


_INDENT = "\u00a0\u00a0\u00a0"
_BOLD = {"type": "bold"}
_RULE = "─" * 10


def as_lines(blocks: list[Json]) -> Lines:
    out = Lines()
    _lines(blocks, "", out)
    return out


def _bold(nodes: list[Json]) -> list[Json]:
    """The run in bold, where its marks allow it."""
    out = []
    for node in nodes:
        marks = node.get("marks") or []
        if node["type"] == "text" and not any(m["type"] in ("bold", "code") for m in marks):
            node = {**node, "marks": sorted([*marks, _BOLD], key=lambda mark: mark["type"])}
        out.append(node)
    return out


def _lines(blocks: list[Json], indent: str, out: Lines) -> None:
    number = 0
    for block in blocks:
        node = own(block)
        kind, attrs = node["type"], node.get("attrs") or {}
        inline: list[Json] = node.get("content") or []
        number = attrs.get("start", number + 1) if kind == "numberedListItem" else 0
        inner = indent
        if kind == "columnList":
            out.kinds.add(kind)
            for column in inline:
                _lines(column["content"], indent, out)
            continue
        if kind == "paragraph":
            if inline or not nested(block):
                out.add([*_lead(indent), *inline], apart=not indent)
            inner = indent + _INDENT
        elif kind in ("heading", "toggleListItem", "callout", "quote"):
            out.kinds.add(kind)
            if inline:
                bold = kind in ("heading", "toggleListItem")
                out.add([*_lead(indent), *(_bold(inline) if bold else inline)], apart=not indent)
        elif kind in ("bulletListItem", "numberedListItem", "checkListItem"):
            out.kinds.add("list")
            sign = "• "
            if kind == "numberedListItem":
                sign = f"{number}. "
            elif kind == "checkListItem":
                sign = "☑ " if attrs.get("checked") else "☐ "
            out.add([*_lead(indent + sign), *inline])
            inner = indent + _INDENT
        elif kind == "codeBlock":
            out.kinds.add(kind)
            for line in "".join(part["text"] for part in inline).split("\n"):
                out.add([*_lead(indent), *([text_node(line, {"code": {}})] if line else [])])
        elif kind == "table":
            out.kinds.add(kind)
            for row in inline:
                cells = [cell["content"][0].get("content") or [] for cell in row["content"]]
                line: list[Json] = []
                for cell in cells:
                    if line and cell:
                        line.append(text_node(" | ", PLAIN))
                    line.extend(cell)
                if line:
                    out.add([*_lead(indent), *line])
        elif kind == "tab":
            out.kinds.add(kind)
            if attrs.get("title"):
                out.add(_bold([*_lead(indent), text_node(attrs["title"], PLAIN)]))
        elif kind == "math":
            out.kinds.add(kind)
            for line in str(attrs.get("expression") or "").split("\n"):
                if line:
                    out.add([*_lead(indent), text_node(line, {"code": {}})])
        elif kind in ("image", "file", "video", "audio", "embed", "bookmark", "button"):
            out.kinds.add(kind)
            _media_line(kind, attrs, block, indent, out)
        elif kind == "divider":
            out.kinds.add(kind)
            out.add([*_lead(indent), text_node(_RULE, PLAIN)])
        elif kind == "tabs":
            out.kinds.add(kind)
        else:
            # The list of the sub-pages, a table of contents, a database: they hold no word.
            out.kinds.add(kind)
            out.media.append(block)
        _lines(nested(block), inner, out)


def _lead(text: str) -> list[Json]:
    return [text_node(text, PLAIN)] if text else []


def _media_line(kind: str, attrs: Json, block: Json, indent: str, out: Lines) -> None:
    url = str(attrs.get("url") or "")
    label = str(attrs.get("name") or attrs.get("title") or attrs.get("label") or url)
    marks = with_mark(PLAIN, "link", {"href": url}) if url else PLAIN
    if label:
        out.add([*_lead(indent), text_node(label, marks)])
    if caption := str(attrs.get("caption") or ""):
        for line in caption.split("\n"):
            out.add([*_lead(indent), text_node(line, PLAIN)] if line else [])
    if kind in ("image", "video", "audio", "embed"):
        out.media.append(block)


def walk(blocks: list[Json]) -> Iterator[Json]:
    """Every block, those inside others after what holds them."""
    for block in blocks:
        yield block
        if block["type"] == "columnList":
            for column in block["content"]:
                yield from walk(column["content"])
        else:
            yield from walk(nested(block))


# --- Colours ----------------------------------------------------------------

_NAMED = {
    "black": "000000",
    "white": "ffffff",
    "gray": "808080",
    "grey": "808080",
    "silver": "c0c0c0",
    "lightgrey": "d3d3d3",
    "lightgray": "d3d3d3",
    "red": "ff0000",
    "darkred": "8b0000",
    "maroon": "800000",
    "crimson": "dc143c",
    "orange": "ffa500",
    "darkorange": "ff8c00",
    "brown": "a52a2a",
    "yellow": "ffff00",
    "lightyellow": "ffffe0",
    "gold": "ffd700",
    "green": "008000",
    "darkgreen": "006400",
    "lightgreen": "90ee90",
    "lime": "00ff00",
    "olive": "808000",
    "teal": "008080",
    "cyan": "00ffff",
    "aqua": "00ffff",
    "blue": "0000ff",
    "darkblue": "00008b",
    "lightblue": "add8e6",
    "navy": "000080",
    "purple": "800080",
    "violet": "ee82ee",
    "indigo": "4b0082",
    "magenta": "ff00ff",
    "fuchsia": "ff00ff",
    "pink": "ffc0cb",
}
_RGB = re.compile(r"rgba?\(\s*([\d.]+)(%?)[\s,]+([\d.]+)%?[\s,]+([\d.]+)%?(?:[\s,/]+([\d.]+)(%?))?")
_HEX = re.compile(r"#?([0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})")
# Where a hue ends and the next colour of the editor starts, in degrees.
_HUES = ((16, "red"), (43, "orange"), (68, "yellow"), (172, "green"), (252, "blue"))
_HUES_END = ((290, "purple"), (345, "pink"), (361, "red"))


def _rgb(value: str) -> tuple[float, float, float] | None:
    value = value.strip().lower().removesuffix("!important").strip()
    if value.startswith("var(") and "," in value:
        # A token of the design system, with the colour it stands for after it.
        value = value.split(",", 1)[1].strip().removesuffix(")").strip()
    value = _NAMED.get(value, value)
    if match := _HEX.fullmatch(value):
        code = match[1]
        if len(code) in (3, 4):
            code = "".join(char * 2 for char in code)
        if code[6:] == "00":
            return None
        red, green, blue = (int(code[at : at + 2], 16) / 255 for at in (0, 2, 4))
        return red, green, blue
    if match := _RGB.match(value):
        whole = 100 if match[2] else 255
        try:
            if match[5] is not None and float(match[5]) == 0:
                return None
            red, green, blue = (min(float(match[at]) / whole, 1.0) for at in (1, 3, 4))
        except ValueError:
            return None
        return red, green, blue
    return None


def color_name(value: str, *, background: bool = False) -> str | None:
    """The colour of the editor nearest to one of CSS; None for what looks like no colour:
    dark text, a white background."""
    found = _rgb(value)
    if found is None:
        return None
    high, low = max(found), min(found)
    saturation = (high - low) / high if high else 0.0
    if background:
        if low > 0.98:
            return None
        if saturation < 0.05:
            return "gray"
    else:
        if high < 0.36:
            return None
        if saturation < 0.18:
            return "gray" if high < 0.9 else None
    red, green, blue = found
    span = high - low
    if high == red:
        hue = 60 * (((green - blue) / span) % 6)
    elif high == green:
        hue = 60 * ((blue - red) / span + 2)
    else:
        hue = 60 * ((red - green) / span + 4)
    name = next(name for end, name in (*_HUES, *_HUES_END) if hue < end)
    if name == "orange" and high < 0.7 and not background:
        return "brown"
    return name


# The six colours of a callout; the others of the editor go to the nearest.
CALLOUT_COLOR = {
    "gray": "gray",
    "brown": "orange",
    "red": "red",
    "orange": "orange",
    "yellow": "amber",
    "green": "green",
    "blue": "blue",
    "purple": "blue",
    "pink": "red",
}


def style_of(value: str) -> dict[str, str]:
    """The declarations of a ``style`` attribute."""
    out: dict[str, str] = {}
    # What is longer was never written by a person.
    for part in re.split(r";(?![^(]*\))", value[:4000]):
        name, colon, declared = part.partition(":")
        if colon and declared.strip():
            out[name.strip().lower()] = declared.strip()
    return out
