"""Resolve writing passages and prepare the exact document changes offered for confirmation."""

import hashlib
import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from syna.pages import document

# Only these bodies participate in a rewrite. Their surrounding layout, media, references
# stored as blocks, and generated regions are outside the passage.
_TEXT_BLOCKS = {
    "paragraph",
    "heading",
    "quote",
    "callout",
    "bulletListItem",
    "numberedListItem",
    "checkListItem",
    "toggleListItem",
    "codeBlock",
    "table",
}
_LEAVES = {
    "audio",
    "bookmark",
    "breadcrumb",
    "button",
    "childPages",
    "databaseFilter",
    "databaseView",
    "dateMention",
    "divider",
    "embed",
    "file",
    "hardBreak",
    "image",
    "livingBlock",
    "math",
    "memoryCitation",
    "pageMention",
    "tab",
    "tableOfContents",
    "tabs",
    "userMention",
    "video",
    "whiteboard",
}
_DEFAULTS = {"backgroundColor": "default", "textColor": "default", "textAlignment": "left"}
# Match the defaults of the page editor's schema when ProseMirror materializes them.
_NODE_DEFAULTS = {
    "heading": {"level": 1, "isToggleable": False},
    "checkListItem": {"checked": False},
    "codeBlock": {"language": "text"},
    "column": {"width": 1},
    "tableCell": {"colspan": 1, "rowspan": 1},
    "tableHeader": {"colspan": 1, "rowspan": 1},
    "image": {"name": "", "url": "", "caption": "", "showPreview": True},
    "callout": {"tone": "note", "icon": "", "color": ""},
    "memoryCitation": {"itemId": ""},
    "pageMention": {"pageId": "", "compact": False},
    "userMention": {"userId": ""},
    "dateMention": {"date": "", "remind": ""},
    "databaseFilter": {"dates": "", "person": ""},
    "databaseView": {"databaseId": "", "viewId": ""},
    "math": {"expression": ""},
    "tab": {"title": ""},
    "button": {"label": "", "url": ""},
    "embed": {"url": "", "height": 400},
    "bookmark": {"url": "", "title": "", "description": "", "site": "", "image": ""},
    "whiteboard": {"whiteboardId": "", "height": 320, "caption": ""},
    "livingBlock": {
        "ruleId": "",
        "updatedAt": "",
        "sources": "[]",
        "status": "pending",
        "state": "",
        "contentHash": "",
    },
}
Json = document.Json


def _size(node: Json) -> int:
    kind = node["type"]
    if kind == "text":
        return len(node["text"].encode("utf-16-le")) // 2
    if kind in _LEAVES:
        return 1
    return 2 + sum(_size(child) for child in node.get("content", []))


def _positioned(node: Json, start: int) -> Iterator[tuple[Json, int]]:
    for child in node.get("content", []):
        yield child, start
        start += _size(child)


def _slice_inline(body: Json, start: int, end: int) -> list[Json]:
    result = []
    for child, position in _positioned(body, 0):
        stop = position + _size(child)
        if position >= end or stop <= start:
            continue
        if child["type"] == "text":
            raw = child["text"].encode("utf-16-le")
            value = raw[2 * max(0, start - position) : 2 * min(stop - position, end - position)]
            result.append({**child, "text": value.decode("utf-16-le")})
        else:
            result.append(child)
    return result


def _passage(node: Json, start: int, end: int) -> str:
    if node["type"] in {"table", "tableRow", "tableCell", "tableHeader"}:
        return "\n".join(
            text
            for child, position in _positioned(node, 0)
            if (text := _passage(child, start - position - 1, end - position - 1))
        )
    return "".join(
        child.get("text", "\n" if child["type"] == "hardBreak" else "")
        for child in _slice_inline(node, start, end)
    )


@dataclass(frozen=True)
class Part:
    id: str
    start: int
    end: int
    text: str
    partial_table: bool


def passage(snapshot: Json, selection: tuple[int, int] | None) -> list[Part]:
    def walk(node: Json, offset: int) -> Iterator[Part]:
        children = list(_positioned(node, offset))
        if node["type"] == "blockContainer" and children:
            body, position = children[0]
            if body["type"] == document.LIVING_BLOCK:
                return
            if body["type"] in _TEXT_BLOCKS:
                size = _size(body) - 2
                start, end = 0, size
                if selection is not None:
                    start = max(start, selection[0] - position - 1)
                    end = min(end, selection[1] - position - 1)
                if start < end and (text := _passage(body, start, end)).strip():
                    partial_table = body["type"] == "table" and (start > 0 or end < size)
                    yield Part(node["attrs"]["id"], start, end, text, partial_table)
            children = children[1:]
        for child, position in children:
            yield from walk(child, position + 1)

    return list(walk(snapshot, 0))


def _block(body: Json, *, id: str | None = None) -> Json:
    return {
        "type": "blockContainer",
        "attrs": {"id": id or str(uuid.uuid4())},
        "content": [body],
    }


def _text_block(kind: str, text: str, attrs: Json | None = None) -> Json:
    return {
        "type": kind,
        "attrs": attrs or {},
        "content": [{"type": "text", "text": text}] if text else [],
    }


def proposal_blocks(action: str, text: str) -> list[Json]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if action == "table":
        rows = [
            [
                cell.strip().replace(r"\|", "|")
                for cell in re.split(r"(?<!\\)\|", line.removeprefix("|").removesuffix("|"))
            ]
            for line in lines
            if "|" in line
        ]
        rows = [row for row in rows if not all(re.fullmatch(r":?-+:?", cell) for cell in row)]
        if rows:
            width = len(rows[0])
            return [
                _block(
                    {
                        "type": "table",
                        "content": [
                            {
                                "type": "tableRow",
                                "content": [
                                    {
                                        "type": "tableHeader" if index == 0 else "tableCell",
                                        "content": [_text_block("tableParagraph", cell)],
                                    }
                                    for cell in (row + [""] * width)[:width]
                                ],
                            }
                            for index, row in enumerate(rows)
                        ],
                    }
                )
            ]
    if action in {"list", "checklist", "actions"}:
        kind = "bulletListItem" if action == "list" else "checkListItem"
        return [
            _block(_text_block(kind, re.sub(r"^(?:[-*+] |\d+[.)] )(?:\[[ xX]\] )?", "", line)))
            for line in lines
        ]
    return [_block(_text_block("paragraph", line)) for line in lines]


def edits(
    snapshot: Json, parts: list[Part], blocks: list[Json], *, whole: bool
) -> tuple[Json | None, Json]:
    """Keep the structure around the passage and every block excluded from the preview."""
    first, last = parts[0].id, parts[-1].id
    targets = {part.id: part for part in parts}
    inline = (
        not whole
        and first == last
        and len(blocks) == 1
        and blocks[0]["content"][0]["type"] == "paragraph"
    )

    def apply(node: Json, replace: bool) -> list[Json]:
        children = [piece for child in node.get("content", []) for piece in apply(child, replace)]
        if node["type"] == "column" and not children:
            children = [_block(_text_block("paragraph", ""))]
        if node["type"] == "blockGroup" and not children:
            return []
        current = {**node, "content": children} if "content" in node else node
        id = (node.get("attrs") or {}).get("id")
        if node["type"] != "blockContainer" or id not in targets:
            return [current]
        if not replace:
            return [current, *blocks] if id == last else [current]
        part = targets[id]
        body, *nested = children
        before = after = []
        if body["type"] != "table":
            before = _slice_inline(body, 0, part.start)
            after = _slice_inline(body, part.end, _size(body) - 2)
        selected = [body] if body["type"] == "table" else _slice_inline(body, part.start, part.end)
        references = [
            reference
            for piece in selected
            for reference in document.nodes(piece)
            if reference["type"] in {"memoryCitation", "pageMention", "userMention", "dateMention"}
        ]
        if inline and body["type"] not in {"table", "codeBlock"}:
            return [
                {
                    **current,
                    "content": [
                        {
                            **body,
                            "content": before
                            + blocks[0]["content"][0]["content"]
                            + references
                            + after,
                        },
                        *nested,
                    ],
                }
            ]
        leading = [{**current, "content": [{**body, "content": before}, *nested]}] if before else []
        trailing = []
        after = references + after
        if after or (nested and not before):
            tail = (
                {**(body if body["type"] != "table" else {"type": "paragraph"}), "content": after}
                if after
                else _text_block("paragraph", "")
            )
            trailing = [{**current, "content": [tail, *([] if before else nested)]}]
            if before:
                trailing[0] = _block(tail)
        return [*leading, *(blocks if id == first else []), *trailing]

    insert = apply(snapshot, False)[0]
    if any(part.partial_table for part in parts):
        return None, insert
    return apply(snapshot, True)[0], insert


def fingerprint(snapshot: Json) -> str:
    """Compare node content rather than the client-specific encoding of its Yjs operations."""

    def canonical(node: Json) -> Json:
        kind = node["type"]
        result = {key: value for key, value in node.items() if key not in {"attrs", "content"}}
        defaults = _DEFAULTS | _NODE_DEFAULTS.get(kind, {})
        attrs = {
            key: value
            for key, value in (node.get("attrs") or {}).items()
            if value is not None and (key not in defaults or value != defaults[key])
        }
        if attrs:
            result["attrs"] = attrs
        children: list[Json] = []
        for child in node.get("content", []):
            value = canonical(child)
            if (
                value["type"] == "text"
                and children
                and children[-1]["type"] == "text"
                and children[-1].get("marks") == value.get("marks")
            ):
                children[-1]["text"] += value["text"]
            else:
                children.append(value)
        if children:
            result["content"] = children
        return result

    encoded = json.dumps(canonical(snapshot), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()
