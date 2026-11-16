from jira_fakes import CONFIG, SECRETS, comment, delivery, event_payload, issue, jira
from syna_connector_jira import JiraConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = JiraConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        return jira([issue(1, comments=[comment(900)]), issue(2)])

    def webhook_request(self) -> WebhookRequest:
        return delivery(event_payload("jira:issue_deleted"))
