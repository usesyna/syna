"""References in the body of a message, read as data.

A body refers to things with ``[[user:<id>]]``, ``[[everyone]]`` (every member
of the conversation), ``[[here]]`` (the members present now),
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
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from syna.permissions import Principal

_MAX_MENTIONS = 100

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_REFERENCE = re.compile(
    rf"\[\[(?:(user|channel|page|whiteboard|memory):({_UUID})|(everyone|here|syna))\]\]"
)
_PAGE_LINK = re.compile(
    rf"(?P<token>\[\[page:(?P<id>{_UUID})\]\])"
    rf"|(?P<markdown>!?\[[^\[\]\n]*\]\()?(?P<url>(?:https?://|(?<![\w/])/(?!/)|syna:page/)"
    r"""[^\s<>()\[\]"'`]+)(?(markdown)\))""",
    re.IGNORECASE,
)


def _page_id(match: re.Match[str]) -> uuid.UUID | None:
    from syna.messaging.previews import internal_reference

    if target := match["id"]:
        return uuid.UUID(target)
    url = match["url"].rstrip(".,;:!?*_~")
    if url.lower().startswith("syna:page/"):
        target = url[len("syna:page/") :]
        return uuid.UUID(target) if re.fullmatch(_UUID, target) else None
    try:
        linked = internal_reference(url)
    except ValueError:
        return None
    return uuid.UUID(linked["id"]) if linked and linked["type"] == "page" else None


def page_ids(body: str) -> set[uuid.UUID]:
    """All page references, including those beyond the mention limit."""
    return {target for match in _PAGE_LINK.finditer(body) if (target := _page_id(match))}


def without_pages(body: str, hidden: set[uuid.UUID]) -> str:
    if not hidden:
        return body
    return _PAGE_LINK.sub(lambda match: "" if _page_id(match) in hidden else match[0], body)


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


_LINK_SCHEME = re.compile(r"(?i)(https?):/{2}")
_BROADCAST = re.compile(r"\[\[(everyone|here)\]\]")


def literal(text: str) -> str:
    """Untrusted text as Markdown that shows it as written and refers to nothing.

    Every ``[`` is escaped (no reference, no Markdown link) and so is the ``//`` of a
    link (no link to Syna becomes a reference, no address a preview): the words stay,
    nothing notifies or resolves.
    """
    escaped = text.replace("\\", "\\\\").replace("[", "\\[")
    return _LINK_SCHEME.sub(lambda match: f"{match.group(1)}:\\/\\/", escaped)


def without_broadcasts(text: str) -> str:
    """``[[everyone]]`` and ``[[here]]`` escaped: shown as written, notifying nobody."""
    return _BROADCAST.sub(lambda match: f"\\[\\[{match.group(1)}]]", text)


def mentioned_users(mentions: list[dict[str, Any]]) -> set[uuid.UUID]:
    return {uuid.UUID(mention["id"]) for mention in mentions if mention["type"] == "user"}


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
        return match.group(0)

    return _REFERENCE.sub(name, body)
