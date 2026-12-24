import pytest
from pydantic import ValidationError
from syna_connector_sdk import AuthenticationError, InvalidConfigurationError
from syna_connector_sdk.testing import MockSource
from syna_connector_youtrack import YouTrackConfig
from youtrack_fakes import API, connect, issue, project, youtrack


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("https://Example.youtrack.cloud/", "https://example.youtrack.cloud"),
        ("example.youtrack.cloud", "https://example.youtrack.cloud"),
        ("https://host.example/youtrack/api/", "https://host.example/youtrack"),
        ("https://host.example:8443/YouTrack", "https://host.example:8443/YouTrack"),
    ],
)
def test_the_address_is_normalized(given, kept):
    assert YouTrackConfig(site_url=given).site_url == kept


@pytest.mark.parametrize(
    "address",
    ["http://host.example", "https://", "https://a@host.example", "https://h.example?x=1"],
)
def test_a_wrong_address_is_refused(address):
    with pytest.raises(ValidationError):
        YouTrackConfig(site_url=address)


def test_short_names_are_checked():
    assert YouTrackConfig(site_url="h.example", projects=[" abc "]).projects == ["ABC"]
    with pytest.raises(ValidationError):
        YouTrackConfig(site_url="h.example", projects=["ABC} or project: {X"])


async def test_check():
    result = await connect(youtrack()).check()
    assert result.ok
    assert "Ada Lovelace" in result.message
    assert "1 project" in result.message


async def test_check_names_a_missing_project():
    result = await connect(youtrack(), projects=["GONE"]).check()
    assert not result.ok
    assert "GONE" in result.message


async def test_a_rejected_token():
    source = MockSource()
    source.add("GET", f"{API}/users/me", status=401, json={"error": "Unauthorized"})
    run = connect(source)
    result = await run.check()
    assert not result.ok
    assert "token" in result.message
    with pytest.raises(AuthenticationError):
        await run.pull()


@pytest.mark.parametrize(("status", "text"), [(404, "Not found"), (200, "<html></html>")])
async def test_an_address_without_youtrack(status, text):
    source = MockSource()
    source.add("GET", f"{API}/users/me", status=status, text=text)
    result = await connect(source).check()
    assert not result.ok
    assert "no YouTrack" in result.message
    with pytest.raises(InvalidConfigurationError):
        await connect(source).pull()


async def test_discover_leaves_out_archived_projects():
    source = youtrack(projects=[project("OPS", 2), project(), project("OLD", 3, archived=True)])
    resources = await connect(source).discover()
    assert [(r.id, r.name) for r in resources] == [
        ("ABC", "Abc project (ABC)"),
        ("OPS", "Ops project (OPS)"),
    ]


async def test_estimate():
    estimate = await connect(youtrack([issue(1), issue(2)])).estimate()
    assert estimate.items == 2
    assert estimate.note == "Comments are not counted."
