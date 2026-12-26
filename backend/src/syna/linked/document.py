"""The text of a page of a linked server, made safe to show here.

The other server may send anything in the place of a page. This builds a new document out
of the parts the reader knows (the renderer of the public pages): only the node types and
marks of the editor, only the attributes each of them has, in the type they have, and
addresses with a harmless scheme. Files become addresses of this server, which fetches them
for the person. What needs its own server to be drawn (a whiteboard, an embedded web page)
becomes a note that says so.
"""

import math
import re
import uuid
from typing import Any
from urllib.parse import urlsplit

from syna.pages import dates, document
from syna.pages.markdown import CALLOUT, callout_attrs
from syna.sharing.content import (
    CITATION_PLACEHOLDER,
    LIVING_BLOCK,
    MARK_TYPES,
    NODE_TYPES,
    PERSON_PLACEHOLDER,
)

type Json = dict[str, Any]

MAX_NODES = 100_000
MAX_DEPTH = 60

_NUMBERS = frozenset({"level", "colspan", "rowspan", "previewWidth", "start"})
_FLAGS = frozenset({"checked", "isToggleable"})
_WORDS = frozenset({"language", "textAlignment", "textColor", "backgroundColor"})
_WORD = re.compile(r"[A-Za-z0-9 +#._-]{1,40}")
_FILES = frozenset({"image", "video", "audio", "file"})
# Drawn by its own server only; what the note calls it.
_ELSEWHERE = {
    document.WHITEBOARD_BLOCK: "whiteboard",
    document.HTML_PAGE_BLOCK: "html",
    document.SYNCED_BLOCK: "synced",
}


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def web_address(value: Any, *, mail: bool = False) -> str:
    """An address of the web a person may follow, or nothing."""
    if not isinstance(value, str) or len(value) > 4000 or re.search(r"[\x00-\x20\x7f\\]", value):
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    if parts.scheme.lower() in ("http", "https") and parts.netloc:
        return value
    return value if mail and parts.scheme.lower() == "mailto" else ""


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


class _Reader:
    def __init__(self, server_id: uuid.UUID) -> None:
        self.server_id = server_id
        self.left = MAX_NODES

    def nodes(self, content: Any, depth: int) -> list[Json]:
        if not isinstance(content, list) or depth > MAX_DEPTH:
            return []
        kept = []
        for child in content:
            self.left -= 1
            if self.left < 0:
                break
            if isinstance(child, dict) and (node := self.node(child, depth)) is not None:
                kept.append(node)
        return kept

    def node(self, node: Json, depth: int) -> Json | None:
        kind = node.get("type")
        attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
        if not isinstance(kind, str):
            return None
        if kind == "text":
            return self.text(node)
        if kind == document.MEMORY_CITATION:
            return {"type": CITATION_PLACEHOLDER}
        if kind == document.USER_MENTION:
            return {"type": PERSON_PLACEHOLDER}
        if kind == document.PAGE_MENTION:
            page = _uuid(attrs.get(document.MENTION_ATTRIBUTE))
            return {"type": kind, "attrs": {"pageId": str(page or "")}}
        if kind == document.DATE_MENTION:
            date = attrs.get("date")
            if not isinstance(date, str) or dates.address({"date": date}) is None:
                return None
            return {"type": kind, "attrs": {"date": date}}
        if kind in _ELSEWHERE:
            return {"type": "siteEmbed", "attrs": {"pageId": "", "viewId": _ELSEWHERE[kind]}}
        if kind == document.DATABASE_VIEW_BLOCK:
            database = _uuid(attrs.get(document.DATABASE_ATTRIBUTE))
            return {
                "type": "siteEmbed",
                "attrs": {"pageId": str(database or ""), "viewId": "database"},
            }
        if kind == LIVING_BLOCK:
            # What it wrote is in the blocks nested under it.
            return {"type": "paragraph"}
        if kind in _FILES:
            return self.file(kind, attrs)
        if kind in ("embed", "bookmark"):
            # A link: neither a frame nor an image of a third site.
            url = web_address(attrs.get("url"))
            if not url:
                return None
            words = {key: _text(attrs.get(key))[:500] for key in ("title", "description", "site")}
            return {"type": "bookmark", "attrs": {"url": url, **words, "image": ""}}
        if kind == document.BUTTON:
            url = web_address(attrs.get("url"))
            if not url.startswith("https://"):
                return None
            return {"type": kind, "attrs": {"label": _text(attrs.get("label"))[:200], "url": url}}
        if kind == "link":
            # The text of a link whose address does not hold stays.
            url = web_address(attrs.get("href"), mail=True)
            return {
                "type": "link",
                "attrs": {"href": url},
                "content": self.nodes(node.get("content"), depth + 1),
            }
        if kind not in NODE_TYPES:
            return None
        result: Json = {"type": kind}
        if kind == CALLOUT:
            result["attrs"] = callout_attrs(attrs)
        elif kept := self.attrs(kind, attrs):
            result["attrs"] = kept
        if children := self.nodes(node.get("content"), depth + 1):
            result["content"] = children
        return result

    def attrs(self, kind: str, attrs: Json) -> Json:
        kept: Json = {}
        for key, value in attrs.items():
            if key in _NUMBERS:
                if type(value) is int and 0 < value < 10_000:
                    kept[key] = value
            elif key in _FLAGS:
                kept[key] = value is True or value == "true"
            elif key in _WORDS and isinstance(value, str) and _WORD.fullmatch(value):
                kept[key] = value
        if kind == document.COLUMN:
            width = attrs.get(document.COLUMN_WIDTH_ATTRIBUTE)
            if type(width) in (int, float) and math.isfinite(width) and 0 < width < 100:
                kept[document.COLUMN_WIDTH_ATTRIBUTE] = width
        elif kind == "math":
            kept["expression"] = _text(attrs.get("expression"))[:5000]
        elif kind == "tab":
            kept["title"] = _text(attrs.get("title"))[:200]
        return kept

    def text(self, node: Json) -> Json | None:
        text = node.get("text")
        if not isinstance(text, str) or not text:
            return None
        result: Json = {"type": "text", "text": text}
        marks = []
        for mark in node.get("marks") if isinstance(node.get("marks"), list) else []:
            if not isinstance(mark, dict) or mark.get("type") not in MARK_TYPES:
                continue
            attrs = mark.get("attrs") if isinstance(mark.get("attrs"), dict) else {}
            if mark["type"] == "link":
                if url := web_address(attrs.get("href"), mail=True):
                    marks.append({"type": "link", "attrs": {"href": url}})
                continue
            value = attrs.get("stringValue")
            if isinstance(value, str) and _WORD.fullmatch(value):
                marks.append({"type": mark["type"], "attrs": {"stringValue": value}})
            else:
                marks.append({"type": mark["type"]})
        if marks:
            result["marks"] = marks
        return result

    def file(self, kind: str, attrs: Json) -> Json:
        """An image, or the link to download a file: nothing plays here. One that is not an
        attachment of that server has no address, as in a public page."""
        url = _text(attrs.get("url"))
        found = document.ATTACHMENT_URL.search(url) if len(url) < 4000 else None
        attachment = _uuid(found[1]) if found else None
        kept: Json = {
            "url": file_path(self.server_id, attachment) if attachment else "",
            "name": _text(attrs.get("name"))[:255],
            "caption": _text(attrs.get("caption"))[:1000],
        }
        shape = {"previewWidth", "textAlignment"} & attrs.keys()
        kept |= self.attrs(kind, {key: attrs[key] for key in shape})
        return {"type": "image" if kind == "image" else "file", "attrs": kept}


def file_path(server_id: uuid.UUID, attachment_id: uuid.UUID) -> str:
    """Where the browser reads a file of a linked server: here."""
    return f"/api/v1/linked-servers/{server_id}/files/{attachment_id}"


def safe_document(content: Any, server_id: uuid.UUID) -> Json | None:
    """The document of a page, safe to draw; None when there is none."""
    if not isinstance(content, dict) or content.get("type") != "doc":
        return None
    return {"type": "doc", "content": _Reader(server_id).nodes(content.get("content"), 1)}
