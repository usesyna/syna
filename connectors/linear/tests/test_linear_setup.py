import httpx
import pytest
from linear_fakes import SECRETS, URL, connect, linear, operations, team
from pydantic import ValidationError
from syna_connector_linear import LinearConfig, LinearConnector
from syna_connector_sdk import AuthenticationError, PermissionLostError, RateLimitedError
from syna_connector_sdk.testing import MockSource


def test_manifest_describes_the_setup_form():
    described = LinearConnector.manifest.describe()
    assert described["key"] == "linear"
    assert described["discovery_field"] == "teams"
    assert described["capabilities"] == ["actions", "discovery", "pull", "webhook"]
    config = described["config_schema"]
    assert config.get("required") is None
    assert config["properties"]["comments"]["default"] is True
    assert config["properties"]["restricted_content"]["default"] == "skip"
    assert described["secrets_schema"]["required"] == ["api_key"]


def test_configuration_is_validated():
    assert LinearConfig(teams=[" eng ", "OPS2"]).teams == ["ENG", "OPS2"]
    for key in ("", "1ENG", "EN-G", "https://linear.app/acme/team/ENG"):
        with pytest.raises(ValidationError):
            LinearConfig(teams=[key])


async def test_check_confirms_what_the_key_can_read():
    source = linear(teams=[team("ENG"), team("DOCS")])
    run = connect(source, teams=["ENG", "DOCS"])
    result = await run.check()
    assert result.ok
    assert result.message == "Connected as Ada Lovelace to Acme. 2 teams can be read."
    assert operations(source, "Teams")[0]["filter"] == {"key": {"in": ["ENG", "DOCS"]}}
    # A personal key goes in the header as it is, without a scheme.
    assert source.requests[0].headers["Authorization"] == SECRETS["api_key"]
    run.assert_no_secret_leaked(result)


async def test_check_before_choosing_teams():
    result = await connect(linear(), teams=[]).check()
    assert result.ok
    assert result.message == "Connected as Ada Lovelace to Acme. Choose the teams to import."


async def test_check_names_the_teams_the_key_cannot_see():
    result = await connect(linear(teams=[team("ENG")]), teams=["ENG", "HR", "FIN"]).check()
    assert not result.ok
    assert result.message == "The account cannot see the teams HR, FIN."
    assert "member of the team" in result.fix

    single = await connect(linear(teams=[]), teams=["HR"]).check()
    assert single.message == "The account cannot see the team HR."


async def test_check_says_which_private_teams_are_left_out():
    source = linear(teams=[team("ENG"), team("OPS", "private")])
    skipped = await connect(source, teams=["ENG", "OPS"]).check()
    assert skipped.ok
    assert skipped.message.endswith(
        "Private teams are left out unless restricted content is imported: OPS."
    )
    imported = await connect(source, teams=["ENG", "OPS"], restricted_content="import").check()
    assert imported.message == "Connected as Ada Lovelace to Acme. 2 teams can be read."


async def test_check_with_a_rejected_key():
    source = MockSource()
    source.add("POST", URL, status=401, json={"errors": [{"message": "Unauthorized"}]})
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "Linear rejected the API key: it is wrong, or it was revoked."
    assert "Security & access" in result.fix


async def test_check_with_a_rejected_key_reported_in_the_body():
    source = MockSource()
    source.add(
        "POST",
        URL,
        status=400,
        json={
            "errors": [
                {
                    "message": "Authentication required, not authenticated",
                    "extensions": {"type": "authentication error", "code": "AUTHENTICATION_ERROR"},
                }
            ]
        },
    )
    result = await connect(source).check()
    assert not result.ok
    assert result.message.startswith("Linear rejected the API key")


async def test_check_with_a_key_that_may_not_read():
    source = MockSource()
    source.add(
        "POST",
        URL,
        json={"errors": [{"message": "Forbidden", "extensions": {"code": "FORBIDDEN"}}]},
    )
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "The API key is not allowed to read or change this in Linear."
    assert "member of the team" in result.fix


async def test_check_reports_a_rate_limit_as_an_error():
    source = MockSource()
    source.add("POST", URL, status=429, headers={"Retry-After": "300"})
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "The source is limiting the number of requests."


async def test_check_with_a_server_that_does_not_answer_graphql():
    source = MockSource()
    source.add("POST", URL, text="<html>Bad gateway</html>")
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "Linear answered with something that is not a result."


async def test_discover_lists_every_team_by_name():
    source = linear(
        teams=[
            team("OPS", "private", name="Operations"),
            team("ENG", name="Engineering", description="Builds the product"),
            team("DOCS", name="Docs"),
        ]
    )
    run = connect(source, teams=[])
    resources = await run.discover()
    assert [(r.id, r.name, r.description, r.url) for r in resources] == [
        ("DOCS", "Docs (DOCS)", None, "https://linear.app/acme/team/DOCS"),
        ("ENG", "Engineering (ENG)", "Builds the product", "https://linear.app/acme/team/ENG"),
        ("OPS", "Operations (OPS)", "Private team.", "https://linear.app/acme/team/OPS"),
    ]
    run.assert_no_secret_leaked(resources)


async def test_discover_reads_every_page_of_teams():
    teams = [team(f"T{n}") for n in range(120)]
    source = MockSource()
    pages = {
        None: {"nodes": teams[:100], "pageInfo": {"hasNextPage": True, "endCursor": "p2"}},
        "p2": {"nodes": teams[100:], "pageInfo": {"hasNextPage": False, "endCursor": None}},
    }

    def answer(request: httpx.Request) -> httpx.Response:
        import json

        after = json.loads(request.content)["variables"]["after"]
        viewer = {"name": "Ada", "organization": {"name": "Acme", "urlKey": "acme"}}
        return httpx.Response(200, json={"data": {"viewer": viewer, "teams": pages[after]}})

    source.add("POST", URL, handler=answer)
    resources = await connect(source, teams=[]).discover()
    assert len(resources) == 120


async def test_estimate_sums_the_issues_of_each_team():
    source = linear(teams=[team("ENG", issueCount=120), team("DOCS", issueCount=30)])
    estimate = await connect(source, teams=["ENG", "DOCS"]).estimate()
    assert estimate.items == 150
    assert estimate.note == "The count includes archived issues. Comments are not counted."


async def test_estimate_without_comments():
    estimate = await connect(linear(), comments=False).estimate()
    assert estimate.note == "The count includes archived issues."


async def test_estimate_reports_an_unreadable_team():
    with pytest.raises(PermissionLostError, match="team HR"):
        await connect(linear(), teams=["HR"]).estimate()


async def test_complexity_and_rate_limits_surface_as_plain_errors():
    source = MockSource()
    source.add(
        "POST",
        URL,
        status=400,
        json={
            "errors": [
                {
                    "message": "Query too complex",
                    "extensions": {"code": "GRAPHQL_VALIDATION_FAILED"},
                }
            ]
        },
    )
    result = await connect(source).check()
    assert result.message == "Linear refused the request: Query too complex"

    limited = MockSource()
    limited.add(
        "POST",
        URL,
        status=400,
        headers={"X-RateLimit-Requests-Reset": "1"},
        json={
            "errors": [{"message": "Rate limit exceeded", "extensions": {"code": "RATELIMITED"}}]
        },
    )
    with pytest.raises(RateLimitedError) as raised:
        await connect(limited).discover()
    assert raised.value.retry_after == 1.0


async def test_an_unauthorised_answer_is_an_authentication_error():
    source = MockSource()
    source.add("POST", URL, status=401, json={})
    with pytest.raises(AuthenticationError):
        await connect(source).discover()
