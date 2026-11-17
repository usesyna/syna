"""Reading Confluence webhook deliveries.

Payloads only name what changed. The connector takes identifiers from them and reads the
page or the comment again from the API, so a webhook and a sync produce identical items.
"""

from dataclasses import dataclass
from typing import Any

#: The event names of Confluence webhooks, by the kind of content they talk about.
_KINDS = {"page": "page", "blog": "blogpost", "comment": "comment"}
_ACTIONS = ("created", "updated", "removed", "trashed", "restored")


@dataclass(frozen=True)
class Delivery:
    event: str
    #: ``page``, ``blogpost`` or ``comment``.
    kind: str
    content_id: str
    space: str | None = None
    timestamp: str | None = None

    @property
    def action(self) -> str:
        return self.event.split("_", 1)[1]

    @property
    def gone(self) -> bool:
        return self.action in ("removed", "trashed")


def parse_delivery(payload: Any, hint: str | None = None) -> Delivery | None:
    """Identifiers of a handled event; ``None`` for the events the connector ignores.

    ``hint`` names the event when the sender cannot put it in the body. Raises ``KeyError``,
    ``TypeError`` or ``AttributeError`` on a malformed payload.
    """
    event = str(payload.get("event") or payload.get("eventType") or hint or "").lower()
    prefix, _, action = event.partition("_")
    if prefix not in _KINDS or action not in _ACTIONS:
        return None
    if prefix == "comment" and action == "trashed":
        return None
    entity = payload.get(prefix) or payload.get("content")
    space = entity.get("spaceKey") or (entity.get("space") or {}).get("key")
    stamp = payload.get("timestamp")
    return Delivery(
        event=event,
        kind=_KINDS[prefix],
        content_id=str(entity["id"]),
        space=space or None,
        timestamp=None if stamp is None else str(stamp),
    )
