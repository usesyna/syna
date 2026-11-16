"""Translation of GitHub webhook deliveries into item events."""

from typing import Any

from syna_connector_sdk import ItemDelete, ItemEvent, ItemUpsert

from .config import GitHubConfig
from .mapping import Repository, comment_external_id, comment_item, issue_external_id, issue_item


def webhook_events(config: GitHubConfig, event: str | None, payload: Any) -> list[ItemEvent]:
    """Events of an authenticated delivery. Whatever is out of scope yields nothing.

    Handled: ``issues``, ``issue_comment`` and ``pull_request``. Everything else, ``ping``
    included, is acknowledged without effect.
    """
    if event not in ("issues", "issue_comment", "pull_request"):
        return []
    repository = Repository.from_api(payload["repository"])
    # An organization webhook also delivers the events of repositories that are not imported.
    if repository.full_name.lower() not in {name.lower() for name in config.repositories}:
        return []
    action = payload["action"]

    if event == "pull_request":
        if not config.pull_requests:
            return []
        return [ItemUpsert(issue_item(repository, payload["pull_request"], pull_request=True))]

    issue = payload["issue"]
    if event == "issues":
        if not config.issues:
            return []
        if action in ("deleted", "transferred"):
            # A transferred issue continues under a new number in another repository.
            return [ItemDelete(issue_external_id(repository, issue["number"]))]
        return [ItemUpsert(issue_item(repository, issue, pull_request=False))]

    wanted = config.pull_requests if "pull_request" in issue else config.issues
    if not (config.comments and wanted):
        return []
    comment = payload["comment"]
    if action == "deleted":
        return [ItemDelete(comment_external_id(repository, comment["id"]))]
    return [ItemUpsert(comment_item(repository, comment))]
