from gmail_fakes import CONFIG, GMAIL, SECRETS, gmail, message, thread
from syna_connector_gmail import GmailConnector
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = GmailConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        source = gmail(thread("18c1a"), thread("18c2b", message("m2"), message("m3")))
        source.add("GET", f"{GMAIL}/history", json={"history": [], "historyId": "1000"})
        return source
