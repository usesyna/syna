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
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import AutomationPageBlock
from syna.automations.origin import rule_writes
from syna.db import SessionLocal
from syna.pages import document
from syna.pages.realtime import DocumentTooLarge, PageGone, Record, document_guards, rooms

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


def container(content: Json) -> Json:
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
        blocks.append(
            container({"type": "bulletListItem", "attrs": plain_attrs(), "content": inline})
        )
    return blocks


def message_blocks(text: str) -> list[Json]:
    return [
        container(
            {
                "type": "paragraph",
                "attrs": plain_attrs(),
                "content": [{"type": "text", "text": text}],
            }
        )
    ]


def plain_attrs() -> Json:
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


def _find(
    node: XmlElement | XmlFragment, rule_id: str
) -> tuple[XmlElement | XmlFragment, int, XmlElement, XmlElement] | None:
    """The parent, position, container and block of the living block of a rule."""
    for parent, index, container in document.block_containers(node, into_living=True):
        if not document.is_living_container(container):
            continue
        block = next(child for _, child in _children(container))
        if block.attributes.get("ruleId") == rule_id:
            return parent, index, container, block
    return None


def _find_container(
    node: XmlElement | XmlFragment, block_id: str
) -> tuple[XmlElement | XmlFragment, int] | None:
    """The parent and position of the block of a page with this id, outside living blocks.

    What a rule generated is replaced at every refresh, so nothing is placed in it.
    """
    for parent, index, container in document.block_containers(node):
        if container.attributes.get("id") == block_id:
            return parent, index
    return None


def find_block(doc: Doc, rule_id: uuid.UUID) -> XmlElement | None:
    found = _find(doc.get(document.FRAGMENT, type=XmlFragment), str(rule_id))
    return found[3] if found else None


def restore_content(doc: Doc, rule_id: uuid.UUID, content: Json) -> bool:
    found = _find(doc.get(document.FRAGMENT, type=XmlFragment), str(rule_id))
    if found is None:
        return False
    _, _, container, block = found
    group = next((child for _, child in _children(container) if child.tag == GROUP), None)
    with doc.transaction():
        if group is None:
            group = container.children.append(XmlElement(GROUP))
        for key, _ in list(block.attributes):
            if key not in content["attrs"]:
                del block.attributes[key]
        for key, value in content["attrs"].items():
            block.attributes[key] = value
        del group.children[:]
        document.append_nodes(group, content["blocks"])
    return True


async def _recorded_states(session: AsyncSession, page_id: uuid.UUID) -> dict[uuid.UUID, str]:
    rows = await session.execute(
        select(
            AutomationPageBlock.rule_id,
            AutomationPageBlock.state,
            AutomationPageBlock.suspended_content.is_not(None).label("suspended"),
        ).where(AutomationPageBlock.page_id == page_id)
    )
    return {row.rule_id: "pending" if row.suspended else row.state for row in rows}


def _rule_of(block: XmlElement) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(block.attributes.get("ruleId")))
    except ValueError:
        return None


def _server_state(recorded: str, block: XmlElement) -> str:
    if recorded in ("ready", "empty") and "contentHash" not in block.attributes:
        # Its content was blanked (a restored revision): it waits for a refresh.
        return "pending"
    return recorded


async def _record_state(page_id: uuid.UUID, rule_id: uuid.UUID, state: str) -> None:
    """Record the state of a block before the document says it, in a transaction of its own:
    every store of the page puts the recorded one back (:func:`restore_states`)."""
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationPageBlock)
            .where(AutomationPageBlock.page_id == page_id, AutomationPageBlock.rule_id == rule_id)
            .values(state=state)
        )
        await session.commit()


def block_states(state: bytes | None, recorded: dict[uuid.UUID, str]) -> dict[uuid.UUID, str]:
    """The state of each living block in the stored document of a page, by rule.

    The server's record of it (``AutomationPageBlock.state``), never what the
    document says: people who edit the page can write in the document.
    """
    doc = document.load(state)
    states = {}
    for block in document.living_block_elements(doc):
        rule_id = _rule_of(block)
        if rule_id is not None:
            states[rule_id] = _server_state(recorded.get(rule_id, "pending"), block)
    return states


async def restore_states(session: AsyncSession, page_id: uuid.UUID, doc: Doc) -> bool:
    """Put back in ``doc`` the state the server recorded for each living block of the page.

    A guard of the room before every store (``realtime.document_guards``): a change of
    the attribute by an editor is reverted for everyone. Returns whether it changed.
    """
    blocks = document.living_block_elements(doc)
    if not blocks:
        return False
    recorded = await _recorded_states(session, page_id)
    changed = False
    with doc.transaction():
        for block in blocks:
            rule_id = _rule_of(block)
            state = recorded.get(rule_id) if rule_id is not None else None
            if state is not None:
                state = _server_state(state, block)
            if state is not None and block.attributes.get("state") != state:
                block.attributes["state"] = state
                changed = True
    return changed


document_guards.append(restore_states)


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


def _in_column(node: XmlElement | XmlFragment | None) -> bool:
    while node is not None and node.parent is not None:
        if isinstance(node, XmlElement) and node.tag == document.COLUMN:
            return True
        node = node.parent
    return False


def _without_columns(nodes: list[Json]) -> list[Json]:
    """``nodes`` with the blocks of their columns one after the other, in reading order.

    Columns are layout only, and a column of a page holds no columns of its own.
    """
    flat: list[Json] = []
    for node in nodes:
        if node["type"] == document.COLUMN_LIST:
            flat += [block for column in node["content"] for block in column.get("content", [])]
        else:
            flat.append(node)
    return flat


def _laid_out(block: XmlElement, blocks: list[Json], digest: str) -> tuple[list[Json], str]:
    """``blocks`` as the place of the living block takes them, and their identity there.

    Columns written one after the other are not the content that has them side by side: a
    block moved in or out of a column is written again even when its answer is the same.
    Neither layout has the plain ``digest``: a block that carries it was written before the
    layout was told, in a place nobody knows, and is written once more.
    """
    if all(node["type"] != document.COLUMN_LIST for node in blocks):
        return blocks, digest
    stacked = _in_column(block)
    layout = "stacked" if stacked else "beside"
    identity = hashlib.sha256(f"{digest}:{layout}".encode()).hexdigest()
    return _without_columns(blocks) if stacked else blocks, identity


def holds(state: bytes | None, rule_id: uuid.UUID, blocks: list[Json], digest: str) -> bool:
    """Whether the stored document of a page shows ``blocks`` in the rule's block, laid out
    as its place asks. A block that is not there has nothing to lay out again."""
    block = find_block(document.load(state), rule_id)
    if block is None:
        return True
    return block.attributes.get("contentHash") == _laid_out(block, blocks, digest)[1]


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
    if _in_column(container):
        # It may have been moved into the column since it was written.
        nodes = _without_columns(nodes)
    with doc.transaction():
        for offset, node in enumerate(nodes):
            element = parent.children.insert(index + offset, XmlElement(node["type"]))
            for key, value in (node.get("attrs") or {}).items():
                element.attributes[key] = value
            document.append_nodes(element, node.get("content") or [])
        del parent.children[index + len(nodes)]
    return True


# --- Writing through the room -----------------------------------------------


class _NothingToStore(Exception):
    """A change made on a copy of the document left it as it was."""


async def _write(
    page_id: uuid.UUID,
    change: Any,
    *,
    record: Record | None = None,
    transactional: bool = False,
    editor_id: uuid.UUID | None = None,
) -> Any:
    """Apply ``change(doc)`` to the page through its room and store it; returns its result.

    Through ``rooms.write``: edits waiting in the room are stored first, as their
    own change, and what another process stored is merged before ``change``
    looks at the document. Only the rule's own change is stored as a rule write.

    ``transactional``: the change is made on a copy of the document and reaches the
    room only once it is committed with ``record``; when that transaction fails,
    nothing of it stays in the room for a later save to write.

    ``editor_id``: the person whose edit this is; without one it is the rule's own write
    and the page keeps no last editor.
    """
    outcome: Any = None

    def apply(doc: Doc) -> bool:
        nonlocal outcome
        outcome = change(doc)
        return outcome not in (False, None, "missing", "unchanged")

    async def on_copy(session: AsyncSession, doc: Doc) -> None:
        if not apply(doc):
            raise _NothingToStore()

    try:
        if transactional:
            await rooms.write(
                page_id,
                None,
                draft_change=on_copy,
                store_context=rule_writes,
                record=record,
                editor_id=editor_id,
            )
        else:
            await rooms.write(
                page_id, apply, store_context=rule_writes, record=record, editor_id=editor_id
            )
    except _NothingToStore:
        pass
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
    editor_id: uuid.UUID | None = None,
) -> bool:
    """Add the (pending) block of a rule to a page, unless it is already there.

    After the block with id ``after``, at the start, or at the end of the page. With
    ``editor_id`` it is the edit of the person who added the block.
    """

    placed = await place_block(
        page_id, rule_id, after=after, at_start=at_start, editor_id=editor_id
    )
    return placed is True


async def place_block(
    page_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    after: str | None = None,
    at_start: bool = False,
    editor_id: uuid.UUID | None = None,
) -> Literal[True, False, "gone", "too_large"]:
    """:func:`insert_block`, saying what happened: True once added, False when it was there
    already, ``gone`` without the page and ``too_large`` when the page cannot take it."""

    def change(doc: Doc) -> bool:
        if find_block(doc, rule_id) is not None:
            return False
        _insert(doc, rule_id, after, at_start)
        return True

    return await _write(page_id, change, editor_id=editor_id)


async def write_block(
    page_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    blocks: list[Json],
    sources: list[uuid.UUID],
    status: str,
    digest: str,
    record: Record | None = None,
    insert: bool = False,
    transactional: bool = False,
) -> WriteOutcome:
    """Replace the content of the rule's block; nothing is written when it is unchanged.

    With ``insert`` a block that is not there yet is added at the end of the page with
    its content, in the same change: the page never shows it being prepared. With
    ``transactional`` the change reaches the room only with ``record`` committed
    (:func:`_write`).
    """

    def change(doc: Doc) -> WriteOutcome:
        block = find_block(doc, rule_id)
        if block is None and insert:
            _insert(doc, rule_id, None, False)
            block = find_block(doc, rule_id)
        if block is None:
            return "missing"
        laid_out, identity = _laid_out(block, blocks, digest)
        if block.attributes.get("contentHash") == identity:
            if block.attributes.get("state") == status:
                return "unchanged"
            # A refresh that fails leaves the content; this one finds it as it was.
            with doc.transaction():
                block.attributes["state"] = status
            return "recovered"
        _replace(doc, block, laid_out, sources, status, identity)
        return "written"

    await _record_state(page_id, rule_id, status)
    outcome = await _write(page_id, change, record=record, transactional=transactional)
    if outcome == "too_large":
        # What it shows is from before.
        await _record_state(page_id, rule_id, "failed")
    return outcome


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

    await _record_state(page_id, rule_id, "failed")
    return await _write(page_id, change) == "written"


async def detach_block(page_id: uuid.UUID, rule_id: uuid.UUID) -> bool:
    """Turn the rule's block into ordinary content of the page."""
    return await _write(page_id, lambda doc: _detach(doc, rule_id)) is True
