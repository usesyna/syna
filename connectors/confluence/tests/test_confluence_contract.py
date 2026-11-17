from confluence_fakes import (
    CONFIG,
    SECRETS,
    ancestor,
    comment,
    confluence,
    delivery,
    event_payload,
    page,
)
from syna_connector_confluence import ConfluenceConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = ConfluenceConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        return confluence([page(1, ancestors=[ancestor(9)]), page(2)], [comment(1, on=1)])

    def webhook_request(self) -> WebhookRequest:
        return delivery(event_payload("page_removed"))
