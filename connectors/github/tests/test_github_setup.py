import pytest
from github_fakes import API, connect, github, issue, queries, repository, user
from pydantic import ValidationError
from syna_connector_github import GitHubConfig, GitHubConnector
from syna_connector_sdk import PermissionLostError
from syna_connector_sdk.testing import MockSource


def test_manifest_describes_the_setup_form():
    described = GitHubConnector.manifest.describe()
    assert described["key"] == "github"
    assert described["capabilities"] == ["actions", "discovery", "pull", "webhook"]
    assert described["discovery_field"] == "repositories"
    config = described["config_schema"]["properties"]
    assert config["repositories"]["title"] == "Repositories"
    assert config["issues"]["default"] is True
    assert config["api_url"]["default"] == "https://api.github.com"
    assert "required" not in described["config_schema"]
    # The token is optional: public repositories can be read without one.
    assert "required" not in described["secrets_schema"]


def test_configuration_is_validated():
    config = GitHubConfig(repositories=[" octo/app "], api_url="https://ghe.example/api/v3/")
    assert config.repositories == ["octo/app"]
    assert config.api_url == "https://ghe.example/api/v3"
    with pytest.raises(ValidationError):
        GitHubConfig(repositories=["https://github.com/octo/app"])
    with pytest.raises(ValidationError):
        GitHubConfig(api_url="ghe.example")


async def test_check_confirms_what_the_token_can_read():
    source = github(issues=[issue(1)])
    source.add("GET", f"{API}/user", json=user("ada"))
    result = await connect(source).check()
    assert result.ok
    assert result.message == "Connected as ada. 1 repository can be read."
    assert queries(source, "/repos/octo/app/issues") == [{"per_page": "1"}]


async def test_check_before_choosing_repositories():
    source = MockSource()
    source.add("GET", f"{API}/user", json=user("ada"))
    result = await connect(source, repositories=[]).check()
    assert result.ok
    assert result.message == "Connected as ada. Choose the repositories to import."


async def test_check_names_the_repository_the_token_cannot_read():
    source = github()
    source.add("GET", f"{API}/user", json=user("ada"))
    source.add("GET", f"{API}/repos/octo/secret", status=404, json={"message": "Not Found"})
    result = await connect(source, repositories=["octo/app", "octo/secret"]).check()
    assert not result.ok
    assert result.message == "The token cannot read the repository octo/secret."
    assert "has access to it" in result.fix


async def test_check_explains_a_missing_issues_permission():
    source = MockSource()
    source.add("GET", f"{API}/user", json=user("ada"))
    source.add("GET", f"{API}/repos/octo/app", json=repository())
    source.add("GET", f"{API}/repos/octo/app/issues", status=403, json={"message": "Forbidden"})
    result = await connect(source).check()
    assert not result.ok
    assert result.message == (
        "The token can see the repository octo/app but cannot read its issues."
    )
    assert result.fix == "Grant the token read access to Issues and Pull requests on GitHub."


async def test_check_with_a_rejected_token():
    source = MockSource()
    source.add("GET", f"{API}/user", status=401, json={"message": "Bad credentials"})
    result = await connect(source).check()
    assert not result.ok
    assert result.message.startswith("GitHub rejected the access token")
    assert result.fix


async def test_check_accepts_tokens_that_cannot_read_the_user():
    source = github()
    source.add("GET", f"{API}/user", status=403, json={"message": "Not accessible"})
    result = await connect(source).check()
    assert result.ok
    assert result.message == "Connected. 1 repository can be read."


async def test_discover_lists_every_page_of_readable_repositories():
    source = MockSource()
    source.add(
        "GET",
        f"{API}/user/repos",
        json=[repository("octo/app")],
        headers={"Link": f'<{API}/user/repos?per_page=100&page=2>; rel="next"'},
    )
    source.add("GET", f"{API}/user/repos", params={"page": 2}, json=[repository("octo/docs", 42)])
    run = connect(source, repositories=[])
    resources = await run.discover()
    assert [(r.id, r.name, r.description, r.url) for r in resources] == [
        (
            "octo/app",
            "octo/app",
            "Public, default branch main. About octo/app",
            "https://github.com/octo/app",
        ),
        (
            "octo/docs",
            "octo/docs",
            "Public, default branch main. About octo/docs",
            "https://github.com/octo/docs",
        ),
    ]
    assert len(source.requests) == 2
    run.assert_no_secret_leaked(resources)


async def test_estimate_counts_without_listing():
    source = MockSource()
    source.add(
        "GET",
        f"{API}/search/issues",
        params={"q": "repo:octo/app is:issue"},
        json={"total_count": 120},
    )
    source.add(
        "GET", f"{API}/search/issues", params={"q": "repo:octo/app is:pr"}, json={"total_count": 30}
    )
    last = f"{API}/repos/octo/app/issues/comments?per_page=1&page=450"
    source.add(
        "GET",
        f"{API}/repos/octo/app/issues/comments",
        json=[{"id": 1}],
        headers={"Link": f'<{last}>; rel="last"'},
    )
    estimate = await connect(source).estimate()
    assert estimate.items == 600
    assert estimate.note is None
    assert len(source.requests) == 3


async def test_estimate_follows_the_scope_of_the_import():
    source = MockSource()
    source.add(
        "GET",
        f"{API}/search/issues",
        params={"q": "repo:octo/app is:issue updated:>=2026-01-01"},
        json={"total_count": 12},
    )
    source.add("GET", f"{API}/repos/octo/app/issues/comments", json=[{"id": 1}])
    estimate = await connect(source, pull_requests=False, start_date="2026-01-01").estimate()
    assert estimate.items == 13
    assert estimate.note == "Comments are counted for issues and pull requests together."
    assert queries(source, "/repos/octo/app/issues/comments") == [
        {"per_page": "1", "since": "2026-01-01T00:00:00Z"}
    ]


async def test_estimate_reports_an_unreadable_repository():
    source = MockSource()
    source.add("GET", f"{API}/search/issues", status=422, json={"message": "Validation Failed"})
    with pytest.raises(PermissionLostError, match="octo/app"):
        await connect(source).estimate()
