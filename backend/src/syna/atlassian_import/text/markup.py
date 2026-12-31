"""A tolerant tree of storage format and of the HTML of old versions.

Confluence should write well formed XHTML and often did not: sites that went through ten years
of upgrades hold unclosed tags, stray ends and CDATA cut in two. Nothing here raises, and text
outside of a tag that can be read is text. The tree is what the wiki markup is read into too
(``wiki``), so one converter serves both.
"""

import html
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import chain

from syna.atlassian_import.text.macros import hides, known

# Deeper than any page a person wrote: what comes below hangs from the last level, so that a
# page of unclosed tags does not end the stack of who walks the tree.
MAX_DEPTH = 90
# The characters of one text that are read: what Syna takes for a page of plain text too, and six
# times the largest real page there was to look at.
MAX_LENGTH = 1_000_000

_CDATA = r"<!\[CDATA\[(?P<cdata>.*?)"
_TOKEN = re.compile(
    r"<!--.*?(?:-->|\Z)"
    rf"|{_CDATA}\]\]>"
    # Nothing taken is given back: a tag that never ends would be tried at every length.
    r"|<(?P<close>/?)(?P<tag>[a-zA-Z][\w:.-]*+)"
    r"(?P<attrs>(?:[^<>\"']|\"[^\"<]*\"|'[^'<]*')*+)>"
    r"|<[!?][^<>]*>"
    r"|(?P<text>[^<]+|<)",
    re.DOTALL,
)
# After the last "]]>" of a text: a section still open there was cut.
_CUT = re.compile(
    _TOKEN.pattern.replace(rf"{_CDATA}\]\]>", rf"{_CDATA}(?:(?=</ac:plain-text-)|\Z)"), re.DOTALL
)
_ATTRIBUTE = re.compile(r"([^\s=/\"'<>]+)(?:\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+)))?")
# The names of the macros of a text, without reading it.
_NAMED = re.compile(
    r"""ac:name\s*=\s*+["']?\s*([\w-]+)|extension-key["'\s]*>\s*([^<\s]+)|\{([a-zA-Z][\w-]*)"""
)
_ENTITY = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[a-zA-Z][a-zA-Z0-9]{1,31});")
# What a page may not hold: the database refuses NUL, the editor the others.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

_VOID = frozenset(
    {"br", "hr", "img", "col", "input", "meta", "link", "wbr", "area", "base", "basefont"}
    | {"source", "track", "param"}
)
# Their text is not for readers.
_RAW = frozenset({"script", "style"})
_MACROS = frozenset({"ac:structured-macro", "ac:macro"})
_CELLS = frozenset({"td", "th"})
_SECTIONS = frozenset({"thead", "tbody", "tfoot"})
# An end tag of the text never closes what is around one of these.
_BOUNDARY = _CELLS | {
    "table",
    "ac:rich-text-body",
    "ac:layout-cell",
    "ac:task-body",
    "ac:link-body",
    "ac:link",
    "ac:adf-content",
    "ac:structured-macro",
    "ac:macro",
    "ac:parameter",
}
# What an element left open is closed by, and up to where to look for it.
_IMPLIED: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "li": (frozenset({"li"}), _BOUNDARY | {"ul", "ol"}),
    "dt": (frozenset({"dt", "dd"}), _BOUNDARY | {"dl"}),
    "dd": (frozenset({"dt", "dd"}), _BOUNDARY | {"dl"}),
    "td": (_CELLS, _BOUNDARY - _CELLS | {"tr"}),
    "th": (_CELLS, _BOUNDARY - _CELLS | {"tr"}),
    "tr": (frozenset({"tr"}), _BOUNDARY - _CELLS),
    **dict.fromkeys(_SECTIONS, (_SECTIONS, _BOUNDARY - _CELLS)),
}


# Two elements that say the same are still two: comparing them would walk both trees.
@dataclass(slots=True, eq=False)
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list["Node | str"] = field(default_factory=list)
    # Where the content of the element is in the source.
    start: int = 0
    end: int = 0

    def get(self, name: str, default: str = "") -> str:
        return self.attrs.get(name, default)

    def child(self, *tags: str) -> "Node | None":
        return next((node for node in self.nodes() if node.tag in tags), None)

    def nodes(self) -> Iterator["Node"]:
        return (child for child in self.children if isinstance(child, Node))

    def walk(self) -> Iterator["Node"]:
        """The element and every one inside it, in order."""
        pending = [self]
        while pending:
            node = pending.pop()
            yield node
            pending.extend(child for child in reversed(node.children) if isinstance(child, Node))

    def text(self) -> str:
        """All the text inside, as written."""
        parts: list[str] = []
        pending: list[Node | str] = [self]
        while pending:
            node = pending.pop()
            if isinstance(node, str):
                parts.append(node)
            else:
                pending.extend(reversed(node.children))
        return "".join(parts)


def clean(text: str) -> str:
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def unescape(text: str) -> str:
    """Entities as characters. Only whole ones: "&copy" without its semicolon was typed so."""
    if "&" not in text:
        return text
    return _ENTITY.sub(lambda match: html.unescape(match[0]), text)


def parse(source: str) -> Node:
    """The tree of a text already :func:`clean`. What only some could read is not in it: such
    macros are there without their body, at any depth and also when their end is missing.
    Past :data:`MAX_LENGTH` nothing is read, nor past the first such macro of a longer text: how
    far its body goes may depend on what comes after."""
    whole_text = len(source) <= MAX_LENGTH
    if not whole_text:
        source = source[:MAX_LENGTH]
        if source.rfind("<") > source.rfind(">"):
            source = source[: source.rfind("<")]
    root = Node("#document", end=len(source))
    opened = [root]
    # Elements too deep to open, by tag: their ends close nothing.
    skipped: dict[str, int] = {}
    raw: str | None = None
    # Macros open since the one whose body nobody may read here, itself included.
    hidden = 0
    whole = source.rfind("]]>") + 3 if "]]>" in source else 0
    for token in chain(_TOKEN.finditer(source, 0, whole), _CUT.finditer(source, whole)):
        tag = token["tag"]
        if raw is not None:
            if tag and token["close"] and tag.lower() == raw:
                raw = None
            continue
        if hidden:
            tag = (tag or "").lower()
            alone = tag and token["attrs"].rstrip().endswith("/")
            if tag in _MACROS:
                hidden += -1 if token["close"] else 0 if alone else 1
            elif tag in _RAW and not token["close"] and not alone:
                raw = tag
            continue
        if tag is None:
            text = token["cdata"]
            if text is None and token["text"] is not None:
                text = unescape(token["text"])
            if text:
                _add_text(opened[-1], text)
            if not whole_text and token["cdata"] is not None and token.start() >= whole:
                # Its end is past the cut, and only what looks like one is here.
                break
            continue
        tag = tag.lower()
        if token["close"]:
            if skipped.get(tag):
                skipped[tag] -= 1
            else:
                _close(opened, tag, token.start())
            continue
        attrs = token["attrs"]
        alone = attrs.rstrip().endswith("/")
        if tag in _IMPLIED:
            _close_implied(opened, *_IMPLIED[tag], token.start())
        elif tag == "p" and opened[-1].tag == "p":
            _pop(opened, len(opened) - 1, token.start())
        node = Node(
            tag,
            {
                match[1].lower(): unescape(match[2] or match[3] or match[4] or "")
                for match in _ATTRIBUTE.finditer(attrs)
            }
            if attrs
            else {},
            start=token.end(),
            end=token.end(),
        )
        opened[-1].children.append(node)
        if tag in _VOID or alone:
            continue
        if tag in _RAW:
            raw = tag
        elif tag in _MACROS and hides(node.get("ac:name")):
            hidden = 1
            if not whole_text:
                break
        elif len(opened) < MAX_DEPTH:
            opened.append(node)
        else:
            skipped[tag] = skipped.get(tag, 0) + 1
    _pop(opened, 1, len(source))
    if not whole_text:
        # A text of its own in this one may be cut too, and nothing in it says so.
        leave_out(root.children)
    return root


def unseen_in(source: str) -> list[str]:
    """The macros a text names whose body is not for everybody, or for nobody who reads."""
    names = (
        match[match.lastindex or 0].lower()
        for written in (source, unescape(source))
        for match in _NAMED.finditer(written)
    )
    return [name for name in dict.fromkeys(names) if hides(name) or _how(name) == "hidden"]


def _how(name: str) -> str:
    macro = known(name)
    return macro.how if macro is not None else ""


def leave_out(children: list[Node | str]) -> list[tuple[str, dict[str, str], list[str]]]:
    """Takes away what a tree still holds and a page does not show: comments, and the macros that
    hold a text of its own, still as it was written, where that names one that hides. Returns
    what was lost: the code and the detail, and the macros met."""
    lost: list[tuple[str, dict[str, str], list[str]]] = []
    for child in children:
        for node in child.walk() if isinstance(child, Node) else ():
            if node.tag not in _MACROS or not node.children:
                continue
            name = node.get("ac:name").strip().lower()
            if _how(name) == "hidden":
                node.children = []
                lost.append(("macro.missing", {"macro": name[:80]}, []))
            elif _how(name) in ("html", "wiki") and (unseen := unseen_in(node.text())):
                node.children = []
                lost.append(("text.hidden", {}, unseen))
    return lost


def _add_text(node: Node, text: str) -> None:
    if node.children and isinstance(node.children[-1], str):
        node.children[-1] += text
    else:
        node.children.append(text)


def _pop(opened: list[Node], index: int, at: int) -> None:
    for node in opened[index:]:
        node.end = at
    del opened[index:]


def _close(opened: list[Node], tag: str, at: int) -> None:
    extended = tag.startswith("ac:")
    table = tag in _CELLS or tag in _SECTIONS or tag in ("table", "tr")
    for index in range(len(opened) - 1, 0, -1):
        here = opened[index].tag
        if here == tag:
            _pop(opened, index, at)
            return
        # An end of a macro or a layout closes what was left open inside. An end of a table
        # closes its own cells; ``</td>`` does not close the cell its table is in.
        if (
            here in _BOUNDARY
            and not extended
            and not (table and (here in _CELLS or (here == "table" and tag == "table")))
        ):
            return


def _close_implied(opened: list[Node], tags: frozenset[str], stop: frozenset[str], at: int) -> None:
    for index in range(len(opened) - 1, 0, -1):
        here = opened[index].tag
        if here in tags:
            _pop(opened, index, at)
            return
        if here in stop:
            return
