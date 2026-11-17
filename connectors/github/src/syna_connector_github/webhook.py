"""Translation of GitHub webhook deliveries into item events."""

from typing import Any

from syna_connector_sdk import ItemDelete, ItemEvent, ItemUpsert

from .config import GitHubConfig
from .mapping import (
    Repository,
    comment_external_id,
    comment_item,
    files_scope,
    hides,
    issue_external_id,
    issue_item,
    release_external_id,
    release_item,
    releases_scope,
    restricts,
)

#: Events decided here. ``push`` needs the API to learn what changed, so the connector reads it.
EVENTS = ("issues", "issue_comment", "pull_request", "release", "repository")


def webhook_events(config: GitHubConfig, event: str | None, payload: Any) -> list[ItemEvent]:
    """Events of an authenticated delivery. Whatever is out of scope yields nothing.

    Handled: ``issues``, ``issue_comment``, ``pull_request``, ``release`` and ``repository``.
    Everything else, ``ping`` included, is acknowledged without effect.
    """
    if event not in EVENTS:
        return []
    repository = Repository.from_api(payload["repository"])
    if not is_imported(config, repository):
        return []
    action = payload["action"]

    if event == "repository":
        return _repository_events(config, repository, action)
    if hides(config, repository):
        return []
    restricted = restricts(config, repository)

    if event == "release":
        if not config.releases:
            return []
        release = payload["release"]
        # An unpublished release goes back to being a draft.
        if action in ("deleted", "unpublished"):
            return [ItemDelete(release_external_id(repository, release["id"]))]
        if release.get("draft"):
            return []
        return [ItemUpsert(release_item(repository, release, restricted=restricted))]

    if event == "pull_request":
        if not config.pull_requests:
            return []
        return [
            ItemUpsert(
                issue_item(
                    repository, payload["pull_request"], pull_request=True, restricted=restricted
                )
            )
        ]

    issue = payload["issue"]
    if event == "issues":
        if not config.issues:
            return []
        if action in ("deleted", "transferred"):
            # A transferred issue continues under a new number in another repository.
            return [ItemDelete(issue_external_id(repository, issue["number"]))]
        return [
            ItemUpsert(issue_item(repository, issue, pull_request=False, restricted=restricted))
        ]

    wanted = config.pull_requests if "pull_request" in issue else config.issues
    if not (config.comments and wanted):
        return []
    comment = payload["comment"]
    if action == "deleted":
        return [ItemDelete(comment_external_id(repository, comment["id"]))]
    return [ItemUpsert(comment_item(repository, comment, restricted=restricted))]


def is_imported(config: GitHubConfig, repository: Repository) -> bool:
    """An organization webhook also delivers the events of repositories that are not imported."""
    return repository.full_name.lower() in {name.lower() for name in config.repositories}


def _repository_events(
    config: GitHubConfig, repository: Repository, action: str
) -> list[ItemEvent]:
    """Files and releases leave at once when a repository is deleted or turns private.

    The issues of the repository cannot be listed from here: the next sync removes them, or
    stores them at the highest confidentiality level when the settings ask for that. What
    comes back as private content is imported again by that sync, as the settings say.
    A repository made public changes nothing until the next sync.
    """
    if action == "deleted" or (
        action == "privatized" and config.private_repositories != "connection_level"
    ):
        return [ItemDelete(files_scope(repository.id)), ItemDelete(releases_scope(repository.id))]
    return []
