"""Translation of Jira API objects into items.

The sync and the webhook both read issues and comments from the REST API, so both paths go
through these functions and produce the same external ids.
"""

from typing import Any

from syna_connector_sdk import Author, Item, ItemType

from .adf import adf_to_markdown

#: Issue fields read by the connector, besides the sprint field whose id varies by site.
ISSUE_FIELDS = (
    "summary",
    "description",
    "status",
    "issuetype",
    "priority",
    "assignee",
    "reporter",
    "labels",
    "parent",
    "project",
    "security",
    "created",
    "updated",
)

_SPRINT_FIELD_TYPE = "com.pyxis.greenhopper.jira:gh-sprint"


def issue_external_id(issue_id: str | int) -> str:
    """Identifier of an issue: its numeric id, which survives a move to another project."""
    return str(issue_id)


def comment_external_id(issue_id: str | int, comment_id: str | int) -> str:
    return f"{issue_id}#comment-{comment_id}"


def sprint_field(fields: list[dict[str, Any]]) -> str | None:
    """Id of the sprint field of the site, when Jira Software provides one."""
    for field in fields:
        if (field.get("schema") or {}).get("custom") == _SPRINT_FIELD_TYPE:
            return field["id"]
    return None


def is_restricted(record: dict[str, Any]) -> bool:
    """Whether Jira limits who can see an issue (security level) or a comment (visibility).

    The audience of a connection is wider than these limits: such content is skipped, or
    imported with ``restricted=True`` when the admin chose so.
    """
    if "fields" in record:
        return bool(record["fields"].get("security"))
    return bool(record.get("visibility"))


def issue_item(
    site: str, data: dict[str, Any], sprint: str | None = None, restricted: bool = False
) -> Item:
    fields = data["fields"]
    key = data["key"]
    status = fields.get("status") or {}
    metadata: dict[str, Any] = {
        "project": (fields.get("project") or {}).get("key") or key.rsplit("-", 1)[0],
        "key": key,
        "status": status.get("name"),
        "type": (fields.get("issuetype") or {}).get("name"),
    }
    if (status.get("statusCategory") or {}).get("name"):
        metadata["status_category"] = status["statusCategory"]["name"]
    if fields.get("priority"):
        metadata["priority"] = fields["priority"]["name"]
    if fields.get("assignee"):
        metadata["assignee"] = fields["assignee"].get("displayName")
    parent = fields.get("parent")
    if parent:
        metadata["parent"] = parent["key"]
        if (parent.get("fields") or {}).get("summary"):
            metadata["parent_summary"] = parent["fields"]["summary"]
    sprints = fields.get(sprint) if sprint else None
    if sprints:
        # The last sprint is the current or most recent one.
        metadata["sprint"] = sprints[-1]["name"]
    return Item(
        external_id=issue_external_id(data["id"]),
        type=ItemType.ISSUE,
        title=f"{key}: {fields.get('summary') or ''}".strip(),
        body=adf_to_markdown(fields.get("description")),
        url=f"{site}/browse/{key}",
        author=_author(fields.get("reporter")),
        created_at=fields["created"],
        updated_at=fields["updated"],
        labels=fields.get("labels") or [],
        restricted=restricted,
        metadata=metadata,
    )


def comment_item(
    site: str, issue_id: str, issue_key: str, data: dict[str, Any], restricted: bool = False
) -> Item:
    return Item(
        external_id=comment_external_id(issue_id, data["id"]),
        type=ItemType.COMMENT,
        body=adf_to_markdown(data.get("body")),
        url=f"{site}/browse/{issue_key}?focusedCommentId={data['id']}",
        author=_author(data.get("author")),
        created_at=data["created"],
        updated_at=data["updated"],
        parent_external_id=issue_external_id(issue_id),
        restricted=restricted,
        metadata={"project": issue_key.rsplit("-", 1)[0], "key": issue_key},
    )


def _author(user: dict[str, Any] | None) -> Author | None:
    # Anonymous and deleted users come without a usable name.
    if not user or not user.get("displayName"):
        return None
    return Author(name=user["displayName"], external_id=user.get("accountId"))
