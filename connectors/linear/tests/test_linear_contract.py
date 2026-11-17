from linear_fakes import CONFIG, SECRETS, comment, delivery, issue, linear, payload
from syna_connector_linear import LinearConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = LinearConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        return linear([issue(1), issue(2, "2026-02-02T10:00:00.000Z")], [comment(1)])

    def webhook_request(self) -> WebhookRequest:
        return delivery(payload("Issue", "remove", {"id": "issue-eng-1"}))
