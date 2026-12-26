"""References in the body of a message, read as data.

A body refers to things with ``[[user:<id>]]``, ``[[everyone]]`` (every member
of the conversation), ``[[here]]`` (the members present now), ``[[group:<id>]]``
(the people of a group of the workspace, ``syna.messaging.groups``),
``[[channel:<id>]]``, ``[[page:<id>]]`` (a database is a page),
``[[whiteboard:<id>]]`` and ``[[memory:<id>]]``.
``[[syna]]`` mentions the built-in assistant (``syna.messaging.assistant``).

Text that does not come from a person's own typing (what a rule posts:
titles, snippets, model statements) goes through :func:`literal` before it
becomes a message: its reference syntax and its links are escaped, so they
read as written and are never parsed. Bots keep their references, but not
their broadcasts (:func:`without_broadcasts`).
"""

import re
import uuid
from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping
from functools import partial
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.rules_inline import StateInline, autolink, image, link
from sqlalchemy.ext.asyncio import AsyncSession

from syna.permissions import Principal

_MAX_MENTIONS = 100

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_REFERENCE = re.compile(
    rf"\[\[(?:(user|group|channel|page|whiteboard|memory):({_UUID})|(everyone|here|syna))\]\]"
)
_BARE_PAGE_LINK = re.compile(
    rf"\[\[page:(?P<id>{_UUID})\]\]"
    r"""|(?P<url>(?:https?://|(?<![\w/])/(?!/)|syna:page/)[^\s<>()\[\]"'`]+)""",
    re.IGNORECASE,
)
_NEWLINE = re.compile(r"\r\n?|\n")


def _linked_page(url: str) -> uuid.UUID | None:
    from syna.messaging.previews import internal_reference

    if url.lower().startswith("syna:page/"):
        target = url[len("syna:page/") :]
        return uuid.UUID(target) if re.fullmatch(_UUID, target) else None
    try:
        linked = internal_reference(url)
    except ValueError:
        return None
    return uuid.UUID(linked["id"]) if linked and linked["type"] == "page" else None


def _link_range(rule: Callable, attr: str, state: StateInline, silent: bool) -> bool:
    start, before = state.pos, len(state.tokens)
    if not rule(state, silent):
        return False
    if not silent and state.src is state.env["inline_source"]:
        url = next((t.attrGet(attr) for t in state.tokens[before:] if t.attrGet(attr)), None)
        if isinstance(url, str) and (target := _linked_page(url)):
            state.env["page_links"].append((start, state.pos, target))
    return True


_markdown = MarkdownIt("commonmark").enable("strikethrough")
for _rule, _attr in ((link, "href"), (image, "src"), (autolink, "href")):
    _markdown.inline.ruler.at(_rule.__name__, partial(_link_range, _rule, _attr))


def _page_ranges(body: str) -> list[tuple[int, int, uuid.UUID]]:
    ranges: list[tuple[int, int, uuid.UUID]] = []
    if "](" in body or "]:" in body or "<" in body:
        ranges.extend(_markdown_page_ranges(body))
    for match in _BARE_PAGE_LINK.finditer(body):
        target = (
            uuid.UUID(match["id"])
            if match["id"]
            else _linked_page(match["url"].rstrip(".,;:!?*_~"))
        )
        if target:
            ranges.append((*match.span(), target))
    return ranges


def _markdown_page_ranges(body: str) -> Iterable[tuple[int, int, uuid.UUID]]:
    # Parse the blocks first so inline references use the same definitions as CommonMark.
    lines = [line.replace("\0", "\ufffd") for line in _NEWLINE.split(body)]
    offsets = [0, *(match.end() for match in _NEWLINE.finditer(body)), len(body)]
    env: dict = {}
    tokens = []
    _markdown.block.parse("\n".join(lines), _markdown, env, tokens)
    references = env.get("references", {})
    for definition in [*references.values(), *env.get("duplicate_refs", ())]:
        if target := _linked_page(definition["href"]):
            start, end = definition["map"]
            yield offsets[start], offsets[end], target

    for token in tokens:
        if token.type != "inline":
            continue
        found: list[tuple[int, int, uuid.UUID]] = []
        env.update(inline_source=token.content, page_links=found)
        _markdown.inline.parse(token.content, _markdown, env, [])
        if not found:
            continue
        # Inline blocks strip quote/list prefixes and heading markers. Map their
        # link ranges back to the original lines so the rest of the body is intact.
        inline_offsets, shifts = [], []
        offset = 0
        for index, line in enumerate(token.content.split("\n"), token.map[0]):
            content = line.lstrip(" ")
            content_offset = offset + len(line) - len(content)
            inline_offsets.append(offset)
            shifts.append(offsets[index] + lines[index].rfind(content) - content_offset)
            offset += len(line) + 1

        for start, end, target in found:
            start_line = bisect_right(inline_offsets, start) - 1
            end_line = bisect_right(inline_offsets, end - 1) - 1
            yield start + shifts[start_line], end + shifts[end_line], target


def page_ids(body: str) -> set[uuid.UUID]:
    """All page references, including those beyond the mention limit."""
    return {target for _, _, target in _page_ranges(body)}


def without_pages(body: str, hidden: set[uuid.UUID] | None = None) -> str:
    """Remove references to the hidden pages, or all page references for a shared transcript."""
    if hidden is not None and not hidden:
        return body
    kept = []
    offset = 0
    for start, end, target in sorted(_page_ranges(body)):
        if hidden is not None and target not in hidden:
            continue
        if start >= offset:
            kept.append(body[offset:start])
        offset = max(offset, end)
    return "".join([*kept, body[offset:]])


def reference_spans(body: str) -> list[tuple[int, int]]:
    """Where the body refers to something, links to pages included: in order, never overlapping."""
    spans = [(start, end) for start, end, _ in _page_ranges(body)]
    spans += [match.span() for match in _REFERENCE.finditer(body)]
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


async def unreadable_pages(
    session: AsyncSession,
    principal: Principal,
    bodies: Iterable[str],
    *,
    mentioned: Iterable[uuid.UUID] = (),
) -> set[uuid.UUID]:
    from syna.pages.models import Page
    from syna.pages.service import visible_pages

    ids = set(mentioned)
    for body in bodies:
        ids.update(page_ids(body))
    if not ids or principal.is_bot:
        return ids
    readable = await session.scalars(
        visible_pages(principal)
        .with_only_columns(Page.id)
        .where(Page.id.in_(ids), Page.trashed_at.is_(None))
    )
    return ids.difference(readable)


async def without_unreadable(session: AsyncSession, principal: Principal, body: str) -> str:
    """The body as this person reads it: without references to pages they cannot open."""
    return without_pages(body, await unreadable_pages(session, principal, [body]))


async def filter_message_payload(session: AsyncSession, principal: Principal, data: dict) -> bool:
    """Filter a stored event's message in the recipient's view. Returns whether it changed."""
    message = data.get("message")
    if not message or message.get("body") is None:
        return False
    mentions = message["mentions"]
    hidden = await unreadable_pages(
        session,
        principal,
        [message["body"]],
        mentioned=(uuid.UUID(mention["id"]) for mention in mentions if mention["type"] == "page"),
    )
    if not hidden:
        return False
    message["body"] = without_pages(message["body"], hidden)
    message["mentions"] = [
        mention
        for mention in mentions
        if mention["type"] != "page" or uuid.UUID(mention["id"]) not in hidden
    ]
    return True


def parse_mentions(body: str) -> list[dict[str, Any]]:
    """The references of a body as data, each once, in order of appearance."""
    found: dict[tuple[str, str | None], None] = {}
    for match in _REFERENCE.finditer(body):
        kind, target, broadcast = match.groups()
        found[(kind or broadcast, target.lower() if target else None)] = None
    return [
        {"type": kind, "id": target} if target else {"type": kind}
        for kind, target in list(found)[:_MAX_MENTIONS]
    ]


_MARKDOWN_REFERENCE_PUNCTUATION = re.compile(r"[\\\[</`]")
_AUTOLINK_PREFIX = re.compile(r"(?i)h(?=ttps?:\\/\\/)|w(?=ww\.)")
_BROADCAST = re.compile(rf"\[\[(everyone|here|group:{_UUID})\]\]")


def literal(text: str) -> str:
    """Untrusted text as Markdown that shows it as written and refers to nothing.

    Escape reference markers and slashes. Split auto-link prefixes into
    separate Markdown text nodes because GFM can link text after unescaping it.
    """
    escaped = _MARKDOWN_REFERENCE_PUNCTUATION.sub(lambda match: "\\" + match[0], text)
    return _AUTOLINK_PREFIX.sub(r"\g<0><!-- -->", escaped)


def without_broadcasts(text: str) -> str:
    """``[[everyone]]``, ``[[here]]`` and the groups escaped: shown as written, notifying nobody."""
    return _BROADCAST.sub(lambda match: f"\\[\\[{match.group(1)}]]", text)


def literal_references(text: str) -> str:
    """Every reference escaped: shown as written, referring to nothing."""
    return _REFERENCE.sub(lambda match: f"\\[\\[{match[0][2:]}", text)


def mentioned_users(mentions: list[dict[str, Any]]) -> set[uuid.UUID]:
    return {uuid.UUID(mention["id"]) for mention in mentions if mention["type"] == "user"}


def invited_names(mentions: list[dict[str, Any]]) -> dict[uuid.UUID, str]:
    """How the people mentioned who have not joined yet read, whoever it is for."""
    from syna.databases.invited import INVITED

    return {uuid.UUID(item["id"]): INVITED for item in mentions if item["type"] == "invited"}


def with_names(body: str, names: Mapping[uuid.UUID, str]) -> str:
    """The body with people and broadcasts as ``@name``, for text read outside a client.

    Other references stay as written: a title may be content the readers of
    the message cannot see.
    """

    def name(match: re.Match[str]) -> str:
        kind, target, broadcast = match.groups()
        if broadcast:
            return f"@{broadcast}"
        if kind == "user":
            return f"@{names.get(uuid.UUID(target), 'someone')}"
        if kind == "group":
            return f"@{names.get(uuid.UUID(target), 'group')}"
        return match.group(0)

    return _REFERENCE.sub(name, body)


_text = MarkdownIt("commonmark").enable("strikethrough")


def one_line(body: str, names: Mapping[uuid.UUID, str], titles: Mapping[uuid.UUID, str]) -> str:
    """A message as one line of plain text for a list, without its Markdown marks.

    `names`: the people and groups it mentions. `titles`: the pages, whiteboards and channels
    its reader can open; a reference to anything else is left out.
    """

    def title(match: re.Match[str]) -> str:
        kind, target, _ = match.groups()
        found = titles.get(uuid.UUID(target)) if target else None
        return f"#{found}" if found and kind == "channel" else found or ""

    # References first become markers no Markdown rule reads: a title is never parsed as Markdown.
    written: list[str] = []

    def keep(match: re.Match[str]) -> str:
        written.append(
            with_names(match[0], names)
            if match[1] in ("user", "group") or match[3]
            else title(match)
        )
        return f"\ue000{len(written) - 1}\ue001"

    parts: list[str] = []
    for token in _text.parse(
        _REFERENCE.sub(keep, body.replace("\ue000", "").replace("\ue001", ""))
    ):
        if token.type in ("fence", "code_block"):
            parts.append(token.content)
        for child in token.children or ():
            if child.type in ("text", "code_inline"):
                parts.append(child.content)
            elif child.type in ("softbreak", "hardbreak"):
                parts.append(" ")
        if token.nesting == -1:
            parts.append(" ")

    def restore(match: re.Match[str]) -> str:
        # A character reference in the body can spell a marker nobody left here.
        index = int(match[1])
        return written[index] if index < len(written) else ""

    line = re.sub("\ue000([0-9]{1,6})\ue001", restore, "".join(parts))
    return " ".join(line.split())
