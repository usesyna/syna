import asyncio
from pathlib import Path

import pytest
from git_fakes import SECRETS, URL, SourceRepo, connector, push_request
from syna_connector_git import GitConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, ConnectorTester


class TestContract(ConnectorContract):
    connector = GitConnector()
    config = {"url": URL}
    secrets = SECRETS

    @pytest.fixture(autouse=True)
    def _source(self, tmp_path: Path) -> None:
        self.repo = SourceRepo(tmp_path / "source")
        self.repo.commit({"README.md": "# Handbook\n", "docs/guide.md": "# Guide\n"})
        self.connector = connector(self.repo)
        # A completed sync, then a push: what a webhook compares.
        asyncio.run(self._tester().pull())
        self.repo.commit({"docs/guide.md": "# Guide, second edition\n"})

    def _tester(self) -> ConnectorTester:
        tester = ConnectorTester(self.connector, config=self.config, secrets=self.secrets)
        tester.connection_id = "contract"
        return tester

    def webhook_request(self) -> WebhookRequest:
        return push_request()
