"""The Yjs document of a page and what the server derives from it.

Layout of a ``doc`` page
------------------------
The editor (BlockNote, through y-prosemirror) keeps the page in the XML
fragment named :data:`FRAGMENT` of the Yjs document. The frontend must bind the
editor to ``ydoc.getXmlFragment("document-store")``. Inside it every
ProseMirror node is an XML element named after its node type, with the node
attributes as XML attributes, and every run of text is an XML text whose
formatting attributes are the marks::

    blockGroup
      blockContainer {id}
        paragraph | heading | bulletListItem | codeBlock | ... {props}
          text ("Hello ", then "world" with {"bold": {}})
        blockGroup            (nested blocks, optional)
          blockContainer ...
      blockContainer {id}
        table
          tableRow > tableCell > tableParagraph > text

Nothing below depends on those names: the conversions walk the tree
generically, so node types this code has never seen keep their text and
survive a round trip.

Inline references
-----------------
Two inline nodes of the editor point out of the page. Both are *inline content
without content of their own* (in BlockNote: ``content: "none"``), so in the Yjs
document each is an XML element placed among the XML texts of a block, with
its one property as an XML attribute holding a UUID string::

    paragraph
      text ("See ")
      memoryCitation {itemId: "<memory item id>"}
      text (" and ")
      pageMention {pageId: "<page id>"}

``memoryCitation`` cites an item of the memory (a source, a fact, or the
mirror of a page). ``pageMention`` links to another page. In the ProseMirror
JSON snapshot they read ``{"type": "memoryCitation", "attrs": {"itemId": ...}}``
and ``{"type": "pageMention", "attrs": {"pageId": ...}}``. They carry only the
id, never a title or an excerpt: what a reader sees of the target is decided
when the page is read (``GET /pages/{id}/references``), so the document never
copies content to people who may not read it. They add nothing to the plain text.
The editor lets a person pick the target with ``GET /references/lookup``.

The server finds them again on every stored change (:func:`references`) and
keeps them in ``page_references``. An id that is not a UUID is ignored.

Living blocks
-------------
A region of a page that an automation rule keeps up to date
(``syna.automations``). It is a block of type ``livingBlock`` (content
``none``) whose nested blocks are what the rule generated::

    blockContainer {id}
      livingBlock {ruleId, updatedAt, sources, status, contentHash}
      blockGroup
        blockContainer {id}
          bulletListItem
            text ("The launch moved to May ")
            memoryCitation {itemId}
        ...

All attributes are strings: ``ruleId`` is the rule that owns the block,
``updatedAt`` the ISO 8601 time of the last change of its content,
``sources`` a JSON array of the memory item ids it cites, ``status`` is
``pending`` (not generated yet), ``ready`` or ``empty`` (nothing found: the
nested block says so) and ``contentHash`` identifies the generated content, so
an unchanged result is not written again. In ProseMirror JSON the block reads
``{"type": "livingBlock", "attrs": {"ruleId": ..., ...}}`` followed by the
``blockGroup`` of its content.

The rule rewrites only the nested blocks and the attributes of its own block,
as one change that connected editors receive; the rest of the page is never
touched. People may edit the nested blocks, which the next refresh replaces.
Detaching replaces the block by its nested blocks, which become ordinary
content. A ``livingBlock`` without a rule that owns it is ignored.

Other kinds of page (whiteboards, databases) lay out their document on their
own; the server stores and synchronizes it without interpreting it.
"""

import math
import uuid
from typing import Any

from pycrdt import Doc, XmlElement, XmlFragment, XmlText

FRAGMENT = "document-store"

# Inline nodes that point out of the page, and the attribute that holds the target id.
MEMORY_CITATION = "memoryCitation"
CITATION_ATTRIBUTE = "itemId"
PAGE_MENTION = "pageMention"
MENTION_ATTRIBUTE = "pageId"

# Attributes that hold text a reader sees, on nodes without text content (media blocks).
_TEXT_ATTRIBUTES = ("caption",)
_LINE_BREAK = "hardBreak"
# What BlockNote writes on a plain paragraph: writing the same keeps an editor
# that opens the page from "correcting" the document.
_PARAGRAPH_ATTRIBUTES = {
    "backgroundColor": "default",
    "textColor": "default",
    "textAlignment": "left",
}

type Json = dict[str, Any]
type _Node = XmlElement | XmlFragment | XmlText


def load(state: bytes | None) -> Doc:
    doc: Doc = Doc()
    if state:
        doc.apply_update(state)
    return doc


def _fragment(doc: Doc) -> XmlFragment:
    return doc.get(FRAGMENT, type=XmlFragment)


# --- Plain text -------------------------------------------------------------


def derive(doc: Doc) -> tuple[str, Json | None]:
    """The plain text and the ProseMirror JSON of a doc page, for indexing and export.

    A document nested too deeply to walk yields nothing: its state is still stored.
    """
    try:
        return plain_text(doc), to_json(doc)
    except RecursionError:
        return "", None


def plain_text(doc: Doc) -> str:
    """The text of the page, one line per block, in document order."""
    return "\n".join(_lines(_fragment(doc)))


def _lines(node: _Node) -> list[str]:
    if isinstance(node, XmlText):
        return [_text(node)]
    children = list(node.children)
    if any(isinstance(child, XmlText) for child in children):
        # A block of inline content: its text and inline nodes read as one line.
        line = "".join(_inline(child) for child in children)
        return [line] if line.strip() else []
    lines = [line for child in children for line in _lines(child) if line.strip()]
    if isinstance(node, XmlElement):
        for name in _TEXT_ATTRIBUTES:
            value = node.attributes.get(name)
            if isinstance(value, str) and value.strip():
                lines.append(_clean(value))
    return lines


def _inline(node: _Node) -> str:
    if isinstance(node, XmlText):
        return _text(node)
    if isinstance(node, XmlElement) and node.tag == _LINE_BREAK:
        return "\n"
    return " ".join(_lines(node))


def _text(node: XmlText) -> str:
    return "".join(_clean(chunk) for chunk, _ in node.diff() if isinstance(chunk, str))


def _clean(value: Any) -> Any:
    """Make a value from the document storable as PostgreSQL text and JSON.

    A document is written by clients: it may hold what JSON cannot (NUL
    characters, NaN, bytes), and that must never keep a page from being stored.
    Yjs numbers arrive as floats: ``2.0`` is kept readable as ``2``.
    """
    if isinstance(value, str):
        return value.replace("\x00", "")
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return int(value) if value.is_integer() else value
    if isinstance(value, dict):
        return {str(_clean(key)): _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return None


# --- ProseMirror JSON -------------------------------------------------------


def to_json(doc: Doc) -> Json:
    """The page as a ProseMirror JSON document."""
    return {"type": "doc", "content": _content(_fragment(doc))}


def _content(node: XmlElement | XmlFragment) -> list[Json]:
    content: list[Json] = []
    for child in node.children:
        if isinstance(child, XmlText):
            content.extend(_text_nodes(child))
        elif isinstance(child, XmlElement):
            content.append(_element(child))
    return content


def _element(node: XmlElement) -> Json:
    result: Json = {"type": _clean(node.tag)}
    attrs = {_clean(key): _clean(value) for key, value in node.attributes}
    attrs = {key: value for key, value in sorted(attrs.items()) if value is not None}
    if attrs:
        result["attrs"] = attrs
    content = _content(node)
    if content:
        result["content"] = content
    return result


def _text_nodes(node: XmlText) -> list[Json]:
    nodes: list[Json] = []
    for chunk, formatting in node.diff():
        if not isinstance(chunk, str):
            continue
        text: Json = {"type": "text", "text": _clean(chunk)}
        if formatting:
            text["marks"] = [
                {"type": mark, "attrs": attrs} if attrs else {"type": mark}
                for mark, attrs in sorted(_clean(formatting).items())
            ]
        nodes.append(text)
    return nodes


def references(snapshot: Json | None) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """The ids of the memory items cited and of the pages mentioned in a JSON snapshot."""
    items: set[uuid.UUID] = set()
    pages: set[uuid.UUID] = set()
    targets = {
        MEMORY_CITATION: (CITATION_ATTRIBUTE, items),
        PAGE_MENTION: (MENTION_ATTRIBUTE, pages),
    }
    pending: list[Any] = [snapshot]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        pending.extend(node.get("content") or [])
        target = targets.get(node.get("type"))
        if target is None:
            continue
        attribute, ids = target
        value = (node.get("attrs") or {}).get(attribute)
        try:
            ids.add(uuid.UUID(value))
        except (ValueError, TypeError, AttributeError):
            continue
    return items, pages


def from_text(text: str) -> Json:
    """A ProseMirror JSON document with one paragraph block per line of ``text``."""
    blocks = []
    for line in text.splitlines():
        paragraph: Json = {"type": "paragraph", "attrs": dict(_PARAGRAPH_ATTRIBUTES)}
        if line:
            paragraph["content"] = [{"type": "text", "text": line}]
        blocks.append(
            {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": [paragraph]}
        )
    return {"type": "doc", "content": [{"type": "blockGroup", "content": blocks}]}


def replace_content(doc: Doc, content: Json) -> None:
    """Make the page equal to a ProseMirror JSON document, as one change.

    The change is an ordinary edit: connected editors receive it and converge.
    """
    fragment = _fragment(doc)
    with doc.transaction():
        del fragment.children[:]
        _append(fragment, content.get("content", []))


def node_json(node: XmlElement) -> Json:
    """One element of the document as ProseMirror JSON."""
    return _element(node)


def append_nodes(parent: XmlElement | XmlFragment, nodes: list[Json]) -> None:
    """Append ProseMirror JSON nodes to an element of the document; call inside a transaction."""
    _append(parent, nodes)


def _append(parent: XmlElement | XmlFragment, nodes: list[Json]) -> None:
    text: XmlText | None = None
    for node in nodes:
        if node["type"] == "text":
            # Consecutive text nodes are the formatted runs of a single XML text.
            if text is None:
                text = parent.children.append(XmlText())
            marks = {mark["type"]: mark.get("attrs", {}) for mark in node.get("marks", [])}
            text.insert(len(text), node["text"], marks)
            continue
        text = None
        element = parent.children.append(XmlElement(node["type"]))
        for key, value in node.get("attrs", {}).items():
            element.attributes[key] = value
        _append(element, node.get("content", []))
