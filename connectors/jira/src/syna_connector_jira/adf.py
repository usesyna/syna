"""Atlassian Document Format (ADF) to Markdown.

Jira Cloud returns descriptions and comments as an ADF tree. The conversion keeps what a
reader needs (structure, code, links, mentions, tables) and drops presentation only
(colours, alignment, layouts). Unknown nodes are rendered through their children or their
text, so a new node type degrades to plain text instead of disappearing.
"""

import re
from datetime import UTC, datetime
from typing import Any

Node = dict[str, Any]

_PANEL_LABELS = {
    "info": "Info",
    "note": "Note",
    "tip": "Tip",
    "success": "Success",
    "warning": "Warning",
    "error": "Error",
}


def adf_to_markdown(document: Any) -> str:
    """Markdown of an ADF document. Text that is already a string is returned as it is."""
    if isinstance(document, str):
        return document.strip()
    if not isinstance(document, dict):
        return ""
    if document.get("type") != "doc":
        return _block(document).strip()
    return _blocks(_children(document)).strip()


def _children(node: Node) -> list[Node]:
    return [child for child in node.get("content") or [] if isinstance(child, dict)]


def _attrs(node: Node) -> dict[str, Any]:
    return node.get("attrs") or {}


def _blocks(nodes: list[Node], separator: str = "\n\n") -> str:
    return separator.join(text for text in (_block(node) for node in nodes) if text.strip())


def _block(node: Node) -> str:
    kind = node.get("type")
    attrs = _attrs(node)
    if kind == "paragraph":
        return _inlines(_children(node))
    if kind == "heading":
        level = min(max(int(attrs.get("level") or 1), 1), 6)
        return f"{'#' * level} {_inlines(_children(node))}"
    if kind == "bulletList":
        return _list(_children(node), lambda _: "- ")
    if kind == "orderedList":
        start = int(attrs.get("order") or 1)
        return _list(_children(node), lambda index: f"{start + index}. ")
    if kind == "taskList":
        return _list(
            _children(node),
            lambda index: "- [x] " if _is_done(_children(node)[index]) else "- [ ] ",
        )
    if kind == "decisionList":
        return _list(_children(node), lambda _: "- Decision: ")
    if kind == "codeBlock":
        return _code_block(node)
    if kind == "blockquote":
        return _quote(_blocks(_children(node)))
    if kind == "panel":
        label = _PANEL_LABELS.get(attrs.get("panelType"), "Note")
        return _quote(f"**{label}:** {_blocks(_children(node))}")
    if kind == "rule":
        return "---"
    if kind == "table":
        return _table(node)
    if kind in ("expand", "nestedExpand"):
        title = attrs.get("title")
        body = _blocks(_children(node))
        return f"**{title}**\n\n{body}" if title else body
    if kind in ("mediaSingle", "mediaGroup"):
        return " ".join(_media(child) for child in _children(node))
    if kind in ("blockCard", "embedCard"):
        return _card(attrs)
    if kind in ("listItem", "taskItem", "decisionItem", "blockTaskItem"):
        return _item_body(node)
    if kind in ("text", "hardBreak", "mention", "emoji", "date", "status", "inlineCard"):
        return _inline(node)
    if "text" in node:
        return str(node["text"])
    # Extensions, layouts, sync blocks and anything newer: keep their content.
    children = _children(node)
    if children and all(_is_inline(child) for child in children):
        return _inlines(children)
    return _blocks(children)


def _is_inline(node: Node) -> bool:
    return node.get("type") in {
        "text",
        "hardBreak",
        "mention",
        "emoji",
        "date",
        "status",
        "inlineCard",
        "mediaInline",
        "placeholder",
    }


def _is_done(item: Node) -> bool:
    return _attrs(item).get("state") in ("DONE", "DECIDED")


def _item_body(item: Node) -> str:
    children = _children(item)
    if children and all(_is_inline(child) for child in children):
        return _inlines(children)
    return _blocks(children, separator="\n")


def _list(items: list[Node], marker: Any) -> str:
    lines: list[str] = []
    for index, item in enumerate(items):
        prefix = marker(index)
        first, *rest = (_item_body(item) or "").split("\n")
        lines.append(f"{prefix}{first}".rstrip())
        # Nested lines are indented under the text of the item.
        lines.extend(" " * len(prefix) + line if line else "" for line in rest)
    return "\n".join(lines)


def _code_block(node: Node) -> str:
    code = "".join(str(child.get("text", "")) for child in _children(node))
    longest = max((len(run) for run in re.findall(r"`+", code)), default=0)
    fence = "`" * max(3, longest + 1)
    language = _attrs(node).get("language") or ""
    return f"{fence}{language}\n{code}\n{fence}"


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.split("\n"))


def _table(node: Node) -> str:
    rows = [
        [_cell(cell) for cell in _children(row)]
        for row in _children(node)
        if row.get("type") == "tableRow"
    ]
    rows = [row for row in rows if row]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    # Markdown tables need a header row; the first row plays that part.
    lines = [_row(rows[0]), _row(["---"] * width)]
    lines.extend(_row(row) for row in rows[1:])
    return "\n".join(lines)


def _cell(cell: Node) -> str:
    text = _blocks(_children(cell), separator="\n")
    return text.replace("|", "\\|").replace("\n", "<br>")


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _media(node: Node) -> str:
    attrs = _attrs(node)
    name = attrs.get("alt") or attrs.get("name")
    if attrs.get("type") == "external" and attrs.get("url"):
        return f"![{name or 'image'}]({attrs['url']})"
    return f"[Attachment: {name}]" if name else "[Attachment]"


def _card(attrs: dict[str, Any]) -> str:
    url = attrs.get("url") or (attrs.get("data") or {}).get("url")
    return f"<{url}>" if url else ""


def _inlines(nodes: list[Node]) -> str:
    return "".join(_inline(node) for node in nodes)


def _inline(node: Node) -> str:
    kind = node.get("type")
    attrs = _attrs(node)
    if kind == "text":
        return _marked(str(node.get("text", "")), node.get("marks") or [])
    if kind == "hardBreak":
        return "\n"
    if kind == "mention":
        name = str(attrs.get("text") or "user")
        return name if name.startswith("@") else f"@{name}"
    if kind == "emoji":
        return str(attrs.get("text") or attrs.get("shortName") or "")
    if kind == "date":
        try:
            moment = datetime.fromtimestamp(int(attrs["timestamp"]) / 1000, tz=UTC)
        except (KeyError, TypeError, ValueError):
            return ""
        return moment.date().isoformat()
    if kind == "status":
        return f"[{attrs['text']}]" if attrs.get("text") else ""
    if kind == "inlineCard":
        return _card(attrs)
    if kind == "mediaInline":
        return _media(node)
    if kind == "placeholder":
        return ""
    if "text" in node:
        return str(node["text"])
    return _inlines(_children(node))


def _marked(text: str, marks: list[Node]) -> str:
    if not text:
        return ""
    kinds = {mark.get("type"): mark for mark in marks if isinstance(mark, dict)}
    if "code" in kinds:
        ticks = "``" if "`" in text else "`"
        text = f"{ticks}{text}{ticks}"
    # Emphasis markers must touch the text, so surrounding spaces stay outside them.
    core = text.strip()
    if not core:
        return text
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]
    for kind, wrap in (("strike", "~~"), ("em", "*"), ("strong", "**")):
        if kind in kinds:
            core = f"{wrap}{core}{wrap}"
    link = kinds.get("link")
    if link and _attrs(link).get("href"):
        core = f"[{core}]({_attrs(link)['href']})"
    return f"{lead}{core}{trail}"
