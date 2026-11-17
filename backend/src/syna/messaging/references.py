"""References in the body of a message, read as data.

A body refers to things with ``[[user:<id>]]``, ``[[everyone]]`` (every member
of the conversation), ``[[here]]`` (the members present now),
``[[channel:<id>]]``, ``[[page:<id>]]`` (a database is a page),
``[[whiteboard:<id>]]`` and ``[[memory:<id>]]``.
``[[syna]]`` mentions the built-in assistant (``syna.messaging.assistant``).
"""

import re
import uuid
from collections.abc import Mapping
from typing import Any

_MAX_MENTIONS = 100

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_REFERENCE = re.compile(
    rf"\[\[(?:(user|channel|page|whiteboard|memory):({_UUID})|(everyone|here|syna))\]\]"
)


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
