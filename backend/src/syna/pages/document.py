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

``userMention {userId: "<user id>"}`` mentions a person, with the same shape
(``{"type": "userMention", "attrs": {"userId": ...}}`` in the snapshot): only
the id, and nothing in the plain text. For a person who has not joined yet it is the id of
their invitation, also once they have (``syna.workspaces.invited_mentions``). Comments use the
same three shapes.

``dateMention {date: "2026-12-24T09:00+01:00", remind: "<user id>"}`` is a day or a moment
with its time zone, and who is reminded of it (``syna.pages.dates``). It reads as its day and
hour in the plain text.

Comment anchors
---------------
A comment thread anchored to a passage (``syna.comments``) marks that passage
with the formatting attribute ``commentAnchor`` on its text runs, holding the
thread id as a string::

    paragraph
      text ("Due ", then "Friday" with {"commentAnchor": {"threadId": "<thread id>"}})

In the snapshot it reads as a mark: ``{"type": "text", "text": "Friday",
"marks": [{"type": "commentAnchor", "attrs": {"threadId": ...}}]}``. Threads can
overlap: a mark that does not exclude itself is stored by y-prosemirror under
the key ``commentAnchor--<hash>``, one per thread, and is read the same way
(:func:`is_comment_anchor`). The suffix is the 8 base64
characters y-prosemirror derives from the mark (:func:`anchor_key`): it removes a suffix of that
shape to find the mark, and a key that is neither that nor the plain name is an unknown mark
that makes it drop the text holding it. The mark carries no comment text, adds
nothing to the plain text and so never reaches the memory mirror; public share
links strip it. When it disappears from the document the thread stays, shown
as detached with the passage quoted when it was created.

Someone who may only view a page cannot write the mark (the server drops their document
edits): the server writes it for them, and nothing else (:func:`anchor_passage`). A passage
is a block, by the ``id`` of its ``blockContainer``, and a range of the text of that block
in UTF-16 code units, the unit of a browser string, where an inline node counts for the
text it reads as in the plain text (a line break one unit, a mention none).

Attachments
-----------
A media block (``image``, ``file``, ``video``, ``audio``) that shows an
attachment of ``syna.storage`` has the attachment's download path in its
``url`` attribute: ``/api/v1/attachments/<attachment id>/content``, relative or
prefixed with the public base URL. The server finds them in any attribute string
(:func:`attachment_ids`) and keeps them in ``page_references`` as targets of kind
``attachment``: what tells which pages use a file.

Living blocks
-------------
A region of a page that an automation rule keeps up to date
(``syna.automations``). It is a block of type ``livingBlock`` (content
``none``) whose nested blocks are what the rule generated::

    blockContainer {id}
      livingBlock {ruleId, updatedAt, sources, status, state, contentHash}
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
nested block says so). ``state`` is what clients translate (the nested text is
for clients that only read text): ``preparing`` (waiting for its first
refresh), ``pending`` (emptied, waiting for a refresh), ``ready``, ``empty`` or
``failed`` (the last refresh failed; what is shown is from before).
``contentHash`` identifies the generated content, so an unchanged result is not
written again. In ProseMirror JSON the block reads
``{"type": "livingBlock", "attrs": {"ruleId": ..., ...}}`` followed by the
``blockGroup`` of its content.

The rule rewrites only the nested blocks and the attributes of its own block,
as one change that connected editors receive; the rest of the page is never
touched. The nested blocks are ordinary ones, laid out in the shape of the answer
(``syna.automations.shapes``: bullets, headings, callouts, a table, to-dos, columns).
People may edit the nested blocks, which the next refresh replaces.
Detaching replaces the block by its nested blocks, which become ordinary
content. A ``livingBlock`` without a rule that owns it is ignored.

Embedded whiteboards
--------------------
A whiteboard (``syna.whiteboards``) shown in a page is a block of type
``whiteboard`` (content ``none``) whose one attribute ``whiteboardId`` holds
the id of the whiteboard as a string::

    blockContainer {id}
      whiteboard {whiteboardId: "<whiteboard id>"}

In ProseMirror JSON it reads ``{"type": "whiteboard", "attrs": {"whiteboardId":
...}}``. Like the inline references it carries only the id: the whiteboard is
never copied into the page, adds nothing to the plain text, and what a reader
sees of it (title, level, preview) is decided when the page is read
(``GET /pages/{id}/references``, ``GET /whiteboards/{id}/preview``). The server
keeps it in ``page_references`` as a target of kind ``whiteboard``.

Embedded databases
------------------
A database shown in a page (an inline database, or a view of one kept
elsewhere) is a block of type ``databaseView`` (content ``none``) with the id
of the database page in ``databaseId`` and, optionally, one of its saved views
in ``viewId`` (missing, deleted or of another database: the first view). The view
can also be the block's own: a view of the database that belongs to the page
(``syna.databases.views``), hidden from the database's own views::

    blockContainer {id}
      databaseView {databaseId: "<database page id>", viewId: "<view id>"}

In ProseMirror JSON: ``{"type": "databaseView", "attrs": {"databaseId": ...,
"viewId": ...}}``. A database is a page, so the block is a reference of kind
``page`` to it, resolved like a page mention. Its rows are never copied into
the page: the editor reads them through the database query endpoints, which
filter them for the reader, and they add nothing to the plain text. An inline
database is a database page created under the page that shows it.

Synced blocks
-------------
A block kept once and shown on several pages (``syna.synced_blocks``) is a block of
type ``syncedBlock`` (content ``none``) whose one attribute ``syncedBlockId`` holds
the id of the synced block as a string::

    blockContainer {id}
      syncedBlock {syncedBlockId: "<synced block id>"}

In ProseMirror JSON: ``{"type": "syncedBlock", "attrs": {"syncedBlockId": ...}}``.
Like an embedded whiteboard it carries only the id: the content of the synced block
is never copied into the page, adds nothing to the plain text, the memory mirror,
the search index or the exports, and what a reader sees of it is decided when it is
read, from the page it was made on (its original). A public link leaves it out; a
public site shows a placeholder. The server keeps it in ``page_references`` as a
target of kind ``synced_block``: what tells on which pages a synced block is shown.

Child pages
-----------
A block that lists the sub-pages and sub-whiteboards of the page in its body is a block of
type ``childPages`` (content ``none``) with no attribute at all::

    blockContainer {id}
      childPages

In ProseMirror JSON: ``{"type": "childPages"}``. It stores no title and no id: the
children are read when the page is shown, with the access of the reader, so what a reader
cannot open is not listed and not counted. It is layout only: it adds nothing to the plain
text, the memory mirror, the references and the exports, and a public link shows in its
place only the sub-pages the link serves.

Blocks of the web and of the page
---------------------------------
Blocks without content, whose attributes are plain values: ``tableOfContents`` and
``breadcrumb`` (none: they are drawn from the page around them), ``math {expression}``
(LaTeX), ``embed {url, height}`` (a page of a known service, shown in a frame) and
``bookmark {url, title, description, site}`` (a card with what the page said of itself when
it was added). A public link shows them all but the breadcrumb.

Filter of the databases
-----------------------
``databaseFilter {dates, person}`` (content ``none``) is one filter for every database view in
the page: ``dates`` is a period as the filters of a view name it (``this_month``,
``past_30_days``) or two days (``2026-01-01..2026-01-31``), ``person`` a user id or ``me``;
either may be empty. The page adds it to what each view asks, on the first date and person
property of its database, so it only ever narrows what the reader may read. It is not shown
on a public link. A page with one, laid out in columns, is a dashboard.

Columns
-------
A page can be laid out in columns (the editor's ``@blocknote/xl-multi-column``).
A ``columnList`` sits among the blocks of a ``blockGroup`` and holds two or more
``column`` elements, each holding ordinary blocks; ``width`` is the share of
the row a column takes (a number, 1 by default)::

    blockGroup
      blockContainer {id} ...
      columnList {id}
        column {id, width: 1.4}
          blockContainer {id} ...
        column {id, width: 0.6}
          blockContainer {id} ...

Columns are layout only: every reader of the document sees the blocks inside
them exactly as at the top level, in reading order (the first column top to
bottom, then the next). Readers walk the document with :func:`nodes` (the JSON
snapshot) and :func:`block_containers` (the Yjs document), which go through
columns like through any other element.

Other kinds of page (whiteboards, databases) lay out their document on their
own; the server stores and synchronizes it without interpreting it.
"""

import base64
import hashlib
import math
import re
import uuid
from collections.abc import Iterator, Mapping
from typing import Any

from pycrdt import Doc, XmlElement, XmlFragment, XmlText

FRAGMENT = "document-store"

# Inline nodes that point out of the page, and the attribute that holds the target id.
MEMORY_CITATION = "memoryCitation"
CITATION_ATTRIBUTE = "itemId"
PAGE_MENTION = "pageMention"
MENTION_ATTRIBUTE = "pageId"
USER_MENTION = "userMention"
USER_ATTRIBUTE = "userId"
# A date in the text, with the person it reminds (see ``syna.pages.dates``).
DATE_MENTION = "dateMention"
# A button in the page: ``{label, url}``. Besides a web address it may open a new row
# (``syna://database/<id>/new``, or ``/new/<template id>`` to start from a template) or run a rule (``syna://automation/<id>``).
BUTTON = "button"
_ROW_BUTTON = re.compile(r"syna://database/([0-9a-fA-F-]{36})/new(?:/([0-9a-fA-F-]{36}))?")
# The block that shows a whiteboard (see "Embedded whiteboards").
WHITEBOARD_BLOCK = "whiteboard"
WHITEBOARD_ATTRIBUTE = "whiteboardId"
# The block that shows a database (see "Embedded databases").
HTML_PAGE_BLOCK = "htmlPage"
HTML_PAGE_ATTRIBUTE = "htmlPageId"
HTML_HEIGHT_ATTRIBUTE = "height"

DATABASE_VIEW_BLOCK = "databaseView"
DATABASE_ATTRIBUTE = "databaseId"
VIEW_ATTRIBUTE = "viewId"
# The block that shows a synced block (see "Synced blocks").
SYNCED_BLOCK = "syncedBlock"
SYNCED_BLOCK_ATTRIBUTE = "syncedBlockId"
# The block that lists the sub-pages of the page (see "Child pages").
CHILD_PAGES_BLOCK = "childPages"
# The layout blocks of columns (see "Columns").
COLUMN_LIST = "columnList"
COLUMN = "column"
COLUMN_WIDTH_ATTRIBUTE = "width"
# The mark of a passage a comment thread is anchored to (see "Comment anchors").
COMMENT_ANCHOR = "commentAnchor"
ANCHOR_ATTRIBUTE = "threadId"
# The download path of an attachment in the attributes of a media block (see "Attachments").
ATTACHMENT_URL = re.compile(r"/api/v1/attachments/([0-9a-fA-F-]{36})/content")

# Attributes that hold text a reader sees, on nodes without text content (media blocks).
_TEXT_ATTRIBUTES = ("title", "label", "caption")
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


def button_database(node: Json) -> uuid.UUID | None:
    """The database a button of the page adds a row to."""
    if node.get("type") != BUTTON:
        return None
    match = _ROW_BUTTON.fullmatch(str((node.get("attrs") or {}).get("url") or ""))
    try:
        return uuid.UUID(match[1]) if match else None
    except ValueError:
        return None


def button_copy(node: Json, ids: Mapping[str, str]) -> Json | None:
    """A button that adds a row, adding it to the copies in ``ids`` of its database and row
    template; None when either has no copy."""
    attrs = node.get("attrs") or {}
    match = _ROW_BUTTON.fullmatch(str(attrs.get("url") or ""))
    if match is None:
        return node
    database, template = (item and ids.get(item.lower()) for item in match.groups())
    if database is None or (match[2] and template is None):
        return None
    url = f"syna://database/{database}/new" + (f"/{template}" if template else "")
    return {**node, "attrs": {**attrs, "url": url}}


def is_comment_anchor(mark_type: Any) -> bool:
    """Whether a mark of the snapshot is a comment anchor (see "Comment anchors")."""
    return isinstance(mark_type, str) and (
        mark_type == COMMENT_ANCHOR or mark_type.startswith(f"{COMMENT_ANCHOR}--")
    )


def _varuint(number: int) -> bytes:
    out = bytearray()
    while number > 0x7F:
        out.append(0x80 | (number & 0x7F))
        number >>= 7
    out.append(number)
    return bytes(out)


def _varstring(text: str) -> bytes:
    raw = text.encode()
    return _varuint(len(raw)) + raw


def anchor_key(thread_id: str) -> str:
    """The key y-prosemirror stores the anchor of a thread under, as the editor writes it.

    ``commentAnchor--`` and the 8 characters y-prosemirror derives from the mark's JSON
    (``hashOfJSON``: SHA-256 of the lib0 encoding of ``{type, attrs}``, folded to 6 bytes,
    in base64). The editor takes a key for a mark only when it is the plain name or ends in
    ``--`` and 8 base64 characters; with any other suffix the mark is unknown to it and it
    drops the text that holds it.
    """
    encoded = (
        bytes([118])
        + _varuint(2)
        + _varstring("type")
        + bytes([119])
        + _varstring(COMMENT_ANCHOR)
        + _varstring("attrs")
        + bytes([118])
        + _varuint(1)
        + _varstring(ANCHOR_ATTRIBUTE)
        + bytes([119])
        + _varstring(thread_id)
    )
    digest = bytearray(hashlib.sha256(encoded).digest())
    for index in range(6, len(digest)):
        digest[index % 6] ^= digest[index]
    return f"{COMMENT_ANCHOR}--{base64.b64encode(bytes(digest[:6])).decode()}"


class AnchorError(ValueError):
    """The passage is not where it was said to be: the block is gone, or its text is not."""


def _is_anchored(node: XmlText, thread_id: str) -> bool:
    for _, attributes in node.diff():
        for key, value in (attributes or {}).items():
            if (
                is_comment_anchor(key)
                and isinstance(value, dict)
                and value.get(ANCHOR_ATTRIBUTE) == thread_id
            ):
                return True
    return False


_VALID_ANCHOR_KEY = re.compile(rf"{COMMENT_ANCHOR}--[a-zA-Z0-9+/=]{{8}}")


def _xml_texts(root: XmlElement | XmlFragment) -> Iterator[XmlText]:
    """Every text of the document, found without recursion (a page may nest very deep)."""
    pending: list[XmlElement | XmlFragment] = [root]
    while pending:
        node = pending.pop()
        children = list(node.children)
        for child in children:
            if isinstance(child, XmlText):
                yield child
        pending.extend(child for child in reversed(children) if isinstance(child, XmlElement))


def repair_anchor_keys(doc: Doc) -> bool:
    """Rewrite anchors stored under a key the editor cannot read (see :func:`anchor_key`).

    An earlier server wrote ``commentAnchor--`` followed by 16 hexadecimal digits, which
    y-prosemirror does not take for the mark and so empties the text that holds it. Each
    such anchor moves to its proper key, with the same thread. Returns whether the
    document changed.
    """
    changed = False
    for node in _xml_texts(_fragment(doc)):
        position = 0
        repairs: list[tuple[int, int, str, str, Any]] = []
        for chunk, attributes in node.diff():
            length = len(chunk.encode()) if isinstance(chunk, str) else 1
            for key, value in (attributes or {}).items():
                if (
                    isinstance(key, str)
                    and key.startswith(f"{COMMENT_ANCHOR}--")
                    and not _VALID_ANCHOR_KEY.fullmatch(key)
                    and isinstance(value, dict)
                    and isinstance(value.get(ANCHOR_ATTRIBUTE), str)
                ):
                    thread_id = value[ANCHOR_ATTRIBUTE].lower()
                    repairs.append((position, position + length, key, anchor_key(thread_id), value))
            position += length
        if repairs:
            with doc.transaction():
                for start, end, old, new, value in repairs:
                    node.format(start, end, {old: None, new: value})
            changed = True
    return changed


def _find_block(node: XmlElement | XmlFragment, block_id: str) -> XmlElement | None:
    for child in node.children:
        if not isinstance(child, XmlElement):
            continue
        if child.tag == "blockContainer" and child.attributes.get("id") == block_id:
            return child
        found = _find_block(child, block_id)
        if found is not None:
            return found
    return None


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _slice(text: str, start: int, end: int) -> str:
    """The part of ``text`` between two UTF-16 positions; a position inside a surrogate
    pair is not a position."""
    units = text.encode("utf-16-le")
    try:
        return units[2 * start : 2 * end].decode("utf-16-le")
    except UnicodeDecodeError:
        raise AnchorError("The range starts or ends inside a character") from None


def anchor_passage(
    doc: Doc, thread_id: str, block_id: str, start: int, end: int, quote: str
) -> bool:
    """Mark a passage of a doc page with the anchor of a comment thread, changing nothing else.

    ``start`` and ``end`` are positions in the text of the block (see "Comment anchors");
    the text between them must be ``quote``, the passage as the thread was opened on it.
    Returns whether the document changed: it does not when the thread is already
    anchored, unless an anchor of the page had to be rewritten
    (:func:`repair_anchor_keys`). Raises :class:`AnchorError` when the passage is not there.
    """
    thread_id = thread_id.lower()
    repaired = repair_anchor_keys(doc)
    block = _find_block(_fragment(doc), block_id)
    content = None
    if block is not None:
        content = next(
            (
                child
                for child in block.children
                if isinstance(child, XmlElement) and child.tag != "blockGroup"
            ),
            None,
        )
    if content is None or not any(isinstance(child, XmlText) for child in content.children):
        raise AnchorError("There is no text there")
    pieces: list[tuple[XmlText | None, str]] = []
    for child in content.children:
        if isinstance(child, XmlText):
            raw = [chunk for chunk, _ in child.diff()]
            if any(not isinstance(chunk, str) for chunk in raw) or "\x00" in "".join(raw):
                raise AnchorError("This text cannot be anchored")
            pieces.append((child, _text(child)))
        else:
            pieces.append((None, _inline(child)))
    if any(node is not None and _is_anchored(node, thread_id) for node, _ in pieces):
        return repaired
    block_text = "".join(text for _, text in pieces)
    if not 0 <= start < end <= _units(block_text) or _slice(block_text, start, end) != quote:
        raise AnchorError("The text there is not the passage of the thread")
    mark = {anchor_key(thread_id): {ANCHOR_ATTRIBUTE: thread_id}}
    position = 0
    with doc.transaction():
        for node, text in pieces:
            length = _units(text)
            first, last = max(start, position), min(end, position + length)
            if node is not None and first < last:
                local = first - position, last - position
                head = len(_slice(text, 0, local[0]).encode())
                size = len(_slice(text, *local).encode())
                node.format(head, head + size, mark)
            position += length
    return True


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
    if isinstance(node, XmlElement) and node.tag == DATE_MENTION:
        value = node.attributes.get("date")
        return _clean(value)[:16].replace("T", " ") if isinstance(value, str) else ""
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
    if node.tag in (MEMORY_CITATION, PAGE_MENTION):
        marks = attrs.pop("marks", None)
        if isinstance(marks, list):
            marks = [m for m in marks if isinstance(m, dict) and isinstance(m.get("type"), str)]
            if marks:
                result["marks"] = marks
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


def nodes(snapshot: Any) -> Iterator[Json]:
    """Every node of a JSON snapshot, depth first in document order.

    Blocks inside columns come in reading order, like any other nested content.
    """
    pending: list[Any] = [snapshot]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(reversed(node))
        elif isinstance(node, dict):
            yield node
            content = node.get("content")
            if isinstance(content, list):
                pending.extend(reversed(content))


def references(snapshot: Json | None) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """The ids of the memory items cited and of the pages mentioned in a JSON snapshot.

    A database shown in the page (``databaseView``) is one of the pages.
    """
    items: set[uuid.UUID] = set()
    pages: set[uuid.UUID] = set()
    targets = {
        MEMORY_CITATION: (CITATION_ATTRIBUTE, items),
        PAGE_MENTION: (MENTION_ATTRIBUTE, pages),
        DATABASE_VIEW_BLOCK: (DATABASE_ATTRIBUTE, pages),
        HTML_PAGE_BLOCK: (HTML_PAGE_ATTRIBUTE, pages),
    }
    for node in nodes(snapshot):
        if (database := button_database(node)) is not None:
            pages.add(database)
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


def block_targets(snapshot: Json | None, block_type: str, attribute: str) -> list[uuid.UUID]:
    """The ids held by the blocks of one type in a JSON snapshot, in document order, once each.

    An id that is not a UUID is ignored.
    """
    found: dict[uuid.UUID, None] = {}
    for node in nodes(snapshot):
        if node.get("type") != block_type:
            continue
        try:
            found.setdefault(uuid.UUID(str((node.get("attrs") or {}).get(attribute))), None)
        except ValueError:
            continue
    return list(found)


def embedded_whiteboards(snapshot: Json | None) -> list[uuid.UUID]:
    """The whiteboards a page shows, in document order (see "Embedded whiteboards")."""
    return block_targets(snapshot, WHITEBOARD_BLOCK, WHITEBOARD_ATTRIBUTE)


def embedded_synced_blocks(snapshot: Json | None) -> list[uuid.UUID]:
    """The synced blocks a page shows, in document order (see "Synced blocks")."""
    return block_targets(snapshot, SYNCED_BLOCK, SYNCED_BLOCK_ATTRIBUTE)


def attachment_ids(snapshot: Any) -> set[uuid.UUID]:
    """The attachments a page shows (see "Attachments"): their download paths in attribute
    strings. A path whose id is not a UUID is ignored."""
    found = set()
    for node in nodes(snapshot):
        for value in (node.get("attrs") or {}).values():
            if isinstance(value, str):
                for match in ATTACHMENT_URL.findall(value):
                    try:
                        found.add(uuid.UUID(match))
                    except ValueError:
                        continue
    return found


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


def append_content(doc: Doc, content: Json) -> None:
    """Add the blocks of a ProseMirror JSON document after the blocks of the page, as one change.

    What the page holds is left untouched, so connected editors keep their place.
    """
    fragment = _fragment(doc)
    nodes = content.get("content", [])
    with doc.transaction():
        group = next(
            (
                child
                for child in fragment.children
                if isinstance(child, XmlElement) and child.tag == "blockGroup"
            ),
            None,
        )
        if group is None:
            _append(fragment, nodes)
            return
        for node in nodes:
            if node.get("type") == "blockGroup":
                _append(group, node.get("content", []))
            else:
                _append(group, [node])


def top_level_nodes(content: Json) -> list[Json]:
    """The top-level blocks of a ProseMirror JSON document: blocks and rows of columns."""
    nodes: list[Json] = []
    for node in content.get("content", []):
        if node.get("type") == "blockGroup":
            nodes.extend(node.get("content", []))
        else:
            nodes.append(node)
    return nodes


def _top_level_block(doc: Doc, block_id: str) -> tuple[XmlElement, int]:
    """The group holding a top-level block of the page and the block's position in it."""
    for group in _fragment(doc).children:
        if not isinstance(group, XmlElement) or group.tag != "blockGroup":
            continue
        for index, child in enumerate(group.children):
            if isinstance(child, XmlElement) and child.attributes.get("id") == block_id:
                return group, index
    raise AnchorError("The block is not a top-level block of the page")


def top_level_block(doc: Doc, block_id: str) -> Json:
    """One top-level block of the page as ProseMirror JSON; `AnchorError` when it is gone."""
    group, index = _top_level_block(doc, block_id)
    block = group.children[index]
    assert isinstance(block, XmlElement)
    return _element(block)


def replace_block(doc: Doc, block_id: str, content: Json) -> None:
    """Put the blocks of a ProseMirror JSON document in place of one top-level block (with
    the blocks nested in it), as one change. The rest of the page is left untouched."""
    group, index = _top_level_block(doc, block_id)
    with doc.transaction():
        del group.children[index]
        for offset, node in enumerate(top_level_nodes(content)):
            insert_node(group, index + offset, node)


def insert_after_block(doc: Doc, block_id: str, content: Json) -> None:
    """Add the blocks of a ProseMirror JSON document right after one top-level block."""
    group, index = _top_level_block(doc, block_id)
    with doc.transaction():
        for offset, node in enumerate(top_level_nodes(content), start=1):
            insert_node(group, index + offset, node)


def delete_block(doc: Doc, block_id: str) -> None:
    """Remove one top-level block, with the blocks nested in it. A page left with no block
    gets an empty paragraph, as the editor always holds one."""
    group, index = _top_level_block(doc, block_id)
    with doc.transaction():
        del group.children[index]
        if not any(isinstance(child, XmlElement) for child in group.children):
            paragraph = {"type": "paragraph", "attrs": dict(_PARAGRAPH_ATTRIBUTES)}
            container = {
                "type": "blockContainer",
                "attrs": {"id": str(uuid.uuid4())},
                "content": [paragraph],
            }
            insert_node(group, 0, container)


def node_json(node: XmlElement) -> Json:
    """One element of the document as ProseMirror JSON."""
    return _element(node)


def node_text(node: XmlElement) -> str:
    """Readable text of one element, without resolving references or embeds."""
    return "\n".join(_lines(node))


def insert_node(parent: XmlElement | XmlFragment, index: int, node: Json) -> XmlElement:
    """Insert one ProseMirror element, without replacing its siblings."""
    element = parent.children.insert(index, XmlElement(node["type"]))
    assert isinstance(element, XmlElement)
    for key, value in node.get("attrs", {}).items():
        element.attributes[key] = value
    # Reference atoms have no XML text run to carry their ProseMirror marks.
    if node["type"] in (MEMORY_CITATION, PAGE_MENTION) and node.get("marks"):
        element.attributes["marks"] = node["marks"]
    _append(element, node.get("content", []))
    return element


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
        insert_node(parent, len(parent.children), node)


# --- Living blocks ----------------------------------------------------------

LIVING_BLOCK = "livingBlock"
LIVING_PLACEHOLDER = "This block is waiting to be refreshed."


def block_containers(
    node: XmlElement | XmlFragment, *, into_living: bool = False
) -> Iterator[tuple[XmlElement | XmlFragment, int, XmlElement]]:
    """Every ``blockContainer`` under ``node`` in reading order, with its parent and position.

    Columns are gone through like any other element. What a living block holds
    (replaced at every refresh) is skipped unless ``into_living``. Collect the
    results before changing the document.
    """
    for index, child in enumerate(node.children):
        if not isinstance(child, XmlElement):
            continue
        if child.tag != "blockContainer":
            yield from block_containers(child, into_living=into_living)
            continue
        yield node, index, child
        if into_living or not is_living_container(child):
            yield from block_containers(child, into_living=into_living)


def position_after(doc: Doc, block_id: str) -> tuple[XmlElement | XmlFragment, int]:
    """Find the insertion position immediately after an editable block."""
    for parent, index, block in block_containers(_fragment(doc)):
        if block.attributes.get("id") == block_id:
            return parent, index + 1
    raise AnchorError("The block was not found in the editable page")


def is_living_container(container: XmlElement) -> bool:
    """Whether a ``blockContainer`` is the container of a living block."""
    first = next((sub for sub in container.children if isinstance(sub, XmlElement)), None)
    return first is not None and first.tag == LIVING_BLOCK


def _living_containers(node: XmlElement | XmlFragment) -> list[XmlElement]:
    """The containers of the living blocks under ``node``, outermost first."""
    return [
        container for _, _, container in block_containers(node) if is_living_container(container)
    ]


def living_block_elements(doc: Doc) -> list[XmlElement]:
    """The ``livingBlock`` element of every living block of the document."""
    return [
        next(child for child in container.children if isinstance(child, XmlElement))
        for container in _living_containers(_fragment(doc))
    ]


def blank_living_blocks(doc: Doc, rule_ids: set[str] | None = None) -> bool:
    """Replace what living blocks hold by a placeholder, pending a refresh; all, or a rule's.

    Generated content is only as readable as its sources are now: a revision
    never serves it, and a block whose sources changed waits for its rule.
    Returns whether anything changed.
    """
    changed = False
    with doc.transaction():
        for container in _living_containers(_fragment(doc)):
            elements = [child for child in container.children if isinstance(child, XmlElement)]
            block = elements[0]
            if rule_ids is not None and block.attributes.get("ruleId") not in rule_ids:
                continue
            group = next((child for child in elements[1:] if child.tag == "blockGroup"), None)
            if group is None:
                group = container.children.append(XmlElement("blockGroup"))
            for key, value in (
                ("updatedAt", ""),
                ("sources", "[]"),
                ("status", "pending"),
                ("state", "pending"),
            ):
                block.attributes[key] = value
            if "contentHash" in block.attributes:
                del block.attributes["contentHash"]
            del group.children[:]
            _append(group, [_placeholder()])
            changed = True
    return changed


# --- Copies -----------------------------------------------------------------


def _elements(node: XmlElement | XmlFragment) -> Iterator[XmlElement]:
    for child in node.children:
        if isinstance(child, XmlElement):
            yield child
            yield from _elements(child)


def _texts(node: XmlElement | XmlFragment) -> Iterator[XmlText]:
    for child in node.children:
        if isinstance(child, XmlText):
            yield child
        elif isinstance(child, XmlElement):
            yield from _texts(child)


def for_copy(
    state: bytes,
    *,
    databases: Mapping[str, str] | None = None,
    views: Mapping[str, str] | None = None,
) -> Doc:
    """The document of a page made fit to be the document of another page, as one change.

    What belongs to the original alone is left behind: comment anchors (the threads stay
    with the original page) and living blocks (their rules belong to the original page).
    Everything else keeps its ids, so that the copy shows exactly what the original shows to
    each reader: citations, mentions, embedded whiteboards and files. Only a database
    shown in the page that was copied along with it (``databases``: old id to new id, and
    ``views``: old view id to new view id) points at its copy, and a block whose own view
    was copied (in ``views``) shows that copy.
    """
    doc = load(state)
    fragment = _fragment(doc)
    with doc.transaction():
        living = [
            (parent, index)
            for parent, index, container in block_containers(fragment)
            if is_living_container(container)
        ]
        for parent, index in reversed(living):
            del parent.children[index]
        for text in _texts(fragment):
            position = 0
            for chunk, attributes in text.diff():
                size = len(chunk.encode()) if isinstance(chunk, str) else 1
                for key in attributes or {}:
                    if is_comment_anchor(key):
                        text.format(position, position + size, {key: None})
                position += size
        for element in _elements(fragment):
            if element.tag != DATABASE_VIEW_BLOCK:
                continue
            database_id = element.attributes.get(DATABASE_ATTRIBUTE)
            view_id = element.attributes.get(VIEW_ATTRIBUTE)
            if databases and database_id in databases:
                element.attributes[DATABASE_ATTRIBUTE] = databases[database_id]
                element.attributes[VIEW_ATTRIBUTE] = (views or {}).get(view_id, "")
            elif views and view_id in views:
                element.attributes[VIEW_ATTRIBUTE] = views[view_id]
    return doc


def _placeholder() -> Json:
    style = {"backgroundColor": "default", "textColor": "default", "textAlignment": "left"}
    paragraph = {
        "type": "paragraph",
        "attrs": style,
        "content": [{"type": "text", "text": LIVING_PLACEHOLDER}],
    }
    return {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": [paragraph]}


# --- Synced blocks ----------------------------------------------------------


def _container_of(doc: Doc, container_id: str) -> tuple[XmlElement | XmlFragment, int, XmlElement]:
    """A ``blockContainer`` of the page, anywhere in it, with its parent and position."""
    for parent, index, container in block_containers(_fragment(doc)):
        if container.attributes.get("id") == container_id:
            return parent, index, container
    raise AnchorError("The block is not in the page")


def _elements_of(container: XmlElement) -> list[XmlElement]:
    return [child for child in container.children if isinstance(child, XmlElement)]


def _text_block(kind: str, content: list[Json]) -> Json:
    block: Json = {"type": kind, "attrs": dict(_PARAGRAPH_ATTRIBUTES)}
    if content:
        block["content"] = content
    return {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": [block]}


def synced_container(block_id: uuid.UUID) -> Json:
    """A new block of the page showing a synced block (see "Synced blocks")."""
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": SYNCED_BLOCK, "attrs": {SYNCED_BLOCK_ATTRIBUTE: str(block_id)}}],
    }


def synced_placements(snapshot: Json | None) -> set[tuple[str, str]]:
    """The blocks of a page showing a synced block in a JSON snapshot, as pairs of the id
    of the block of the page and the id of the synced block it shows."""
    found = set()
    for node in nodes(snapshot):
        if node.get("type") != "blockContainer":
            continue
        first = (node.get("content") or [None])[0]
        if isinstance(first, dict) and first.get("type") == SYNCED_BLOCK:
            shown = (first.get("attrs") or {}).get(SYNCED_BLOCK_ATTRIBUTE)
            found.add((str((node.get("attrs") or {}).get("id")), str(shown)))
    return found


def _synced_containers(doc: Doc) -> list[XmlElement]:
    return [
        container
        for _, _, container in block_containers(_fragment(doc))
        if (elements := _elements_of(container)) and elements[0].tag == SYNCED_BLOCK
    ]


def shows_synced_blocks(doc: Doc) -> bool:
    """Whether a block of the page shows a synced block."""
    return bool(_synced_containers(doc))


def blank_synced_blocks(doc: Doc, kept: set[tuple[str, str]]) -> bool:
    """Make each block of the page showing a synced block, unless it is one of ``kept``
    (:func:`synced_placements`), an empty line, keeping what is nested under it. Returns
    whether anything changed."""
    changed = False
    with doc.transaction():
        for container in _synced_containers(doc):
            shown = _elements_of(container)[0].attributes.get(SYNCED_BLOCK_ATTRIBUTE)
            if (str(container.attributes.get("id")), str(shown)) in kept:
                continue
            del container.children[0]
            insert_node(container, 0, {"type": "paragraph", "attrs": dict(_PARAGRAPH_ATTRIBUTES)})
            changed = True
    return changed


def synced_text_blocks(title: str, lines: list[str]) -> list[Json]:
    """The content of a synced block as ordinary blocks, as the editor shows it: the title
    in bold, then one bullet per line, a leading "Label:" in bold."""
    blocks = []
    if title:
        blocks.append(
            _text_block("paragraph", [{"type": "text", "text": title, "marks": [{"type": "bold"}]}])
        )
    for line in lines:
        at = line.find(":")
        if at > 0:
            content = [{"type": "text", "text": line[: at + 1], "marks": [{"type": "bold"}]}]
            if line[at + 1 :]:
                content.append({"type": "text", "text": line[at + 1 :]})
        else:
            content = [{"type": "text", "text": line}]
        blocks.append(_text_block("bulletListItem", content))
    return blocks or [_text_block("paragraph", [])]


def detach_synced_block(
    doc: Doc, container_id: str, block_id: uuid.UUID, blocks: list[Json]
) -> bool:
    """Put ordinary ``blocks`` (:func:`synced_text_blocks`) in place of the block of the
    page that shows a synced block, as one change. The blocks nested under it stay, in
    their order, under the last of them. False when that block of the page is gone or no
    longer shows that synced block."""
    try:
        parent, index, container = _container_of(doc, container_id)
    except AnchorError:
        return False
    elements = _elements_of(container)
    if (
        not elements
        or elements[0].tag != SYNCED_BLOCK
        or elements[0].attributes.get(SYNCED_BLOCK_ATTRIBUTE) != str(block_id)
    ):
        return False
    nested = [node_json(child) for child in elements[1:] if child.tag == "blockGroup"]
    replacement = [dict(block) for block in blocks]
    replacement[-1]["content"] = [*replacement[-1]["content"], *nested]
    with doc.transaction():
        del parent.children[index]
        for offset, node in enumerate(replacement):
            insert_node(parent, index + offset, node)
    return True


def remove_blocks(doc: Doc, block_ids: set[str]) -> bool:
    """Take the blocks ``block_ids`` out of the page, wherever they are, as one change: the
    blocks nested under one stay, in its place. Returns whether anything changed."""
    changed = False
    with doc.transaction():
        while found := next(
            (
                (parent, index, container)
                for parent, index, container in block_containers(_fragment(doc))
                if container.attributes.get("id") in block_ids
            ),
            None,
        ):
            parent, index, container = found
            nested = [
                node_json(child)
                for group in _elements_of(container)[1:]
                if group.tag == "blockGroup"
                for child in _elements_of(group)
            ]
            del parent.children[index]
            for offset, node in enumerate(nested):
                insert_node(parent, index + offset, node)
            changed = True
    return changed


def place_block(doc: Doc, node: Json, anchor_id: str | None) -> None:
    """Add a block where the slash menu was opened, in the block ``anchor_id``: in its place
    when it is an empty paragraph, else right after it; at the end of the page without an
    anchor. `AnchorError` when the anchor is not in the page."""
    if anchor_id is None:
        append_content(doc, {"type": "doc", "content": [{"type": "blockGroup", "content": [node]}]})
        return
    parent, index, container = _container_of(doc, anchor_id)
    elements = _elements_of(container)
    empty = len(elements) == 1 and elements[0].tag == "paragraph" and not node_text(elements[0])
    with doc.transaction():
        if empty:
            del parent.children[index]
            insert_node(parent, index, node)
        else:
            insert_node(parent, index + 1, node)


# The blocks whose text may become a synced block.
SYNCABLE_BLOCKS = frozenset(
    {
        "paragraph",
        "heading",
        "quote",
        "bulletListItem",
        "numberedListItem",
        "checkListItem",
        "toggleListItem",
    }
)


class NotText(ValueError):
    """A block holds something other than text: it cannot become part of a synced block."""


def _plain_text(block: XmlElement) -> bool:
    """Whether a block holds text only, which a synced block keeps: never a link or an
    inline element such as a mention or a citation, which it would lose. Line breaks stay
    as lines."""
    return all(
        node.get("type") == _LINE_BREAK
        or (
            node.get("type") == "text"
            and not any(mark.get("type") == "link" for mark in node.get("marks", []))
        )
        for node in node_json(block).get("content", [])
    )


def _block_lines(container: XmlElement) -> list[str]:
    elements = _elements_of(container)
    if not elements or elements[0].tag not in SYNCABLE_BLOCKS or not _plain_text(elements[0]):
        raise NotText("Only text blocks can be synced")
    lines = [node_text(elements[0])]
    for group in elements[1:]:
        for child in _elements_of(group) if group.tag == "blockGroup" else []:
            lines += _block_lines(child)
    return lines


LIST_BLOCKS = frozenset({"bulletListItem", "numberedListItem", "checkListItem", "toggleListItem"})


def _is_title(block: XmlElement) -> bool:
    """A heading or a wholly bold paragraph."""
    if block.tag == "heading":
        return True
    texts = [node for node in node_json(block).get("content", []) if node.get("type") == "text"]
    return (
        block.tag == "paragraph"
        and bool(texts)
        and all(any(mark.get("type") == "bold" for mark in node.get("marks", [])) for node in texts)
    )


def block_texts(doc: Doc) -> dict[str, tuple[str, str, str]]:
    """What each block of the page says, without the blocks nested in it: its kind, its text
    and the address of what it shows. To tell the blocks a write made from those it kept."""
    found = {}
    for _, _, container in block_containers(_fragment(doc)):
        body = next(iter(_elements_of(container)), None)
        if body is not None:
            url = str(body.attributes.get("url") or "")
            found[str(container.attributes.get("id"))] = (body.tag, node_text(body), url)
    return found


def nested_block_ids(doc: Doc, container_ids: list[str]) -> set[str]:
    """The ids of the blocks ``container_ids`` of the page and of every block nested in them."""
    wanted = set(container_ids)
    found: set[str] = set()
    for _, _, container in block_containers(_fragment(doc)):
        if container.attributes.get("id") in wanted:
            found.add(container.attributes["id"])
            found.update(
                str(nested.attributes.get("id")) for _, _, nested in block_containers(container)
            )
    return found


SyncedText = tuple[str, list[str]]


def take_synced_text(
    doc: Doc, container_ids: list[str], node: Json, *, max_title: int
) -> tuple[SyncedText, SyncedText]:
    """Put ``node`` in place of blocks of the page that sit side by side, as one change,
    and return their text as the title and the lines of a synced block: the first block is
    the title when it is a heading, wholly bold, or a paragraph of at most ``max_title``
    characters leading into a list, less a closing colon; every other block, nested ones
    included, is a line. Second, the same text as read before a paragraph leading into a
    list was a title (the first block the title only when a heading or wholly bold, as it
    is). `AnchorError` when a block is not in the page or the blocks are not one run of
    siblings, `NotText` when one holds anything but text."""
    parent, _, _ = _container_of(doc, container_ids[0])
    siblings = {
        child.attributes.get("id"): (index, child)
        for index, child in enumerate(parent.children)
        if isinstance(child, XmlElement) and child.tag == "blockContainer"
    }
    if any(container_id not in siblings for container_id in container_ids):
        raise AnchorError("The blocks are not side by side in the page")
    chosen = sorted(dict(siblings[container_id] for container_id in container_ids).items())
    if [index for index, _ in chosen] != list(range(chosen[0][0], chosen[0][0] + len(chosen))):
        raise AnchorError("The blocks are not side by side in the page")
    lines = [line for _, container in chosen for line in _block_lines(container)]
    first = _elements_of(chosen[0][1])[0]
    following = _elements_of(chosen[1][1])[0] if len(chosen) > 1 else None
    leads = (
        first.tag == "paragraph"
        and following is not None
        and following.tag in LIST_BLOCKS
        and len(lines[0].strip().removesuffix(":").rstrip()) <= max_title
    )
    before: SyncedText = (lines[0], lines[1:]) if _is_title(first) else ("", lines)
    # "Before the release:" leading a list is its title, without the colon.
    taken: SyncedText = (
        (lines[0].strip().removesuffix(":").rstrip(), lines[1:])
        if _is_title(first) or leads
        else ("", lines)
    )
    with doc.transaction():
        for index, _ in reversed(chosen):
            del parent.children[index]
        insert_node(parent, chosen[0][0], node)
    return taken, before
