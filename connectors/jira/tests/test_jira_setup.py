import base64
import json

import pytest
from jira_fakes import API, SECRETS, connect, myself, permissions, project, queries
from pydantic import ValidationError
from syna_connector_jira import JiraConfig, JiraConnector
from syna_connector_sdk import PermissionLostError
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
    assert described["discovery_field"] == "projects"
    assert described["capabilities"] == ["actions", "discovery", "pull", "webhook"]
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


def projects_page(start: int, *keys: str, last: bool) -> dict:
    values = [
        {**project(key, str(10000 + start + i)), "description": ""} for i, key in enumerate(keys)
    ]
    return {"startAt": start, "maxResults": 2, "isLast": last, "values": values}


async def test_discover_lists_every_page_of_browsable_projects():
    source = MockSource()
    source.add("GET", f"{API}/project/search", json=projects_page(0, "DOCS", "OPS", last=False))
    source.add(
        "GET",
        f"{API}/project/search",
        params={"startAt": 2},
        json=projects_page(2, "WEB", last=True),
    )
    run = connect(source, projects=[])
    resources = await run.discover()
    assert [(r.id, r.name, r.url) for r in resources] == [
        ("DOCS", "Documentation (DOCS)", "https://acme.atlassian.net/browse/DOCS"),
        ("OPS", "Documentation (OPS)", "https://acme.atlassian.net/browse/OPS"),
        ("WEB", "Documentation (WEB)", "https://acme.atlassian.net/browse/WEB"),
    ]
    assert resources[0].description is None
    first, second = queries(source, "/project/search")
    assert first == {
        "action": "browse",
        "orderBy": "key",
        "expand": "description",
        "maxResults": "50",
    }
    assert second["startAt"] == "2"
    run.assert_no_secret_leaked(resources)


async def test_discover_without_any_browsable_project():
    source = MockSource()
    source.add("GET", f"{API}/project/search", status=404, json={"errorMessages": ["None"]})
    assert await connect(source, projects=[]).discover() == []


async def test_estimate_counts_the_scope_of_each_project():
    source = MockSource()
    source.add("POST", f"{API}/search/approximate-count", json={"count": 120})
    source.add("POST", f"{API}/search/approximate-count", json={"count": 30})
    estimate = await connect(source, projects=["DOCS", "OPS"], start_date="2026-01-01").estimate()
    assert estimate.items == 150
    assert estimate.note == "Comments are not counted."
    assert [json.loads(r.content) for r in source.requests] == [
        {"jql": 'project = "DOCS" AND updated >= "2026-01-01"'},
        {"jql": 'project = "OPS" AND updated >= "2026-01-01"'},
    ]


async def test_estimate_without_comments_has_no_note():
    source = MockSource()
    source.add("POST", f"{API}/search/approximate-count", json={"count": 7})
    estimate = await connect(source, comments=False).estimate()
    assert (estimate.items, estimate.note) == (7, None)


async def test_estimate_reports_an_unreadable_project():
    source = MockSource()
    source.add(
        "POST",
        f"{API}/search/approximate-count",
        status=400,
        json={"errorMessages": ["The value 'DOCS' does not exist for the field 'project'."]},
    )
    with pytest.raises(PermissionLostError, match="project DOCS"):
        await connect(source).estimate()
