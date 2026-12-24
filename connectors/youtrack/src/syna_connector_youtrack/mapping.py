"""Translation of YouTrack REST objects into items."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from syna_connector_sdk import Author, Item, ItemType

_USER = "id,login,fullName"
_VISIBILITY = "visibility(permittedGroups(id),permittedUsers(id))"
#: The attributes of an issue and of a comment the connector reads. YouTrack returns only
#: what is asked for, plus the ``$type`` of each object.
ISSUE_FIELDS = (
    "id,idReadable,summary,description,created,updated,resolved,"
    f"reporter({_USER}),project(id,shortName),tags(name),"
    f"customFields(name,value(name,fullName,login)),{_VISIBILITY}"
)
COMMENT_FIELDS = (
    f"id,text,created,updated,deleted,author({_USER}),{_VISIBILITY},issue(id,{_VISIBILITY})"
)


def issue_external_id(issue_id: str) -> str:
    """Identifier of an issue: its database id, which survives a move to another project."""
    return issue_id


def comment_external_id(issue_id: str, comment_id: str) -> str:
    return f"{issue_id}#comment-{comment_id}"


def moment(milliseconds: int) -> datetime:
    """A YouTrack timestamp: milliseconds since the epoch, in UTC."""
    return datetime.fromtimestamp(milliseconds / 1000, UTC)


def is_restricted(record: Mapping[str, Any]) -> bool:
    """Whether YouTrack limits who can see an issue or a comment.

    The audience of a connection is wider than these limits: such content is skipped, or
    imported with ``restricted=True`` when the admin chose so.
    """
    visibility = record.get("visibility") or {}
    return visibility.get("$type") == "LimitedVisibility" or bool(
        visibility.get("permittedGroups") or visibility.get("permittedUsers")
    )


def issue_item(site: str, data: Mapping[str, Any], restricted: bool = False) -> Item:
    key = data["idReadable"]
    fields = {
        str(field.get("name", "")).casefold(): field.get("value")
        for field in data.get("customFields") or []
    }
    metadata: dict[str, Any] = {
        "project": (data.get("project") or {}).get("shortName") or key.rsplit("-", 1)[0],
        "key": key,
    }
    # Every project chooses its own fields, so any of these may be missing or empty.
    for name in ("state", "type", "priority", "assignee"):
        if value := _names(fields.get(name)):
            metadata[name] = value
    due = fields.get("due date")
    if isinstance(due, int):
        # A date field holds noon UTC of its day.
        metadata["due_date"] = moment(due).date().isoformat()
    if data.get("resolved") is not None:
        metadata["state_type"] = "completed"
    return Item(
        external_id=issue_external_id(data["id"]),
        type=ItemType.ISSUE,
        title=f"{key}: {data.get('summary') or ''}".strip(),
        body=(data.get("description") or "").strip(),
        url=f"{site}/issue/{key}",
        author=_author(data.get("reporter")),
        created_at=moment(data["created"]),
        updated_at=moment(data["updated"]),
        labels=[tag["name"] for tag in data.get("tags") or []],
        restricted=restricted,
        metadata=metadata,
    )


def comment_item(
    site: str,
    issue: Mapping[str, Any],
    data: Mapping[str, Any],
    restricted: bool = False,
) -> Item:
    key = issue["idReadable"]
    return Item(
        external_id=comment_external_id(issue["id"], data["id"]),
        type=ItemType.COMMENT,
        body=(data.get("text") or "").strip(),
        url=f"{site}/issue/{key}",
        author=_author(data.get("author")),
        created_at=moment(data["created"]),
        updated_at=moment(data.get("updated") or data["created"]),
        parent_external_id=issue_external_id(issue["id"]),
        restricted=restricted,
        metadata={"project": key.rsplit("-", 1)[0], "key": key},
    )


def _name(value: Any) -> str | None:
    if not isinstance(value, Mapping):
        return None
    # The full name of a person; the name of any other value.
    return value.get("fullName") or value.get("name") or value.get("login")


def _names(value: Any) -> str | None:
    """The value of a custom field, which holds nothing, one value or a list of them."""
    values = value if isinstance(value, list) else [value]
    return ", ".join(name for entry in values if (name := _name(entry))) or None


def _author(user: Mapping[str, Any] | None) -> Author | None:
    name = _name(user)
    return Author(name=name, external_id=user.get("id")) if name else None
