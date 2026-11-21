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
            body = _block_body(child)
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


def _block_body(container: XmlElement) -> XmlElement | None:
    if container.tag == "blockContainer":
        return next((child for child in container.children if isinstance(child, XmlElement)), None)
    return None


def _position_unavailable() -> ApiError:
    return ApiError(
        409,
        "page.revision_block_position",
        "The original position of this block is no longer available.",
    )


def _sibling_heading(node: XmlElement | XmlText) -> tuple[str, int] | None:
    if not isinstance(node, XmlElement) or (body := _block_body(node)) is None:
        return None
    key = node.attributes.get("id")
    rank = _heading(body)
    return (key, rank) if isinstance(key, str) and rank is not None else None


def _insert_at(
    source: Block,
    source_parent: XmlElement | XmlFragment,
    parent: BlockParent,
    siblings: list[XmlElement | XmlText],
) -> int | None:
    positions = {
        (child.tag, key): index
        for index, child in enumerate(siblings)
        if isinstance(child, XmlElement) and isinstance(key := child.attributes.get("id"), str)
    }
    level = _heading(source.body)
    headings: list[tuple[str, int]] = []
    valid = set()
    for index in range(len(siblings) + 1):
        section = tuple(key for key, rank in headings if level is None or rank < level)
        if (*parent.headings, *section) == source.headings:
            valid.add(index)
        if index < len(siblings) and (heading := _sibling_heading(siblings[index])) is not None:
            _trim_headings(headings, heading[1])
            headings.append(heading)

    for child in reversed(list(source_parent.children)[: source.index]):
        if isinstance(child, XmlElement) and isinstance(key := child.attributes.get("id"), str):
            position = positions.get((child.tag, key))
            if position is not None and position + 1 in valid:
                return position + 1
    for heading_id in reversed(source.headings):
        position = positions.get(("blockContainer", heading_id))
        if position is not None and position + 1 in valid:
            return position + 1
    if 0 in valid:
        return 0
    return None


def _restore_place(
    source: Block,
    old_parent: BlockParent,
    target: Block | None,
    current: dict[str, Block],
    parents: dict[Path, BlockParent],
) -> tuple[BlockParent, int]:
    parent = parents.get(source.path)
    if parent is not None:
        siblings = list(parent.node.children)
        if target is not None and target.path == source.path:
            del siblings[target.index]
        index = _insert_at(source, old_parent.node, parent, siblings)
        if index is not None:
            return parent, index
    else:
        nested = _restore_nested_parent(source, current)
        if nested is not None:
            return nested, 0

    for heading_id in reversed(source.headings):
        heading = current.get(heading_id)
        if heading is not None and _heading(heading.body) is not None:
            if target is not None and heading.path[: len(target.path) + 1] == (
                *target.path,
                ("blockContainer", target.id),
            ):
                continue
            parent = parents[heading.path]
            index = heading.index + 1
            if target is not None and target.path == heading.path and target.index < index:
                index -= 1
            return parent, index

    root = parents[()]
    if group := parents.get((("blockGroup", 0),)):
        return group, 0
    if len(root.node.children):
        return root, 0
    return BlockParent(root.node.children.append(XmlElement("blockGroup")), ()), 0


def _restore_nested_parent(source: Block, current: dict[str, Block]) -> BlockParent | None:
    if len(source.path) >= 2 and source.path[-1] == ("blockGroup", 0):
        owner = current.get(str(source.path[-2][1]))
        if owner and not owner.living and owner.path == source.path[:-2]:
            headings = owner.headings
            if _heading(owner.body) is not None:
                headings = (*headings, owner.id)
            if headings == source.headings:
                group = owner.container.children.append(XmlElement("blockGroup"))
                return BlockParent(group, headings)
    return None


def _replace_body(container: document.Json, body: document.Json) -> None:
    children = container["content"]
    index = next(i for i, child in enumerate(children) if child["type"] != "text")
    children[index] = body


def _restore_block(
    doc: Doc,
    source: Block,
    old_parent: BlockParent,
    current: dict[str, Block],
    parents: dict[Path, BlockParent],
) -> bool:
    target = current.get(source.id)
    body = _body(source)
    if target is not None and target.living:
        raise ApiError(409, "page.revision_block_unavailable", "This block cannot be restored.")
    with doc.transaction():
        if target is not None and source.path[: len(target.path) + 1] == (
            *target.path,
            ("blockContainer", source.id),
        ):
            raise _position_unavailable()
        parent, index = _restore_place(source, old_parent, target, current, parents)
        if target is None:
            value = {
                "type": "blockContainer",
                "attrs": dict(source.container.attributes),
                "content": [body],
            }
        else:
            same_body = _body(target) == body
            target_parent = parents[target.path]
            if target_parent is parent and target.index == index:
                if same_body:
                    return False
                body_index = next(
                    i
                    for i, child in enumerate(target.container.children)
                    if isinstance(child, XmlElement)
                )
                del target.container.children[body_index]
                document.insert_node(target.container, body_index, body)
                return True
            value = document.node_json(target.container)
            if not same_body:
                _replace_body(value, body)
            del target_parent.node.children[target.index]
        document.insert_node(parent.node, index, value)
        return True


def _section_end(siblings: list[XmlElement | XmlText], heading: Block) -> int:
    level = _heading(heading.body)
    if level is None:
        raise _position_unavailable()
    for index in range(heading.index + 1, len(siblings)):
        following = _sibling_heading(siblings[index])
        if following is not None and following[1] <= level:
            return index
    return len(siblings)


def _structural_children(node: document.Json) -> list[document.Json]:
    children = node.get("content", [])
    if node["type"] == "blockContainer":
        return children[1:] if children and children[0]["type"] != document.LIVING_BLOCK else []
    return children


def _node_key(node: document.Json) -> tuple[str, str] | None:
    key = node.get("attrs", {}).get("id")
    return (node["type"], key) if isinstance(key, str) else None


def _section_keys(nodes: list[document.Json]) -> set[tuple[str, str]]:
    keys = set()
    for node in nodes:
        if key := _node_key(node):
            keys.add(key)
        keys.update(_section_keys(_structural_children(node)))
    return keys


def _later_additions(
    nodes: list[document.Json], restored: set[tuple[str, str]]
) -> Iterator[document.Json]:
    for node in nodes:
        tag = node["type"]
        children = _structural_children(node)
        if _node_key(node) in restored or tag == "blockGroup":
            yield from _later_additions(children, restored)
        elif tag == document.COLUMN_LIST:
            columns = [
                {**column, "content": list(_later_additions(column.get("content", []), restored))}
                for column in children
            ]
            if all(column["content"] and _node_key(column) not in restored for column in columns):
                yield {**node, "content": columns}
            else:
                for column in columns:
                    yield from column["content"]
        elif tag == document.COLUMN:
            yield from _later_additions(children, restored)
        elif tag == "blockContainer" and children:
            nested = list(_later_additions(children, restored))
            group = [{"type": "blockGroup", "content": nested}] if nested else []
            yield {**node, "content": [node["content"][0], *group]}
        else:
            yield node


def _restore_section(
    doc: Doc,
    source: Block,
    old_parent: BlockParent,
    current: dict[str, Block],
    parents: dict[Path, BlockParent],
) -> bool:
    original = list(old_parent.node.children)
    end = _section_end(original, source)
    restored = [
        document.node_json(child)
        for child in original[source.index : end]
        if isinstance(child, XmlElement)
    ]
    restored_keys = _section_keys(restored)
    with doc.transaction():
        target = current.get(source.id)
        if target is None:
            parent, start = _restore_place(source, old_parent, None, current, parents)
            stop = start
        else:
            parent = parents[target.path]
            start = target.index
            stop = _section_end(list(parent.node.children), target)
        siblings = list(parent.node.children)
        existing = [
            document.node_json(child)
            for child in siblings[start:stop]
            if isinstance(child, XmlElement)
        ]
        replacement = [*restored, *_later_additions(existing, restored_keys)]
        if replacement == existing:
            return False
        outside = _section_keys(document.to_json(doc)["content"]) - _section_keys(existing)
        if restored_keys & outside:
            # A section can only be replaced as a whole without duplicating its blocks.
            raise _position_unavailable()

        del parent.node.children[start:stop]
        for index, node in enumerate(replacement, start):
            document.insert_node(parent.node, index, node)
        return True


def restore(doc: Doc, state: bytes, block_id: str, *, section: bool) -> bool:
    """Restore a single block or replace a heading's section with a revision."""
    historical = document.load(state)
    old, old_parents = _layout(historical)
    source = old.get(block_id)
    if source is None or source.living:
        raise ApiError(404, "page.revision_block_not_found", "Block not found in this version.")

    current, parents = _layout(doc)
    old_parent = old_parents[source.path]
    if section:
        if _heading(source.body) is None:
            raise ApiError(
                409, "page.revision_not_heading", "Select a heading to restore a section."
            )
        document.blank_living_blocks(historical)
        return _restore_section(doc, source, old_parent, current, parents)
    return _restore_block(doc, source, old_parent, current, parents)
