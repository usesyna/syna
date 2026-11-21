"""Block comparison and selective restoration of document versions."""

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from syna.errors import ApiError
from syna.pages import document
from syna.pages.schemas import RevisionBlockChange, RevisionBlockPreview, RevisionChangeAuthor

type Path = tuple[tuple[str, str | int], ...]
type SiblingKey = tuple[str, str]
type Checkpoint = tuple[int, bytes, RevisionChangeAuthor]
type Parent = XmlElement | XmlFragment

MAX_COMPARISON_CHECKPOINTS = 8


@dataclass
class Block:
    container: XmlElement
    body: XmlElement
    path: Path
    index: int

    @property
    def living(self) -> bool:
        return self.body.tag == document.LIVING_BLOCK


@dataclass
class Layout:
    blocks: dict[str, Block]
    parents: dict[Path, Parent]
    siblings: dict[SiblingKey, Path]


def _parent_identity(path: Path) -> Path:
    # An anonymous group is identified by its nearest ancestor with an ID.
    for index in range(len(path) - 1, -1, -1):
        if isinstance(path[index][1], str):
            return path[index:]
    return path


def _layout(doc: Doc) -> Layout:
    blocks: dict[str, Block] = {}
    parents: dict[Path, Parent] = {}
    siblings: dict[SiblingKey, Path] = {}

    def visit(parent: Parent, path: Path) -> None:
        parents[path] = parent
        identity = _parent_identity(path)
        positions: dict[str, int] = defaultdict(int)
        for index, child in enumerate(parent.children):
            if not isinstance(child, XmlElement):
                continue
            position = positions[child.tag]
            positions[child.tag] += 1
            sibling = _sibling_key(child)
            if sibling is not None:
                siblings.setdefault(sibling, identity)
            key = sibling[1] if sibling is not None else position
            child_path = (*path, (child.tag, key))
            if child.tag != "blockContainer":
                visit(child, child_path)
                continue
            body = _block_body(child)
            if body is None:
                continue
            if isinstance(key, str):
                blocks.setdefault(key, Block(child, body, path, index))
            if body.tag == document.LIVING_BLOCK:
                continue
            # A block's body is independent of its nested blocks.
            for group in child.children:
                if isinstance(group, XmlElement) and group.tag == "blockGroup":
                    visit(group, (*child_path, ("blockGroup", 0)))

    visit(doc.get(document.FRAGMENT, type=XmlFragment), ())
    return Layout(blocks, parents, siblings)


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


def _stable_siblings(old: list[SiblingKey], new: list[SiblingKey]) -> Iterator[SiblingKey]:
    """Find a longest increasing subsequence of the old positions in the new order."""
    positions = {key: index for index, key in enumerate(old)}
    tails: list[int] = []
    previous = [-1] * len(old)
    for key in new:
        position = positions[key]
        length = bisect_left(tails, position)
        if length:
            previous[position] = tails[length - 1]
        if length == len(tails):
            tails.append(position)
        else:
            tails[length] = position
    position = tails[-1]
    while position != -1:
        yield old[position]
        position = previous[position]


def _moved(before: Layout, after: Layout) -> set[str]:
    shared = before.siblings.keys() & after.siblings.keys()
    moved = {key for key in shared if before.siblings[key] != after.siblings[key]}
    # Compare all surviving siblings under each parent, including structural nodes.
    stationary = shared - moved
    groups: dict[Path, tuple[list[SiblingKey], list[SiblingKey]]] = {}
    for side, layout in enumerate((before, after)):
        for key, parent in layout.siblings.items():
            if key in stationary:
                groups.setdefault(parent, ([], []))[side].append(key)
    for old, new in groups.values():
        if old != new:
            moved.update(set(old).difference(_stable_siblings(old, new)))
    return {
        key
        for tag, key in moved
        if tag == "blockContainer"
        and (left := before.blocks.get(key)) is not None
        and (right := after.blocks.get(key)) is not None
        and not left.living
        and not right.living
    }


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
    moved = _moved(old_layout, new_layout)
    body_changes: set[str] = set()
    authors: dict[str, RevisionChangeAuthor] = {}
    for block_id in old.keys() | new.keys():
        left, right = old.get(block_id), new.get(block_id)
        if (left and left.living) or (right and right.living):
            continue
        if _value(left) != _value(right):
            body_changes.add(block_id)
    changes = body_changes | moved

    unknown = RevisionChangeAuthor(name=None, agent=None, at=final_author.at)
    # A skipped transition could supersede any earlier attribution.
    if changes and len(history) <= MAX_COMPARISON_CHECKPOINTS:
        previous, previous_version = old_layout, old_version

        def attribute(layout: Layout, version: int, author: RevisionChangeAuthor) -> None:
            nonlocal previous, previous_version
            if version != previous_version + 1:
                # A missing version may contain edits the viewer cannot compare.
                author = RevisionChangeAuthor(name=None, agent=None, at=author.at)
            if moved:
                for key in moved & _moved(previous, layout):
                    authors[key] = author
            for key in body_changes:
                if _value(previous.blocks.get(key)) != _value(layout.blocks.get(key)):
                    authors[key] = author
            previous, previous_version = layout, version

        for version, state, author in history:
            layout = new_layout if version == new_version else _layout(document.load(state))
            attribute(layout, version, author)
        if previous_version < new_version:
            attribute(new_layout, new_version, final_author)

    before, after = (new, old) if reverse else (old, new)
    placement = RestorePlacement(old_layout, new_layout) if can_restore and not reverse else None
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
            moved=block_id in moved,
        )
        if block_id in changes:
            row.kind = "added" if left is None else "removed" if right is None else "changed"
            row.author = authors.get(block_id, unknown)
            if placement is not None and left is not None:
                row.can_restore = (
                    placement.plan(left, right, moved=row.moved, changed=block_id in body_changes)
                    is not None
                )
        rows.append(row)
    return rows


def _block_body(container: XmlElement) -> XmlElement | None:
    if container.tag == "blockContainer":
        return next((child for child in container.children if isinstance(child, XmlElement)), None)
    return None


def _sibling_key(node: XmlElement | XmlText) -> SiblingKey | None:
    if isinstance(node, XmlElement) and isinstance(key := node.attributes.get("id"), str) and key:
        return node.tag, key
    return None


def _insertion_points(before: Parent, after: Parent) -> list[int]:
    """Index after the nearest surviving previous sibling at each old position."""
    positions = {
        key: index + 1
        for index, child in enumerate(after.children)
        if (key := _sibling_key(child)) is not None
    }
    points = []
    index = 0
    for child in before.children:
        points.append(index)
        if (key := _sibling_key(child)) is not None:
            index = positions.get(key, index)
    return points


@dataclass
class RestorePlan:
    parent: Parent
    index: int
    create_group: bool = False


@dataclass
class RestorePlacement:
    before: Layout
    after: Layout
    insertion_points: dict[Path, list[int]] = field(default_factory=dict)

    def plan(
        self, source: Block, target: Block | None, *, moved: bool, changed: bool
    ) -> RestorePlan | None:
        if moved or not changed:
            return None
        if target is not None:
            index = next(
                i
                for i, child in enumerate(target.container.children)
                if isinstance(child, XmlElement)
            )
            return RestorePlan(target.container, index)

        path = source.path
        if (parent := self.after.parents.get(path)) is not None:
            if path not in self.insertion_points:
                self.insertion_points[path] = _insertion_points(self.before.parents[path], parent)
            return RestorePlan(parent, self.insertion_points[path][source.index])

        # An empty document or a surviving block can lose its optional group.
        root = self.after.parents[()]
        if path == (("blockGroup", 0),) and not len(root.children):
            return RestorePlan(root, 0, create_group=True)
        if len(path) >= 2 and path[-1] == ("blockGroup", 0) and path[-2][0] == "blockContainer":
            owner = self.after.blocks.get(str(path[-2][1]))
            if owner is not None and not owner.living and owner.path == path[:-2]:
                return RestorePlan(
                    owner.container, len(owner.container.children), create_group=True
                )
        return None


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
    changed = target is None or _body(target) != body
    moved = changed and target is not None and block_id in _moved(before, after)
    plan = RestorePlacement(before, after).plan(source, target, moved=moved, changed=changed)
    if plan is None:
        if not changed:
            return False
        raise ApiError(
            409,
            "page.revision_block_position",
            "The original position of this block is no longer available.",
        )

    with doc.transaction():
        if target is not None:
            del plan.parent.children[plan.index]
            value = body
        else:
            value = {
                "type": "blockContainer",
                "attrs": dict(source.container.attributes),
                "content": [body],
            }
            if plan.create_group:
                value = {"type": "blockGroup", "content": [value]}
        document.insert_node(plan.parent, plan.index, value)
    return True
