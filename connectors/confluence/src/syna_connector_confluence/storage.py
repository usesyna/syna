"""Confluence storage format to Markdown.

Pages are stored as XHTML extended with ``ac:`` (macros, links, images, tasks) and ``ri:``
(resource identifiers) elements. The conversion keeps what a reader needs: headings, lists,
tables, code, links, mentions and the text of panels and expandable sections. Presentation
(layouts, colours, alignment) is dropped. A macro that has no text version, such as a
diagram, becomes a short placeholder, and an element the converter does not know is rendered
through its children, so new markup degrades to plain text instead of disappearing.
"""

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser

_VOID = frozenset({"br", "hr", "img", "col", "input", "meta", "link"})
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCKS = frozenset(
    {
        "p",
        "div",
        "ul",
        "ol",
        "table",
        "pre",
        "blockquote",
        "hr",
        "ac:task-list",
        "ac:layout",
        "ac:layout-section",
        "ac:layout-cell",
        "ac:rich-text-body",
        "ac:adf-extension",
        "ac:adf-node",
        "ac:adf-content",
    }
    | _HEADINGS
)
_PANELS = {"info": "Info", "note": "Note", "tip": "Tip", "warning": "Warning", "panel": ""}
#: Macros that show other content of the site or the page itself: nothing to import.
_SILENT_MACROS = frozenset(
    {
        "toc",
        "children",
        "pagetree",
        "pagetreesearch",
        "recently-updated",
        "contentbylabel",
        "excerpt-include",
        "include",
        "livesearch",
        "navmap",
        "anchor",
        "profile",
        "tasks-report-macro",
        "create-from-template",
    }
)
_INLINE_MACROS = frozenset({"status", "jira", "anchor"})
_CODE_MACROS = frozenset({"code", "noformat"})
_ACCOUNT_ID = re.compile(r'ri:account-id="([^"]+)"')
_CDATA = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)
_SPACES = re.compile(r"\s+")
#: Runs of spaces, except the two that end a line (a Markdown line break).
_TIGHT = re.compile(r" {2,}(?!\n)")


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    children: list["_Node | str"] = field(default_factory=list)


class _Builder(HTMLParser):
    """A tolerant tree of the document: unclosed or stray tags never raise."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#document", {})
        self._open = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {name: value or "" for name, value in attrs})
        self._open[-1].children.append(node)
        if tag not in _VOID:
            self._open.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open[-1].children.append(_Node(tag, {name: value or "" for name, value in attrs}))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._open) - 1, 0, -1):
            if self._open[index].tag == tag:
                del self._open[index:]
                return

    def handle_data(self, data: str) -> None:
        self._open[-1].children.append(data)


def account_ids(storage: str) -> set[str]:
    """Accounts mentioned in a document, so the caller can look their names up."""
    return set(_ACCOUNT_ID.findall(storage or ""))


def storage_to_markdown(
    storage: str, *, site: str = "", names: Mapping[str, str] | None = None
) -> str:
    """Markdown of a storage format document.

    ``site`` (for example ``https://acme.atlassian.net``) turns relative links absolute and
    ``names`` maps account ids to display names, for mentions.
    """
    if not storage or not storage.strip():
        return ""
    # CDATA sections hold the text of code macros: escape them so the parser sees plain text.
    prepared = _CDATA.sub(lambda match: html.escape(match.group(1), quote=False), storage)
    builder = _Builder()
    builder.feed(prepared)
    builder.close()
    text = _Renderer(site.rstrip("/"), names or {}).flow(builder.root.children)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _plain(children: list[_Node | str]) -> str:
    """Text of a subtree, whitespace normalised, without markup."""
    parts = [
        child if isinstance(child, str) else _plain(child.children)
        for child in children
        if isinstance(child, str) or child.tag not in {"ac:parameter", "ac:placeholder"}
    ]
    return _SPACES.sub(" ", "".join(parts)).strip()


def _raw(children: list[_Node | str]) -> str:
    return "".join(child if isinstance(child, str) else _raw(child.children) for child in children)


def _child(node: _Node, *tags: str) -> _Node | None:
    return next(
        (child for child in node.children if isinstance(child, _Node) and child.tag in tags),
        None,
    )


def _fence(code: str, language: str = "") -> str:
    longest = max((len(run) for run in re.findall(r"`+", code)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{language}\n{code.strip(chr(10))}\n{ticks}"


def _quote(text: str) -> str:
    return "\n".join(f"> {line}".rstrip() for line in text.split("\n"))


def _wrap(mark: str, inner: str) -> str:
    """Emphasis marks hug the text: spaces at the edges stay outside."""
    core = inner.strip()
    if not core:
        return inner
    start = " " if inner[:1].isspace() else ""
    end = " " if inner[-1:].isspace() else ""
    return f"{start}{mark}{core}{mark}{end}"


class _Renderer:
    def __init__(self, site: str, names: Mapping[str, str]) -> None:
        self.site = site
        self.names = names

    # Blocks -------------------------------------------------------------------------------

    def flow(self, children: list[_Node | str], separator: str = "\n\n") -> str:
        """Blocks and loose text of a container, as Markdown paragraphs."""
        parts: list[str] = []
        run: list[str] = []

        def flush() -> None:
            text = _TIGHT.sub(" ", "".join(run)).strip()
            if text:
                parts.append(text)
            run.clear()

        for child in children:
            if isinstance(child, str):
                run.append(_SPACES.sub(" ", child))
            elif self._is_block(child):
                flush()
                block = self.block(child)
                if block.strip():
                    parts.append(block)
            else:
                run.append(self.inline(child))
        flush()
        return separator.join(parts)

    def _is_block(self, node: _Node) -> bool:
        if node.tag == "ac:structured-macro":
            return node.attrs.get("ac:name", "").lower() not in _INLINE_MACROS
        return node.tag in _BLOCKS

    def block(self, node: _Node) -> str:
        tag = node.tag
        if tag in _HEADINGS:
            return f"{'#' * int(tag[1])} {self._line(node.children)}".rstrip()
        if tag == "ul" or tag == "ol":
            return self._list(node)
        if tag == "table":
            return self._table(node)
        if tag == "pre":
            return _fence(_raw(node.children))
        if tag == "blockquote":
            return _quote(self.flow(node.children))
        if tag == "hr":
            return "---"
        if tag == "ac:task-list":
            return "\n".join(self._task(task) for task in node.children if isinstance(task, _Node))
        if tag == "ac:structured-macro":
            return self._macro(node)
        if tag == "ac:adf-extension":
            return self.flow(
                [
                    c
                    for c in node.children
                    if not (isinstance(c, _Node) and c.tag == "ac:adf-fallback")
                ]
            )
        if tag == "ac:adf-node":
            return self._adf_node(node)
        return self.flow(node.children)

    def _line(self, children: list[_Node | str]) -> str:
        return _SPACES.sub(" ", self.flow(children, separator=" ")).strip()

    def _list(self, node: _Node) -> str:
        ordered = node.tag == "ol"
        try:
            start = int(node.attrs.get("start", "1"))
        except ValueError:
            start = 1
        lines: list[str] = []
        items = [child for child in node.children if isinstance(child, _Node) and child.tag == "li"]
        for index, item in enumerate(items):
            marker = f"{start + index}. " if ordered else "- "
            body = self.flow(item.children, separator="\n").split("\n")
            lines.append(marker + body[0])
            lines.extend((" " * len(marker) + line) if line else line for line in body[1:])
        return "\n".join(lines)

    def _task(self, task: _Node) -> str:
        if task.tag != "ac:task":
            return ""
        status = _child(task, "ac:task-status")
        done = status is not None and _plain(status.children) == "complete"
        body = _child(task, "ac:task-body")
        text = self._line(body.children) if body else ""
        return f"- [{'x' if done else ' '}] {text}"

    def _table(self, node: _Node) -> str:
        rows: list[list[str]] = []
        header = False

        def collect(parent: _Node) -> None:
            nonlocal header
            for child in parent.children:
                if not isinstance(child, _Node):
                    continue
                if child.tag == "tr":
                    cells = [
                        c for c in child.children if isinstance(c, _Node) and c.tag in {"th", "td"}
                    ]
                    if not rows and cells and all(c.tag == "th" for c in cells):
                        header = True
                    rows.append([self._cell(cell) for cell in cells])
                elif child.tag in {"thead", "tbody", "tfoot"}:
                    collect(child)

        collect(node)
        rows = [row for row in rows if row]
        if not rows:
            return ""
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        head, body = (rows[0], rows[1:]) if header or len(rows) > 1 else (rows[0], [])
        lines = ["| " + " | ".join(head) + " |", "| " + " | ".join(["---"] * width) + " |"]
        lines.extend("| " + " | ".join(row) + " |" for row in body)
        return "\n".join(lines)

    def _cell(self, cell: _Node) -> str:
        return self._line(cell.children).replace("|", "\\|")

    def _adf_node(self, node: _Node) -> str:
        content = _child(node, "ac:adf-content")
        text = self.flow(content.children) if content else ""
        if node.attrs.get("type") == "panel" and text:
            label = ""
            for child in node.children:
                if isinstance(child, _Node) and child.attrs.get("key") == "panel-type":
                    label = _PANELS.get(_plain(child.children), "")
            return _quote(f"**{label}**\n\n{text}" if label else text)
        return text

    # Macros -------------------------------------------------------------------------------

    def _parameter(self, node: _Node, name: str) -> str:
        for child in node.children:
            if (
                isinstance(child, _Node)
                and child.tag == "ac:parameter"
                and child.attrs.get("ac:name") == name
            ):
                return _plain(child.children)
        return ""

    def _macro(self, node: _Node) -> str:
        name = node.attrs.get("ac:name", "").lower()
        rich = _child(node, "ac:rich-text-body")
        plain = _child(node, "ac:plain-text-body")
        body = self.flow(rich.children) if rich else ""
        if name in _CODE_MACROS:
            code = _raw(plain.children) if plain else ""
            return _fence(code, self._parameter(node, "language")) if code.strip() else ""
        if name in _PANELS:
            title = self._parameter(node, "title") or _PANELS[name]
            heading = f"**{title}**" if title else ""
            return (
                _quote("\n\n".join(part for part in (heading, body) if part))
                if (heading or body)
                else ""
            )
        if name == "expand":
            title = self._parameter(node, "title") or "Details"
            return f"**{title}**\n\n{body}" if body else f"**{title}**"
        if name == "quote":
            return _quote(body) if body else ""
        if name in _SILENT_MACROS:
            return ""
        if rich:
            return body
        if plain and _raw(plain.children).strip():
            return _fence(_raw(plain.children))
        return f"_[{name or 'unknown'} macro]_"

    # Inline -------------------------------------------------------------------------------

    def inline(self, node: _Node) -> str:
        tag = node.tag
        inner = lambda: self._inline_children(node)  # noqa: E731
        if tag in {"strong", "b"}:
            return _wrap("**", inner())
        if tag in {"em", "i"}:
            return _wrap("*", inner())
        if tag in {"s", "del", "strike"}:
            return _wrap("~~", inner())
        if tag == "code":
            text = _raw(node.children)
            return f"`{text.strip()}`" if text.strip() else ""
        if tag == "br":
            return "  \n"
        if tag == "a":
            return self._anchor(node)
        if tag == "time":
            return node.attrs.get("datetime", "") or inner()
        if tag == "ac:link":
            return self._link(node)
        if tag == "ac:image":
            return self._image(node)
        if tag == "ac:emoticon":
            return node.attrs.get("ac:emoji-fallback") or f":{node.attrs.get('ac:name', '')}:"
        if tag == "ac:structured-macro":
            return self._inline_macro(node)
        if tag in {"ac:parameter", "ac:placeholder", "ac:plain-text-body"} or tag.startswith("ri:"):
            return ""
        return inner()

    def _inline_children(self, node: _Node) -> str:
        return "".join(
            _SPACES.sub(" ", child) if isinstance(child, str) else self.inline(child)
            for child in node.children
        )

    def _inline_macro(self, node: _Node) -> str:
        name = node.attrs.get("ac:name", "").lower()
        if name == "status":
            title = self._parameter(node, "title")
            return f"[{title}]" if title else ""
        if name == "jira":
            key = self._parameter(node, "key")
            return f"Jira issue {key}" if key else ""
        return ""

    def _anchor(self, node: _Node) -> str:
        label = self._inline_children(node).strip()
        href = node.attrs.get("href", "").strip()
        if not href or href.startswith("#"):
            return label
        if href.startswith("/") and self.site:
            href = self.site + href
        return f"[{label or href}]({href})"

    def _link(self, node: _Node) -> str:
        body = _child(node, "ac:link-body", "ac:plain-text-link-body")
        label = _plain(body.children) if body else ""
        target = next(
            (c for c in node.children if isinstance(c, _Node) and c.tag.startswith("ri:")), None
        )
        if target is None:
            return label
        if target.tag == "ri:user":
            account = target.attrs.get("ri:account-id", "")
            return "@" + (self.names.get(account) or "someone")
        if target.tag == "ri:url":
            url = target.attrs.get("ri:value", "")
            return f"[{label or url}]({url})" if url else label
        if target.tag == "ri:attachment":
            return label or target.attrs.get("ri:filename", "")
        # A link to another page or blog post names its title only: the storage format has
        # no identifier to build an address from.
        return label or target.attrs.get("ri:content-title", "")

    def _image(self, node: _Node) -> str:
        alt = node.attrs.get("ac:alt", "")
        target = next(
            (c for c in node.children if isinstance(c, _Node) and c.tag.startswith("ri:")), None
        )
        if target is not None and target.tag == "ri:url":
            return f"![{alt}]({target.attrs.get('ri:value', '')})"
        name = target.attrs.get("ri:filename", "") if target is not None else ""
        return f"_[Image: {alt or name}]_" if (alt or name) else "_[Image]_"
