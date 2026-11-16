from jira_fakes import CONFIG, SECRETS
from syna_connector_jira import JiraConnector
from syna_connector_sdk.testing import ConnectorContract


class TestContract(ConnectorContract):
    connector = JiraConnector()
    config = CONFIG
    secrets = SECRETS
