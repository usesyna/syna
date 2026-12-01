from calendar_fakes import CONFIG, SECRETS, calendar, event
from syna_connector_google_calendar import GoogleCalendarConnector
from syna_connector_sdk.testing import ConnectorContract, MockSource


class TestContract(ConnectorContract):
    connector = GoogleCalendarConnector()
    config = CONFIG
    secrets = SECRETS

    def source(self) -> MockSource:
        return calendar(event("ev1"), event("ev2", summary="Weekly sync"))
