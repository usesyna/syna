import base64

import pytest
from jira_fakes import API, SECRETS, connect, myself, permissions, project, queries
from pydantic import ValidationError
from syna_connector_jira import JiraConfig, JiraConnector
from syna_connector_sdk.testing import MockSource


def jira(*keys: str) -> MockSource:
    source = MockSource()
    source.add("GET", f"{API}/myself", json=myself())
    for index, key in enumerate(keys):
        source.add("GET", f"{API}/project/{key}", json=project(key, str(10000 + index)))
        source.add(
            "GET", f"{API}/mypermissions", params={"projectKey": key}, json=permissions(True)
        )
    return source


def test_manifest_describes_the_setup_form():
    described = JiraConnector.manifest.describe()
    assert described["key"] == "jira"
    config = described["config_schema"]
    assert config["required"] == ["site_url"]
    assert config["properties"]["comments"]["default"] is True
    assert described["secrets_schema"]["required"] == ["email", "api_token"]


def test_configuration_is_validated():
    config = JiraConfig(site_url=" Acme.Atlassian.net/ ", projects=[" docs ", "OPS_2"])
    assert config.site_url == "https://acme.atlassian.net"
    assert config.projects == ["DOCS", "OPS_2"]
    for site in ("https://jira.example.com", "http://acme.atlassian.net", "acme"):
        with pytest.raises(ValidationError):
            JiraConfig(site_url=site)
    for key in ("D", "1DOCS", "DO-CS", "https://acme.atlassian.net/browse/DOCS"):
        with pytest.raises(ValidationError):
            JiraConfig(site_url="https://acme.atlassian.net", projects=[key])


async def test_check_confirms_what_the_account_can_read():
    source = jira("DOCS")
    run = connect(source)
    result = await run.check()
    assert result.ok
    assert result.message == "Connected as Ada Lovelace. 1 project can be read."
    assert queries(source, "/mypermissions") == [
        {"projectKey": "DOCS", "permissions": "BROWSE_PROJECTS"}
    ]
    pair = f"{SECRETS['email']}:{SECRETS['api_token']}".encode()
    assert source.requests[0].headers["Authorization"] == f"Basic {base64.b64encode(pair).decode()}"
    run.assert_no_secret_leaked(result)


async def test_check_before_choosing_projects():
    result = await connect(jira(), projects=[]).check()
    assert result.ok
    assert result.message == "Connected as Ada Lovelace. Choose the projects to import."


async def test_check_names_the_project_the_account_cannot_read():
    source = jira("DOCS")
    source.add("GET", f"{API}/project/SECRET", status=404, json={"errorMessages": ["No project"]})
    result = await connect(source, projects=["DOCS", "SECRET"]).check()
    assert not result.ok
    assert result.message == "The account cannot read the project SECRET."
    assert "Browse projects" in result.fix


async def test_check_explains_a_missing_browse_permission():
    source = MockSource()
    source.add("GET", f"{API}/myself", json=myself())
    source.add("GET", f"{API}/project/DOCS", json=project())
    source.add("GET", f"{API}/mypermissions", json=permissions(False))
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "The account can see the project DOCS but cannot browse its issues."
    assert result.fix == "Give the account the Browse projects permission on it in Jira."


async def test_check_with_rejected_credentials():
    source = MockSource()
    source.add("GET", f"{API}/myself", status=401, text="Unauthorized")
    result = await connect(source).check()
    assert not result.ok
    assert result.message.startswith("Jira rejected the email and API token")
    assert "id.atlassian.com" in result.fix


async def test_check_with_a_wrong_site():
    source = MockSource()
    source.add("GET", f"{API}/myself", status=404, text="Site not found")
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "There is no Jira site at https://acme.atlassian.net."
