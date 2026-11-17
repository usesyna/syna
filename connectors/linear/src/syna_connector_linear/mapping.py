"""Translation of Linear objects into items.

The sync and the webhook both read issues and comments through the same queries, so both
paths go through these functions and produce the same external ids.
"""

from collections.abc import Mapping
from typing import Any

from syna_connector_sdk import Author, Item, ItemType

#: The fields of an issue the connector reads. The page size of the queries keeps the cost
#: of a page well under the complexity limit of Linear (10 000 points).
ISSUE_FIELDS = """
  id identifier title description priority priorityLabel url createdAt updatedAt archivedAt
  trashed dueDate estimate
  creator { id name displayName }
  botActor { name }
  assignee { id name displayName }
  state { name type }
  team { id key name visibility }
  project { id name }
  cycle { name number }
  parent { identifier }
  labels(first: 25) { nodes { name } }
"""
COMMENT_FIELDS = """
  id body url createdAt updatedAt archivedAt resolvedAt quotedText
  user { id name displayName }
  botActor { name }
  externalUser { name }
  parent { id }
  issue { id identifier archivedAt trashed team { key visibility } }
"""


def issue_external_id(issue_id: str) -> str:
    """Identifier of an issue: its id, which survives a move to another team."""
    return issue_id


def comment_external_id(comment_id: str) -> str:
    return f"comment-{comment_id}"


def is_restricted(team: Mapping[str, Any]) -> bool:
    """Whether the team limits who can see its issues.

    Private teams, and the teams inside a private team, are visible to their members only.
    The audience of a connection is wider: such issues are skipped, or imported with
    ``restricted=True`` when the admin chose so.
    """
    return team.get("visibility") != "public"


def issue_item(data: Mapping[str, Any], restricted: bool = False) -> Item:
    team = data["team"]
    metadata: dict[str, Any] = {
        "identifier": data["identifier"],
        "team": team["key"],
        "state": data["state"]["name"],
        "state_type": data["state"]["type"],
        "priority": data.get("priorityLabel"),
    }
    if data.get("assignee"):
        metadata["assignee"] = _name(data["assignee"])
    if data.get("project"):
        metadata["project"] = data["project"]["name"]
    if data.get("cycle"):
        cycle = data["cycle"]
        metadata["cycle"] = cycle.get("name") or f"Cycle {int(cycle['number'])}"
    if data.get("parent"):
        metadata["parent"] = data["parent"]["identifier"]
    if data.get("estimate") is not None:
        metadata["estimate"] = data["estimate"]
    if data.get("dueDate"):
        metadata["due_date"] = data["dueDate"]
    return Item(
        external_id=issue_external_id(data["id"]),
        type=ItemType.ISSUE,
        title=f"{data['identifier']}: {data['title']}".strip(),
        body=(data.get("description") or "").strip(),
        url=data["url"],
        author=_author(data.get("creator"), data.get("botActor")),
        created_at=data["createdAt"],
        updated_at=data["updatedAt"],
        labels=[label["name"] for label in (data.get("labels") or {}).get("nodes") or []],
        restricted=restricted,
        metadata=metadata,
    )


def comment_item(data: Mapping[str, Any], restricted: bool = False) -> Item:
    issue = data["issue"]
    body = (data.get("body") or "").strip()
    quoted = (data.get("quotedText") or "").strip()
    if quoted:
        # A comment on a passage says little without it.
        body = "\n".join(f"> {line}".rstrip() for line in quoted.splitlines()) + f"\n\n{body}"
    metadata: dict[str, Any] = {"issue": issue["identifier"], "team": issue["team"]["key"]}
    if data.get("parent"):
        metadata["reply_to"] = comment_external_id(data["parent"]["id"])
    if data.get("resolvedAt"):
        metadata["resolved"] = True
    return Item(
        external_id=comment_external_id(data["id"]),
        type=ItemType.COMMENT,
        body=body.strip(),
        url=data["url"],
        author=_author(data.get("user"), data.get("botActor"), data.get("externalUser")),
        created_at=data["createdAt"],
        updated_at=data["updatedAt"],
        parent_external_id=issue_external_id(issue["id"]),
        restricted=restricted,
        metadata=metadata,
    )


def _name(user: Mapping[str, Any]) -> str | None:
    return user.get("name") or user.get("displayName")


def _author(*candidates: Mapping[str, Any] | None) -> Author | None:
    # Issues made by an integration come with a bot or an external user instead of a member.
    for candidate in candidates:
        if candidate and _name(candidate):
            return Author(name=_name(candidate), external_id=candidate.get("id"))
    return None
