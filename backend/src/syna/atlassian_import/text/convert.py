"""The two conversions the writers call, and what keeps them from ever failing."""

import hashlib
import logging
import re
from collections.abc import Callable, Iterator

from syna.atlassian_import.model import Text
from syna.atlassian_import.text import Converted, Json, Links
from syna.atlassian_import.text import blocks as b
from syna.atlassian_import.text.blocks import PLAIN
from syna.atlassian_import.text.markup import clean, leave_out, unescape, unseen_in
from syna.atlassian_import.text.storage import Converter, words_of
from syna.comments.schemas import MAX_BODY_CHARACTERS, MAX_BODY_NODES

logger = logging.getLogger(__name__)

_COMMENT_MARKS = frozenset({"bold", "italic", "underline", "strike", "code"})
_COMMENT_LINK = re.compile(r"(?:https?://|mailto:)")
_LINK_LENGTH = 2048


def to_page(text: Text, links: Links, *, seed: str, language: str) -> Converted:
    ids = b.Ids(f"{seed}\n{hashlib.sha256(text.text.encode(errors='replace')).hexdigest()}")
    converter = Converter(links, ids, language)
    blocks = _convert(converter, text)
    blocks = b.limit_nesting(blocks)
    if not blocks:
        blocks = [converter.paragraph([])]
    content = {"type": "doc", "content": [{"type": "blockGroup", "content": blocks}]}
    return converter.result(content)


def to_comment(
    text: Text,
    links: Links,
    *,
    language: str,
    site: str,
    look: Callable[[Json], object] | None = None,
) -> Converted:
    converter = Converter(links, b.Ids(""), language)
    blocks = _convert(converter, text)
    if look is not None:
        look({"type": "doc", "content": blocks})
    lines = b.as_lines(blocks)
    nodes = [_for_comment(node, converter, site) for node in lines.inline(spaced=True)]
    for block in lines.media:
        kind = b.own(block)["type"]
        if kind not in ("image", "video", "audio", "embed"):
            converter.lose("comment.block", "missing", block=kind)
        elif not _COMMENT_LINK.match(str(b.own(block)["attrs"].get("url"))):
            # Its name is in the text; a comment of Syna shows no pictures.
            converter.lose("comment.picture", block=kind)
    return converter.result(b.merged(node for node in nodes if node))


def _convert(converter: Converter, text: Text) -> list[Json]:
    try:
        return converter.convert(text)
    except Exception:
        # A bug of ours, not something of the page: its words are worth more than its shape.
        logger.exception("A text could not be converted: only its words are kept")
        converter.forget()
        converter.lose("text.failed")
        return converter.plain(_words(converter, text))


def _words(converter: Converter, text: Text) -> str:
    if text.format == "plain":
        return text.text
    unseen = unseen_in(text.text)
    if unseen:
        # Not all of its words are for everybody: those the reader leaves in the tree are.
        try:
            children = converter.read(text)
            for code, detail, names in leave_out(children):
                converter.lose(code, "missing", **detail)
                converter.met.extend((name, "missing") for name in names)
            return words_of(children)
        except Exception:
            logger.exception("A text with hidden parts could not be read: nothing of it is kept")
            converter.lose("text.hidden", "missing")
            converter.met.extend((name, "missing") for name in unseen)
            return ""
    if text.format == "wiki":
        return text.text
    source = re.sub(r"<!\[CDATA\[(.*?)(?:\]\]>|\Z)", r"\1", clean(text.text), flags=re.DOTALL)
    source = re.sub(r"</(?:p|div|li|tr|h[1-6]|pre)>|<br\s*/?>", "\n", source)
    source = re.sub(r"</t[dh]>", " ", source)
    return unescape(re.sub(r"<[a-zA-Z/!][^<>]*>", "", source))


# --- Comments ---------------------------------------------------------------


def _for_comment(node: Json, converter: Converter, site: str) -> Json | None:
    """An inline node as comments may hold it."""
    if node["type"] == "text":
        marks: list[Json] = []
        for mark in node.get("marks") or []:
            if mark["type"] in _COMMENT_MARKS:
                marks.append(mark)
            elif mark["type"] == "link":
                href = str(mark["attrs"]["href"])
                if site and href.startswith("/") and not href.startswith("//"):
                    href = site + href
                if _COMMENT_LINK.match(href) and len(href) <= _LINK_LENGTH:
                    marks.append({"type": "link", "attrs": {"href": href}})
                else:
                    converter.lose("comment.link")
        out: Json = {"type": "text", "text": node["text"]}
        if marks:
            out["marks"] = marks
        return out
    if node["type"] == "dateMention":
        return b.text_node(node["attrs"]["date"], PLAIN)
    if node["type"] == "pageMention":
        return {"type": "pageMention", "attrs": node["attrs"]}
    return node


def parts(nodes: list[Json]) -> list[list[Json]]:
    """Cut at the end of a line where there is one, else between words."""
    out: list[list[Json]] = []
    current: list[Json] = []
    size = 0

    def close() -> None:
        nonlocal current, size
        kept = b.trimmed(current)
        if any(node["type"] != "hardBreak" for node in kept) and _says(kept):
            out.append(kept)
        current, size = [], 0

    for node in _small(nodes):
        length = len(node.get("text") or "")
        if len(current) + 1 > MAX_BODY_NODES or size + length > MAX_BODY_CHARACTERS:
            cut = _last_break(current)
            rest: list[Json] = []
            if cut is not None:
                current, rest = current[:cut], current[cut + 1 :]
            close()
            current, size = rest, sum(len(part.get("text") or "") for part in rest)
        current.append(node)
        size += length
    close()
    return out


def _says(nodes: list[Json]) -> bool:
    return any(
        node["type"] not in ("text", "hardBreak") or node.get("text", "").strip() for node in nodes
    )


def _last_break(nodes: list[Json]) -> int | None:
    """The last line break of the second half."""
    for index in range(len(nodes) - 1, len(nodes) // 2, -1):
        if nodes[index]["type"] == "hardBreak":
            return index
    return None


def _small(nodes: list[Json]) -> Iterator[Json]:
    """The nodes, with runs too long for half a comment cut in two or more."""
    limit = MAX_BODY_CHARACTERS // 2
    for node in nodes:
        text = node.get("text") or ""
        while len(text) > limit:
            cut = text.rfind(" ", limit // 2, limit) + 1 or limit
            yield {**node, "text": text[:cut]}
            text = text[cut:]
        yield {**node, "text": text} if "text" in node else node
