from github_fakes import CONFIG, SECRETS, comment, delivery, github, issue
from syna_connector_github import GitHubConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = GitHubConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        return github(issues=[issue(1), issue(2, pull_request=True)], comments=[comment(900, 1)])

    def webhook_request(self) -> WebhookRequest:
        return delivery("issues", {"action": "opened", "issue": issue(1)})
