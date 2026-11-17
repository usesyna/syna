"""Living blocks: the page regions rules own (shape in ``syna.pages.document``).

Every write goes through the room of the page (``syna.pages.realtime``): the
room of this process when the page is open here, so connected editors receive
the change at once, otherwise a room loaded for the write from the stored
document. Either way the change is one Yjs transaction on the block alone, the
rest of the document is never replaced, and the process that holds the page
open elsewhere is told to merge it (``announce_stored``).
"""

import hashlib
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Literal

from pycrdt import Doc, XmlElement, XmlFragment

from syna.automations.origin import rule_writes
from syna.db import SessionLocal
from syna.pages import document
from syna.pages.realtime import PageGone, announce_stored, rooms

type Json = dict[str, Any]

BLOCK = "livingBlock"
CONTAINER = "blockContainer"
GROUP = "blockGroup"

WriteOutcome = Literal["written", "unchanged", "missing", "gone"]


# --- Content ----------------------------------------------------------------


def _container(content: Json) -> Json:
    return {"type": CONTAINER, "attrs": {"id": str(uuid.uuid4())}, "content": [content]}


def statement_blocks(statements: list[tuple[str, list[uuid.UUID]]]) -> list[Json]:
    """One bullet per statement, its citations after the text. Text is plain: no links."""
    blocks = []
    for text, sources in statements:
        inline: list[Json] = [{"type": "text", "text": text}]
        inline += [
            {"type": document.MEMORY_CITATION, "attrs": {"itemId": str(source)}}
            for source in sources
        ]
        blocks.append(_container({"type": "bulletListItem", "attrs": _plain(), "content": inline}))
    return blocks


def message_blocks(text: str) -> list[Json]:
    return [
        _container(
            {"type": "paragraph", "attrs": _plain(), "content": [{"type": "text", "text": text}]}
        )
    ]


def _plain() -> Json:
    return {"backgroundColor": "default", "textColor": "default", "textAlignment": "left"}


def content_hash(statements: list[tuple[str, list[uuid.UUID]]], status: str) -> str:
    payload = json.dumps(
        [status, [[text, [str(source) for source in sources]] for text, sources in statements]]
    )
    return hashlib.sha256(payload.encode()).hexdigest()


# --- Finding blocks in a document -------------------------------------------


def _children(node: XmlElement | XmlFragment) -> Iterator[tuple[int, XmlElement]]:
    for index, child in enumerate(node.children):
        if isinstance(child, XmlElement):
            yield index, child


def _owner_block(container: XmlElement) -> XmlElement | None:
    first = next((child for _, child in _children(container)), None)
    return first if first is not None and first.tag == BLOCK else None


def _find(
    node: XmlElement | XmlFragment, rule_id: str
) -> tuple[XmlElement | XmlFragment, int, XmlElement, XmlElement] | None:
    """The parent, position, container and block of the living block of a rule."""
    for index, child in _children(node):
        if child.tag == CONTAINER:
            block = _owner_block(child)
            if block is not None and block.attributes.get("ruleId") == rule_id:
                return node, index, child, block
        found = _find(child, rule_id)
        if found is not None:
            return found
    return None


def find_block(doc: Doc, rule_id: uuid.UUID) -> XmlElement | None:
    found = _find(doc.get(document.FRAGMENT, type=XmlFragment), str(rule_id))
    return found[3] if found else None


def strip_living(snapshot: Json | None) -> Json | None:
    """The ProseMirror JSON of a page without its living blocks: what people wrote."""
    if not isinstance(snapshot, dict):
        return snapshot
    content = []
    for node in snapshot.get("content") or []:
        if isinstance(node, dict) and node.get("type") == CONTAINER:
            first = (node.get("content") or [None])[0]
            if isinstance(first, dict) and first.get("type") == BLOCK:
                continue
        content.append(strip_living(node))
    return {**snapshot, "content": content} if "content" in snapshot else snapshot


def human_hash(snapshot: Json | None) -> str:
    """Identifies what people wrote on a page, so that a rule's own writes trigger nothing."""
    stripped = json.dumps(strip_living(snapshot), sort_keys=True, default=str)
    return hashlib.sha256(stripped.encode()).hexdigest()


# --- Document changes (call inside the room's lock) -------------------------


def _insert(doc: Doc, rule_id: uuid.UUID) -> None:
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    group = next((child for _, child in _children(fragment) if child.tag == GROUP), None)
    with doc.transaction():
        if group is None:
            group = fragment.children.append(XmlElement(GROUP))
        attrs = {"ruleId": str(rule_id), "updatedAt": "", "sources": "[]", "status": "pending"}
        node = {
            "type": CONTAINER,
            "attrs": {"id": str(uuid.uuid4())},
            "content": [
                {"type": BLOCK, "attrs": attrs},
                {"type": GROUP, "content": message_blocks("This block is being prepared.")},
            ],
        }
        document.append_nodes(group, [node])


def _replace(
    doc: Doc,
    block: XmlElement,
    blocks: list[Json],
    sources: list[uuid.UUID],
    status: str,
    digest: str,
) -> None:
    container = block.parent
    group = next((child for _, child in _children(container) if child.tag == GROUP), None)
    with doc.transaction():
        if group is None:
            group = container.children.append(XmlElement(GROUP))
        block.attributes["updatedAt"] = datetime.now(UTC).isoformat()
        block.attributes["sources"] = json.dumps([str(source) for source in sources])
        block.attributes["status"] = status
        block.attributes["contentHash"] = digest
        del group.children[:]
        document.append_nodes(group, blocks)


def _detach(doc: Doc, rule_id: uuid.UUID) -> bool:
    found = _find(doc.get(document.FRAGMENT, type=XmlFragment), str(rule_id))
    if found is None:
        return False
    parent, index, container, _ = found
    group = next((child for _, child in _children(container) if child.tag == GROUP), None)
    nodes = [document.node_json(child) for _, child in _children(group)] if group else []
    with doc.transaction():
        for offset, node in enumerate(nodes):
            element = parent.children.insert(index + offset, XmlElement(node["type"]))
            for key, value in (node.get("attrs") or {}).items():
                element.attributes[key] = value
            document.append_nodes(element, node.get("content") or [])
        del parent.children[index + len(nodes)]
    return True


# --- Writing through the room -----------------------------------------------


async def _write(page_id: uuid.UUID, change: Any) -> Any:
    """Apply ``change(doc)`` to the page through its room and store it; returns its result.

    Edits waiting in the room are stored first, as their own change; what
    another process stored is merged before ``change`` looks at the document.
    """
    try:
        async with rooms.open(page_id) as room, room.lock:
            while room.dirty:
                await room.store()
            async with SessionLocal() as session:
                await room.merge_stored(session)
                while room.dirty:
                    await room.store()
            result = change(room.doc)
            if result in (False, None, "missing", "unchanged"):
                return result
            room.dirty = True
            with rule_writes():
                await room.store()
    except PageGone:
        return "gone"
    await announce_stored(page_id)
    return result


async def insert_block(page_id: uuid.UUID, rule_id: uuid.UUID) -> bool:
    """Add the (pending) block of a rule at the end of a page, unless it is already there."""

    def change(doc: Doc) -> bool:
        if find_block(doc, rule_id) is not None:
            return False
        _insert(doc, rule_id)
        return True

    return await _write(page_id, change) is True


async def write_block(
    page_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    blocks: list[Json],
    sources: list[uuid.UUID],
    status: str,
    digest: str,
) -> WriteOutcome:
    """Replace the content of the rule's block; nothing is written when it is unchanged."""

    def change(doc: Doc) -> WriteOutcome:
        block = find_block(doc, rule_id)
        if block is None:
            return "missing"
        if block.attributes.get("contentHash") == digest:
            return "unchanged"
        _replace(doc, block, blocks, sources, status, digest)
        return "written"

    return await _write(page_id, change)


async def detach_block(page_id: uuid.UUID, rule_id: uuid.UUID) -> bool:
    """Turn the rule's block into ordinary content of the page."""
    return await _write(page_id, lambda doc: _detach(doc, rule_id)) is True
