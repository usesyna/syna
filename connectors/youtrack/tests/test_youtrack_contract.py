from syna_connector_sdk.testing import ConnectorContract, MockSource
from syna_connector_youtrack import YouTrackConnector
from youtrack_fakes import CONFIG, SECRETS, comment, issue, youtrack


class TestContract(ConnectorContract):
    connector = YouTrackConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        return youtrack([issue(1), issue(2, "2026-02-02T10:00:00")], {"2-abc1": [comment(1)]})
