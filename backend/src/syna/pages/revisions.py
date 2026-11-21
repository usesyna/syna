"""Block comparison and selective restoration of document versions."""

from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass

from pycrdt import Doc, XmlElement, XmlFragment

from syna.errors import ApiError
from syna.pages import document
from syna.pages.schemas import RevisionBlockChange, RevisionBlockPreview, RevisionChangeAuthor

type Path = tuple[tuple[str, str | int], ...]


@dataclass
class Block:
    container: XmlElement
    body: XmlElement
    path: Path
    index: int
    id: str

    @property
    def living(self) -> bool:
        return self.body.tag == document.LIVING_BLOCK


def _layout(doc: Doc) -> tuple[dict[str, Block], dict[Path, XmlElement | XmlFragment]]:
    blocks: dict[str, Block] = {}
    parents: dict[Path, XmlElement | XmlFragment] = {}

    def visit(parent: XmlElement | XmlFragment, path: Path) -> None:
        parents[path] = parent
        positions: dict[str, int] = defaultdict(int)
        for index, child in enumerate(parent.children):
            if not isinstance(child, XmlElement):
                continue
            position = positions[child.tag]
            positions[child.tag] += 1
            block_id = child.attributes.get("id")
            key = block_id if isinstance(block_id, str) and block_id else position
            child_path = (*path, (child.tag, key))
            if child.tag != "blockContainer":
                visit(child, child_path)
                continue
            body = next((node for node in child.children if isinstance(node, XmlElement)), None)
            if body is None:
                continue
            if isinstance(key, str):
                blocks.setdefault(key, Block(child, body, path, index, key))
            if body.tag == document.LIVING_BLOCK:
                continue
            # A block's body is independent of its nested blocks.
            for group in child.children:
                if isinstance(group, XmlElement) and group.tag == "blockGroup":
                    visit(group, (*child_path, ("blockGroup", 0)))

    visit(doc.get(document.FRAGMENT, type=XmlFragment), ())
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


def _heading(block: Block) -> int | None:
    if block.body.tag != "heading":
        return None
    try:
        return int(block.body.attributes.get("level", 1))
    except (TypeError, ValueError):
        return 1


def _sections(blocks: dict[str, Block], changed: set[str]) -> set[str]:
    """Headings with a restorable change under them, including nested blocks."""
    headings: dict[Path, list[tuple[str, int]]] = defaultdict(list)
    sections: set[str] = set()
    for block in blocks.values():
        if (level := _heading(block)) is not None:
            stack = headings[block.path]
            while stack and stack[-1][1] >= level:
                stack.pop()
            stack.append((block.id, level))
        if block.id in changed:
            for depth in range(len(block.path) + 1):
                sections.update(heading for heading, _ in headings.get(block.path[:depth], ()))
    return sections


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


async def compare(
    old_state: bytes | None,
    new_state: bytes | None,
    *,
    history: AsyncIterator[tuple[bytes | None, RevisionChangeAuthor]],
    final_author: RevisionChangeAuthor,
    reverse: bool = False,
    can_restore: bool = False,
) -> list[RevisionBlockChange]:
    old, _ = _layout(document.load(old_state))
    new, _ = _layout(document.load(new_state))
    changes: dict[str, document.Json | None] = {}
    authors: dict[str, RevisionChangeAuthor] = {}
    for block_id in old.keys() | new.keys():
        left, right = old.get(block_id), new.get(block_id)
        if (left and left.living) or (right and right.living):
            continue
        previous = _value(left)
        if previous != _value(right):
            changes[block_id] = previous

    # Attribute each visible change to the last visible checkpoint where its value changed.
    # Unstored edits are represented by the next checkpoint, or by the current page.
    if changes:
        async for state, author in history:
            blocks, _ = _layout(document.load(state))
            for block_id, previous in changes.items():
                value = _value(blocks.get(block_id))
                if previous != value:
                    changes[block_id] = value
                    authors[block_id] = author
        for block_id, previous in changes.items():
            if previous != _value(new.get(block_id)):
                authors[block_id] = final_author

    before, after = (new, old) if reverse else (old, new)
    restorable = changes.keys() & before.keys() if can_restore else set()
    sections = _sections(before, restorable)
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
            can_restore_section=block_id in sections,
        )
        if block_id in changes:
            row.kind = "added" if left is None else "removed" if right is None else "changed"
            row.author = authors.get(block_id, final_author)
            row.can_restore = block_id in restorable
        rows.append(row)
    return rows


def _section(blocks: dict[str, Block], heading: Block) -> Iterator[Block]:
    level = _heading(heading)
    if level is None:
        raise ApiError(409, "page.revision_not_heading", "Select a heading to restore a section.")
    started = False
    for block in blocks.values():
        if not started:
            if block.id == heading.id:
                yield block
                started = True
            continue
        if block.path[: len(heading.path)] != heading.path:
            break
        if block.path == heading.path and (other := _heading(block)) is not None and other <= level:
            break
        yield block


def _insert_at(
    source: Block, source_parent: XmlElement | XmlFragment, parent: XmlElement | XmlFragment
) -> int:
    current = {
        child.attributes.get("id"): index
        for index, child in enumerate(parent.children)
        if isinstance(child, XmlElement) and child.attributes.get("id")
    }
    siblings = list(source_parent.children)

    def anchor(candidates: list) -> int | None:
        for child in candidates:
            if (
                isinstance(child, XmlElement)
                and (index := current.get(child.attributes.get("id"))) is not None
            ):
                return index
        return None

    previous = anchor(siblings[: source.index][::-1])
    if previous is not None:
        return previous + 1
    following = anchor(siblings[source.index + 1 :])
    return following if following is not None else min(source.index, len(parent.children))


def restore(doc: Doc, state: bytes, block_id: str, *, section: bool) -> bool:
    """Restore historical block bodies and reinsert missing blocks at their old anchors."""
    old, old_parents = _layout(document.load(state))
    source = old.get(block_id)
    if source is None or source.living:
        raise ApiError(404, "page.revision_block_not_found", "Block not found in this version.")

    selection = _section(old, source) if section else [source]
    current, parents = _layout(doc)
    changed = False
    with doc.transaction():
        for block in selection:
            if block.living:
                continue
            target = current.get(block.id)
            body = _body(block)
            if target is not None:
                if target.living:
                    raise ApiError(
                        409, "page.revision_block_unavailable", "This block cannot be restored."
                    )
                if _body(target) == body:
                    continue
                body_index = next(
                    i
                    for i, child in enumerate(target.container.children)
                    if isinstance(child, XmlElement)
                )
                del target.container.children[body_index]
                document.insert_node(target.container, body_index, body)
            else:
                parent = parents.get(block.path)
                if parent is None and block.path == (("blockGroup", 0),):
                    root = parents[()]
                    parent = root.children.append(XmlElement("blockGroup"))
                if parent is None and len(block.path) >= 2 and block.path[-1] == ("blockGroup", 0):
                    owner = current.get(str(block.path[-2][1]))
                    if owner and not owner.living and owner.path == block.path[:-2]:
                        parent = owner.container.children.append(XmlElement("blockGroup"))
                if parent is None:
                    raise ApiError(
                        409,
                        "page.revision_block_position",
                        "The original position of this block is no longer available.",
                    )
                parents[block.path] = parent
                index = _insert_at(block, old_parents[block.path], parent)
                container = document.insert_node(
                    parent,
                    index,
                    {
                        "type": "blockContainer",
                        "attrs": dict(block.container.attributes),
                        "content": [body],
                    },
                )
                child = container.children[0]
                assert isinstance(child, XmlElement)
                current[block.id] = Block(container, child, block.path, index, block.id)
            changed = True
    return changed
