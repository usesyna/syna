"""Block comparison and selective restoration of document versions."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from pycrdt import Doc, XmlElement, XmlFragment

from syna.errors import ApiError
from syna.pages import document
from syna.pages.schemas import RevisionBlockChange, RevisionBlockPreview, RevisionChangeAuthor

type NodeKey = tuple[str, str]
type Checkpoint = tuple[int, bytes, RevisionChangeAuthor]
type Parent = XmlElement | XmlFragment

MAX_COMPARISON_CHECKPOINTS = 8


@dataclass
class Block:
    container: XmlElement
    body: XmlElement

    @property
    def living(self) -> bool:
        return self.body.tag == document.LIVING_BLOCK


@dataclass
class Layout:
    root: XmlFragment
    blocks: dict[str, Block]
    nodes: dict[NodeKey, XmlElement]


def _node_key(node: XmlElement) -> NodeKey | None:
    key = node.attributes.get("id")
    return (node.tag, key) if isinstance(key, str) and key else None


def _layout(doc: Doc) -> Layout:
    layout = Layout(doc.get(document.FRAGMENT, type=XmlFragment), {}, {})

    def visit(parent: Parent) -> None:
        for child in parent.children:
            if not isinstance(child, XmlElement):
                continue
            key = _node_key(child)
            if key is not None:
                layout.nodes.setdefault(key, child)
            if child.tag != "blockContainer":
                visit(child)
                continue
            body = _block_body(child)
            if body is None:
                continue
            if key is not None:
                layout.blocks.setdefault(key[1], Block(child, body))
            if body.tag == document.LIVING_BLOCK:
                continue
            # A block's body is independent of its nested blocks.
            for group in child.children:
                if isinstance(group, XmlElement) and group.tag == "blockGroup":
                    visit(group)

    visit(layout.root)
    return layout


def _body(block: Block) -> document.Json:
    body = document.node_json(block.body)
    for node in reversed(list(document.nodes(body))):
        if marks := node.get("marks"):
            remaining = [mark for mark in marks if not document.is_comment_anchor(mark["type"])]
            if remaining:
                node["marks"] = remaining
            else:
                del node["marks"]
        if children := node.get("content"):
            merged: list[document.Json] = []
            for child in children:
                if (
                    child.get("type") == "text"
                    and merged
                    and merged[-1].get("type") == "text"
                    and child.get("marks") == merged[-1].get("marks")
                ):
                    merged[-1]["text"] += child["text"]
                else:
                    merged.append(child)
            node["content"] = merged
    return body


def _value(block: Block | None) -> document.Json | None:
    if block is None:
        return None
    return {"type": document.LIVING_BLOCK} if block.living else _body(block)


def _preview(block: Block | None) -> RevisionBlockPreview | None:
    if block is None or block.living:
        return None
    checked = block.body.attributes.get("checked") if block.body.tag == "checkListItem" else None
    return RevisionBlockPreview(
        type=block.body.tag,
        text=document.node_text(block.body),
        checked=checked in (True, "true") if checked is not None else None,
    )


def _ordered_ids(before: dict[str, Block], after: dict[str, Block]) -> Iterator[str]:
    """Anchor removed blocks to their next surviving block in the older version."""
    removed: dict[str, list[str]] = {}
    pending: list[str] = []
    for block_id in before:
        if block_id not in after:
            pending.append(block_id)
        elif pending:
            removed[block_id], pending = pending, []
    for block_id in after:
        yield from removed.get(block_id, ())
        yield block_id
    yield from pending


def compare(
    old_state: bytes | None,
    new_state: bytes | None,
    *,
    old_version: int,
    new_version: int,
    history: Sequence[Checkpoint],
    final_author: RevisionChangeAuthor,
    reverse: bool = False,
    can_restore: bool = False,
) -> list[RevisionBlockChange]:
    old_layout = _layout(document.load(old_state))
    new_layout = _layout(document.load(new_state))
    old, new = old_layout.blocks, new_layout.blocks
    changes: set[str] = set()
    authors: dict[str, RevisionChangeAuthor] = {}
    for block_id in old.keys() | new.keys():
        left, right = old.get(block_id), new.get(block_id)
        if (left and left.living) or (right and right.living):
            continue
        if _value(left) != _value(right):
            changes.add(block_id)

    unknown = RevisionChangeAuthor(name=None, agent=None, at=final_author.at)
    # A skipped transition could supersede any earlier attribution.
    if changes and len(history) <= MAX_COMPARISON_CHECKPOINTS:
        previous, previous_version = old_layout, old_version

        def attribute(layout: Layout, version: int, author: RevisionChangeAuthor) -> None:
            nonlocal previous, previous_version
            if version != previous_version + 1:
                # A missing version may contain edits the viewer cannot compare.
                authors.clear()
                author = RevisionChangeAuthor(name=None, agent=None, at=author.at)
            for key in changes:
                if _value(previous.blocks.get(key)) != _value(layout.blocks.get(key)):
                    authors[key] = author
            previous, previous_version = layout, version

        for version, state, author in history:
            layout = new_layout if version == new_version else _layout(document.load(state))
            attribute(layout, version, author)
        if previous_version < new_version:
            attribute(new_layout, new_version, final_author)

    before, after = (new, old) if reverse else (old, new)
    rows = []
    for block_id in _ordered_ids(before, after):
        left, right = before.get(block_id), after.get(block_id)
        if (left and left.living) or (right and right.living):
            continue
        row = RevisionBlockChange(
            id=block_id,
            kind="same",
            before=_preview(left),
            after=_preview(right),
        )
        if block_id in changes:
            row.kind = "added" if left is None else "removed" if right is None else "changed"
            row.author = authors.get(block_id, unknown)
            row.can_restore = can_restore and not reverse and left is not None
        rows.append(row)
    return rows


def _block_body(container: XmlElement) -> XmlElement | None:
    if container.tag == "blockContainer":
        return next((child for child in container.children if isinstance(child, XmlElement)), None)
    return None


@dataclass
class RestorePlan:
    parent: Parent
    index: int
    create_group: bool = False


def _group_start(owner: Parent) -> RestorePlan:
    for child in owner.children:
        if isinstance(child, XmlElement) and child.tag == "blockGroup":
            return RestorePlan(child, 0)
    index = 0 if isinstance(owner, XmlFragment) else len(owner.children)
    return RestorePlan(owner, index, create_group=True)


def _parent_start(original: Parent, after: Layout) -> RestorePlan | None:
    if isinstance(original, XmlFragment):
        return RestorePlan(after.root, 0)
    if (key := _node_key(original)) is not None and (parent := after.nodes.get(key)) is not None:
        return RestorePlan(parent, 0)
    if original.tag == "blockGroup":
        owner = original.parent
        if isinstance(owner, XmlFragment):
            return _group_start(after.root)
        if (
            isinstance(owner, XmlElement)
            and (key := _node_key(owner)) is not None
            and (parent := after.nodes.get(key)) is not None
            and not document.is_living_container(parent)
        ):
            return _group_start(parent)
    return None


def _deleted_block_position(source: Block, after: Layout) -> RestorePlan:
    original = source.container.parent
    assert isinstance(original, XmlElement | XmlFragment)
    start = _parent_start(original, after)
    if start is not None and start.create_group:
        return start

    preceding = []
    for sibling in original.children:
        if isinstance(sibling, XmlElement):
            if sibling == source.container:
                break
            if (key := _node_key(sibling)) is not None:
                preceding.append(key)
    for key in reversed(preceding):
        if (sibling := after.nodes.get(key)) is None:
            continue
        parent = sibling.parent
        if isinstance(parent, XmlElement | XmlFragment) and (
            start is None or parent == start.parent
        ):
            index = next(i for i, child in enumerate(parent.children) if child == sibling)
            return RestorePlan(parent, index + 1)
    return start if start is not None else _group_start(after.root)


def without_generated(state: bytes | None) -> Doc:
    """Load a revision with its living blocks waiting for a refresh."""
    doc = document.load(state)
    document.blank_living_blocks(doc)
    return doc


def restore_document(doc: Doc, state: bytes, *, require_missing: bool = False) -> None:
    """Restore a revision as an in-place edit of the current document."""
    source = without_generated(state)
    if require_missing and _layout(source).blocks.keys() <= _layout(doc).blocks.keys():
        raise ApiError(
            409,
            "page.revision_already_present",
            "The page already contains the revision's blocks.",
        )
    document.replace_content(doc, document.to_json(source))


def restore(doc: Doc, state: bytes, block_id: str) -> bool:
    """Restore one block from a revision."""
    before = _layout(document.load(state))
    source = before.blocks.get(block_id)
    if source is None or source.living:
        raise ApiError(404, "page.revision_block_not_found", "Block not found in this version.")

    after = _layout(doc)
    target = after.blocks.get(block_id)
    if target is not None and target.living:
        raise ApiError(409, "page.revision_block_unavailable", "This block cannot be restored.")
    body = _body(source)
    if target is not None and _body(target) == body:
        return False

    with doc.transaction():
        if target is not None:
            index = next(
                i for i, child in enumerate(target.container.children) if child == target.body
            )
            del target.container.children[index]
            document.insert_node(target.container, index, body)
        else:
            plan = _deleted_block_position(source, after)
            value = {
                "type": "blockContainer",
                "attrs": dict(source.container.attributes),
                "content": [body],
            }
            if plan.create_group:
                value = {"type": "blockGroup", "content": [value]}
            document.insert_node(plan.parent, plan.index, value)
    return True
