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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.origin import rule_writes
from syna.pages import document
from syna.pages.models import Page
from syna.pages.realtime import DocumentTooLarge, PageGone, rooms

type Json = dict[str, Any]

BLOCK = "livingBlock"
CONTAINER = "blockContainer"
GROUP = "blockGroup"

# The structural state of a block, in its ``state`` attribute, for clients to translate: the
# text inside is for clients that only read text. ``preparing``: not generated yet;
# ``pending``: emptied, waiting for a refresh; ``ready``; ``empty``: nothing found;
# ``failed``: the last refresh failed, what is shown is from before.
STATES = ("preparing", "pending", "ready", "empty", "failed")

# ``recovered``: the content is the same, only a failed state ended.
WriteOutcome = Literal["written", "unchanged", "recovered", "missing", "gone", "too_large"]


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


def _find_container(
    node: XmlElement | XmlFragment, block_id: str
) -> tuple[XmlElement | XmlFragment, int] | None:
    """The parent and position of the block of a page with this id, outside living blocks.

    What a rule generated is replaced at every refresh, so nothing is placed in it.
    """
    for index, child in _children(node):
        if child.tag != CONTAINER:
            found = _find_container(child, block_id)
            if found is not None:
                return found
            continue
        if child.attributes.get("id") == block_id:
            return node, index
        if _owner_block(child) is None:
            found = _find_container(child, block_id)
            if found is not None:
                return found
    return None


def find_block(doc: Doc, rule_id: uuid.UUID) -> XmlElement | None:
    found = _find(doc.get(document.FRAGMENT, type=XmlFragment), str(rule_id))
    return found[3] if found else None


async def block_states(session: AsyncSession, page_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """The state of each living block in the stored document of a page, by rule."""
    doc = document.load(await session.scalar(select(Page.state).where(Page.id == page_id)))
    states = {}
    for block in document.living_block_elements(doc):
        state = block.attributes.get("state")
        if state not in STATES:
            # Written before blocks had a state: what their status says.
            status = block.attributes.get("status")
            state = status if status in ("ready", "empty") else "pending"
        states[uuid.UUID(block.attributes["ruleId"])] = state
    return states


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


def _insert(doc: Doc, rule_id: uuid.UUID, after: str | None, at_start: bool) -> None:
    """Add the pending block: after the block with id ``after``, at the start, or at the end.

    A place that is no longer in the document (someone removed it meanwhile) is the end.
    """
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    group = next((child for _, child in _children(fragment) if child.tag == GROUP), None)
    with doc.transaction():
        if group is None:
            group = fragment.children.append(XmlElement(GROUP))
        attrs = {
            "ruleId": str(rule_id),
            "updatedAt": "",
            "sources": "[]",
            "status": "pending",
            "state": "preparing",
        }
        node = {
            "type": CONTAINER,
            "attrs": {"id": str(uuid.uuid4())},
            "content": [
                {"type": BLOCK, "attrs": attrs},
                {"type": GROUP, "content": message_blocks("This block is being prepared.")},
            ],
        }
        place = _find_container(fragment, after) if after is not None else None
        if place is not None:
            parent, index = place
            element = parent.children.insert(index + 1, XmlElement(node["type"]))
        elif at_start:
            element = group.children.insert(0, XmlElement(node["type"]))
        else:
            document.append_nodes(group, [node])
            return
        for key, value in node["attrs"].items():
            element.attributes[key] = value
        document.append_nodes(element, node["content"])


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
        block.attributes["state"] = status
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

    Through ``rooms.write``: edits waiting in the room are stored first, as their
    own change, and what another process stored is merged before ``change``
    looks at the document. Only the rule's own change is stored as a rule write.
    """
    outcome: Any = None

    def apply(doc: Doc) -> bool:
        nonlocal outcome
        outcome = change(doc)
        return outcome not in (False, None, "missing", "unchanged")

    try:
        await rooms.write(page_id, apply, store_context=rule_writes)
    except PageGone:
        return "gone"
    except DocumentTooLarge:
        return "too_large"
    return outcome


async def has_place(page_id: uuid.UUID, block_id: str) -> bool:
    """Whether the page has a block with this id that a living block can be placed after."""

    def change(doc: Doc) -> str:
        found = _find_container(doc.get(document.FRAGMENT, type=XmlFragment), block_id)
        # Nothing is changed or stored either way.
        return "unchanged" if found is not None else "missing"

    return await _write(page_id, change) == "unchanged"


async def insert_block(
    page_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    after: str | None = None,
    at_start: bool = False,
) -> bool:
    """Add the (pending) block of a rule to a page, unless it is already there.

    After the block with id ``after``, at the start, or at the end of the page.
    """

    def change(doc: Doc) -> bool:
        if find_block(doc, rule_id) is not None:
            return False
        _insert(doc, rule_id, after, at_start)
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
            if block.attributes.get("state") == status:
                return "unchanged"
            # A refresh that fails leaves the content; this one finds it as it was.
            with doc.transaction():
                block.attributes["state"] = status
            return "recovered"
        _replace(doc, block, blocks, sources, status, digest)
        return "written"

    return await _write(page_id, change)


async def mark_failed(page_id: uuid.UUID, rule_id: uuid.UUID) -> bool:
    """Say on the rule's block that its last refresh failed, leaving what it shows."""

    def change(doc: Doc) -> WriteOutcome:
        block = find_block(doc, rule_id)
        if block is None:
            return "missing"
        if block.attributes.get("state") == "failed":
            return "unchanged"
        with doc.transaction():
            block.attributes["state"] = "failed"
        return "written"

    return await _write(page_id, change) == "written"


async def detach_block(page_id: uuid.UUID, rule_id: uuid.UUID) -> bool:
    """Turn the rule's block into ordinary content of the page."""
    return await _write(page_id, lambda doc: _detach(doc, rule_id)) is True
