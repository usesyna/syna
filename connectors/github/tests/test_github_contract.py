from github_fakes import CONFIG, SECRETS, comment, delivery, issue, release, repository_with_files
from syna_connector_github import GitHubConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = GitHubConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        return repository_with_files(
            "c" * 40,
            {"README.md": "# App\n\nWhat it does.", "docs/setup.rst": "Setup\n=====\n"},
            releases=[release(1)],
            issues=[issue(1), issue(2, pull_request=True)],
            comments=[comment(900, 1)],
        )

    def webhook_request(self) -> WebhookRequest:
        return delivery("issues", {"action": "opened", "issue": issue(1)})
