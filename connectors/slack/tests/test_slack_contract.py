from slack_fakes import CONFIG, SECRETS, Slack, at, event, new_message, signed
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, MockSource
from syna_connector_slack import SlackConnector


class TestContract(ConnectorContract):
    connector = SlackConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        slack = Slack()
        slack.post(at("2026-03-02", "09:00"), "Standup moved to *10:00*")
        root = slack.post(at("2026-03-03", "09:00"), "Who owns the release?")
        slack.reply(root["ts"], at("2026-03-03", "09:05"), "I do, <@U1>.")
        slack.post(at("2026-03-10", "09:00"), "hello")
        return slack.source

    def webhook_request(self) -> WebhookRequest:
        return signed(event(new_message(at("2026-03-10", "09:00"))))
