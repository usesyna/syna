"""Reading Jira webhook deliveries.

Payloads describe rich text in wiki markup rather than in the document format the REST API
returns, so the connector only takes identifiers from them and reads the issue or the
comment again: a webhook and a sync then produce identical items.
"""

from dataclasses import dataclass
from typing import Any

ISSUE_EVENTS = ("jira:issue_created", "jira:issue_updated", "jira:issue_deleted")
COMMENT_EVENTS = ("comment_created", "comment_updated", "comment_deleted")


@dataclass(frozen=True)
class Delivery:
    event: str
    issue_id: str
    issue_key: str
    project: str
    comment_id: str | None = None
    #: The issue changed project in this update.
    moved: bool = False

    @property
    def deleted(self) -> bool:
        return self.event.endswith("_deleted")


def parse_delivery(payload: Any) -> Delivery | None:
    """Identifiers of a handled event; ``None`` for the events the connector ignores.

    Raises ``KeyError``, ``TypeError`` or ``AttributeError`` on a malformed payload.
    """
    event = payload["webhookEvent"]
    if event not in ISSUE_EVENTS + COMMENT_EVENTS:
        return None
    issue = payload["issue"]
    key = issue["key"]
    project = ((issue.get("fields") or {}).get("project") or {}).get("key")
    changes = (payload.get("changelog") or {}).get("items") or []
    return Delivery(
        event=event,
        issue_id=str(issue["id"]),
        issue_key=key,
        project=(project or key.rsplit("-", 1)[0]).upper(),
        comment_id=str(payload["comment"]["id"]) if event in COMMENT_EVENTS else None,
        moved=any(change.get("field") == "project" for change in changes),
    )
