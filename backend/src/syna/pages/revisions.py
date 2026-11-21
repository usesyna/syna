"""Block comparison and selective restoration of document versions."""

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from syna.errors import ApiError
from syna.pages import document
from syna.pages.schemas import RevisionBlockChange, RevisionBlockPreview, RevisionChangeAuthor

type Path = tuple[tuple[str, str | int], ...]
type Checkpoint = tuple[int, bytes, RevisionChangeAuthor]

MAX_COMPARISON_CHECKPOINTS = 8


@dataclass
class Block:
    container: XmlElement
    body: XmlElement
    path: Path
    index: int
    id: str
    headings: tuple[str, ...]

    @property
    def living(self) -> bool:
        return self.body.tag == document.LIVING_BLOCK

    @property
    def location(self) -> tuple[Path, tuple[str, ...]]:
        return self.path, self.headings


@dataclass
class BlockParent:
    node: XmlElement | XmlFragment
    headings: tuple[str, ...]


def _layout(doc: Doc) -> tuple[dict[str, Block], dict[Path, BlockParent]]:
    blocks: dict[str, Block] = {}
    parents: dict[Path, BlockParent] = {}

    def visit(parent: XmlElement | XmlFragment, path: Path, inherited: tuple[str, ...]) -> None:
        parents[path] = BlockParent(parent, inherited)
        positions: dict[str, int] = defaultdict(int)
        headings: list[tuple[str, int]] = []
        for index, child in enumerate(parent.children):
            if not isinstance(child, XmlElement):
                continue
            position = positions[child.tag]
            positions[child.tag] += 1
            block_id = child.attributes.get("id")
            key = block_id if isinstance(block_id, str) and block_id else position
            child_path = (*path, (child.tag, key))
            section = (*inherited, *(heading for heading, _ in headings))
            if child.tag != "blockContainer":
                visit(child, child_path, section)
                continue
            body = next((node for node in child.children if isinstance(node, XmlElement)), None)
            if body is None:
                continue
            if isinstance(key, str):
                if (level := _heading(body)) is not None:
                    _trim_headings(headings, level)
                    section = (*inherited, *(heading for heading, _ in headings))
                    headings.append((key, level))
                blocks.setdefault(key, Block(child, body, path, index, key, section))
            if body.tag == document.LIVING_BLOCK:
                continue
            # A block's body is independent of its nested blocks.
            for group in child.children:
                if isinstance(group, XmlElement) and group.tag == "blockGroup":
                    nested_section = (*inherited, *(heading for heading, _ in headings))
                    visit(group, (*child_path, ("blockGroup", 0)), nested_section)

    visit(doc.get(document.FRAGMENT, type=XmlFragment), (), ())
    return blocks, parents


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


def _heading(body: XmlElement) -> int | None:
    if body.tag != "heading":
        return None
    try:
        return int(body.attributes.get("level") or 1)
    except (TypeError, ValueError):
        return 1


def _trim_headings(headings: list[tuple[str, int]], level: int) -> None:
    while headings and headings[-1][1] >= level:
        headings.pop()


def _stable_siblings(old: list[str], new: list[str]) -> Iterator[str]:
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


def _moved(before: dict[str, Block], after: dict[str, Block]) -> set[str]:
    shared = {
        key
        for key in before.keys() & after.keys()
        if not before[key].living and not after[key].living
    }
    moved = {key for key in shared if before[key].location != after[key].location}
    # Compare the order of surviving siblings in each section. Insertions, removals
    # and blocks that changed sections do not shift the surviving blocks' positions.
    stationary = shared - moved
    groups: dict[tuple[Path, tuple[str, ...]], tuple[list[str], list[str]]] = {}
    for side, blocks in enumerate((before, after)):
        for key, block in blocks.items():
            if key in stationary:
                groups.setdefault(block.location, ([], []))[side].append(key)
    for old, new in groups.values():
        if old != new:
            moved.update(set(old).difference(_stable_siblings(old, new)))
    return moved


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
    old, _ = _layout(document.load(old_state))
    new, _ = _layout(document.load(new_state))
    moved = _moved(old, new)
    body_changes: set[str] = set()
    section_changes: set[str] = set()
    authors: dict[str, RevisionChangeAuthor] = {}
    for block_id in old.keys() | new.keys():
        left, right = old.get(block_id), new.get(block_id)
        if (left and left.living) or (right and right.living):
            continue
        if _value(left) != _value(right):
            body_changes.add(block_id)
            if left is not None and (right is None or left.location == right.location):
                section_changes.add(block_id)
    changes = body_changes | moved

    unknown = RevisionChangeAuthor(name=None, agent=None, at=final_author.at)
    # A skipped transition could supersede any earlier attribution.
    if changes and len(history) <= MAX_COMPARISON_CHECKPOINTS:
        previous, previous_version = old, old_version

        def attribute(blocks: dict[str, Block], version: int, author: RevisionChangeAuthor) -> None:
            nonlocal previous, previous_version
            if version != previous_version + 1:
                # A missing version may contain edits the viewer cannot compare.
                author = RevisionChangeAuthor(name=None, agent=None, at=author.at)
            if moved:
                for key in moved & _moved(previous, blocks):
                    authors[key] = author
            for key in body_changes:
                if _value(previous.get(key)) != _value(blocks.get(key)):
                    authors[key] = author
            previous, previous_version = blocks, version

        for version, state, author in history:
            blocks = new if version == new_version else _layout(document.load(state))[0]
            attribute(blocks, version, author)
        if previous_version < new_version:
            attribute(new, new_version, final_author)

    before, after = (new, old) if reverse else (old, new)
    restorable = changes & before.keys() if can_restore else set()
    sections: set[str] = set()
    for block_id in section_changes & restorable:
        block = before[block_id]
        sections.update(block.headings)
        if _heading(block.body) is not None:
            sections.add(block_id)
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
            can_restore_section=block_id in sections,
        )
        if block_id in changes:
            row.kind = "added" if left is None else "removed" if right is None else "changed"
            row.author = authors.get(block_id, unknown)
            row.can_restore = block_id in restorable
        rows.append(row)
    return rows


def _section(blocks: dict[str, Block], heading: Block) -> Iterator[Block]:
    if _heading(heading.body) is None:
        raise ApiError(409, "page.revision_not_heading", "Select a heading to restore a section.")
    for block in blocks.values():
        if block.id == heading.id or heading.id in block.headings:
            yield block


def _insert_at(
    source: Block,
    source_parent: XmlElement | XmlFragment,
    parent: BlockParent,
    siblings: list[XmlElement | XmlText],
    old: dict[str, Block],
    updated: dict[str, Block],
    moved: set[str],
) -> int:
    current = {
        child.attributes.get("id"): index
        for index, child in enumerate(siblings)
        if isinstance(child, XmlElement) and child.attributes.get("id")
    }
    original = list(source_parent.children)
    is_heading = _heading(source.body) is not None
    valid_positions = _valid_positions(parent, siblings, source, updated)

    def anchor(candidates: list[XmlElement | XmlText], offset: int) -> int | None:
        for child in candidates:
            if (
                isinstance(child, XmlElement)
                and (key := child.attributes.get("id")) in current
                and key in old
                and key in updated
                and key not in moved
                and old[key].location == updated[key].location
                and (is_heading or old[key].location == source.location)
                and (position := current[key] + offset) in valid_positions
            ):
                return position
        return None

    previous = anchor(original[: source.index][::-1], 1)
    if previous is not None:
        return previous
    following = anchor(original[source.index + 1 :], 0)
    if following is not None:
        return following
    original_index = min(source.index, len(siblings))
    if is_heading and original_index in valid_positions:
        return original_index
    # The section starts at its heading, or at the start of this block group.
    boundary = next(
        (current[heading] + 1 for heading in reversed(source.headings) if heading in current), 0
    )
    if boundary in valid_positions:
        return boundary
    raise _position_unavailable()


def _valid_positions(
    parent: BlockParent,
    siblings: list[XmlElement | XmlText],
    source: Block,
    blocks: dict[str, Block],
) -> set[int]:
    level = _heading(source.body)
    headings: list[tuple[str, int]] = []
    valid = set()

    def matches() -> bool:
        section = tuple(key for key, rank in headings if level is None or rank < level)
        return (*parent.headings, *section) == source.headings

    for index, child in enumerate(siblings):
        if matches():
            valid.add(index)
        if isinstance(child, XmlElement) and child.tag == "blockContainer":
            block = blocks.get(child.attributes.get("id"))
            if block is not None and (rank := _heading(block.body)) is not None:
                _trim_headings(headings, rank)
                headings.append((block.id, rank))
    if matches():
        valid.add(len(siblings))
    return valid


def _position_unavailable() -> ApiError:
    return ApiError(
        409,
        "page.revision_block_position",
        "The original position of this block is no longer available.",
    )


def restore(doc: Doc, state: bytes, block_id: str, *, section: bool) -> bool:
    """Restore a block at its old position, or restore bodies within a heading's section."""
    old, old_parents = _layout(document.load(state))
    source = old.get(block_id)
    if source is None or source.living:
        raise ApiError(404, "page.revision_block_not_found", "Block not found in this version.")

    selection = _section(old, source) if section else [source]
    current, parents = _layout(doc)
    moved = _moved(old, current)
    changed = False
    with doc.transaction():
        for block in selection:
            if block.living:
                continue
            target = current.get(block.id)
            body = _body(block)
            if target is not None and section and target.location != block.location:
                # A block now living elsewhere belongs to its current section.
                continue
            if target is not None and target.living:
                raise ApiError(
                    409, "page.revision_block_unavailable", "This block cannot be restored."
                )
            if target is not None and (section or block.id not in moved):
                if _body(target) == body:
                    continue
                body_index = next(
                    i
                    for i, child in enumerate(target.container.children)
                    if isinstance(child, XmlElement)
                )
                heading_changed = _heading(target.body) != _heading(block.body)
                del target.container.children[body_index]
                target.body = document.insert_node(target.container, body_index, body)
                if section and heading_changed:
                    current, parents = _layout(doc)
            else:
                parent = parents.get(block.path)
                if parent is None and block.path == (("blockGroup", 0),):
                    group = parents[()].node.children.append(XmlElement("blockGroup"))
                    parent = BlockParent(group, ())
                if parent is None and len(block.path) >= 2 and block.path[-1] == ("blockGroup", 0):
                    owner = current.get(str(block.path[-2][1]))
                    if owner and not owner.living and owner.path == block.path[:-2]:
                        group = owner.container.children.append(XmlElement("blockGroup"))
                        headings = owner.headings
                        if _heading(owner.body) is not None:
                            headings = (*headings, owner.id)
                        parent = BlockParent(group, headings)
                heading_available = all(
                    (heading := current.get(key)) is not None
                    and heading.location == old[key].location
                    and _heading(heading.body) is not None
                    for key in block.headings
                )
                if (
                    parent is None
                    or not heading_available
                    or (
                        target is not None
                        and block.path[: len(target.path) + 1]
                        == (*target.path, ("blockContainer", block.id))
                    )
                ):
                    raise _position_unavailable()
                same_parent = target is not None and target.path == block.path
                siblings = list(parent.node.children)
                if same_parent:
                    assert target is not None
                    del siblings[target.index]
                index = _insert_at(
                    block, old_parents[block.path].node, parent, siblings, old, current, moved
                )
                if (
                    target is not None
                    and target.location == block.location
                    and index == target.index
                ):
                    continue
                parents[block.path] = parent
                if target is None:
                    value = {
                        "type": "blockContainer",
                        "attrs": dict(block.container.attributes),
                        "content": [body],
                    }
                else:
                    value = document.node_json(target.container)
                    body_index = next(
                        i for i, child in enumerate(value["content"]) if child["type"] != "text"
                    )
                    if _body(target) != body:
                        value["content"][body_index] = body
                    target_parent = parents[target.path]
                    del target_parent.node.children[target.index]
                container = document.insert_node(parent.node, index, value)
                child = container.children[0]
                assert isinstance(child, XmlElement)
                current[block.id] = Block(
                    container, child, block.path, index, block.id, block.headings
                )
                if section and _heading(child) is not None:
                    current, parents = _layout(doc)
            changed = True
    return changed
