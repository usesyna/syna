"""Reading public repositories without a token, and what check and discover say."""

import time

import pytest
from github_fakes import (
    API,
    CONFIG,
    add_branch,
    commit_sha,
    connect_all,
    github,
    issue,
    queries,
    repository,
    repository_with_files,
    user,
)
from syna_connector_github import GitHubConnector
from syna_connector_sdk import PermissionLostError, RateLimitedError
from syna_connector_sdk.testing import ConnectorTester, MockSource

C1 = commit_sha("one")


def anonymous(source: MockSource, **config) -> ConnectorTester:
    return ConnectorTester(
        GitHubConnector(), source=source, config={**CONFIG, **config}, secrets={}
    )


def test_the_token_is_optional():
    manifest = GitHubConnector.manifest.describe()
    assert "required" not in manifest["secrets_schema"]
    assert manifest["secrets_schema"]["properties"]["access_token"]["default"] is None


async def test_a_public_repository_is_read_without_any_credentials():
    source = repository_with_files(C1, {"README.md": "# App"}, issues=[issue(1)])
    run = anonymous(source)
    result = await run.pull()
    assert [item.type for item in result.upserts] == ["issue", "document"]
    assert source.requests
    assert all("Authorization" not in request.headers for request in source.requests)


async def test_check_without_a_token_explains_the_limit_and_how_to_lift_it():
    source = github()
    add_branch(source, C1)
    result = await anonymous(source).check()
    assert result.ok
    assert result.message.startswith("Connected without an access token. 1 repository can be read.")
    assert "60 requests per hour" in result.message
    assert "Add an access token" in result.message
    assert "/user" not in [request.url.path for request in source.requests]


async def test_check_without_a_token_or_repositories_still_explains_it():
    result = await anonymous(MockSource(), repositories=[]).check()
    assert result.ok
    assert result.message.startswith("Connected without an access token. Choose the repositories")
    assert "60 requests per hour" in result.message


async def test_check_without_a_token_names_a_repository_that_is_not_public():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", status=404, json={"message": "Not Found"})
    result = await anonymous(source).check()
    assert not result.ok
    assert result.message == "The repository octo/app is not public, or it does not exist."
    assert "add an access token" in result.fix


async def test_discover_without_a_token_describes_the_repositories_typed_in():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", json=repository())
    source.add("GET", f"{API}/repos/octo/lib", json=repository("octo/lib", 42, visibility="public"))
    run = anonymous(source, repositories=["octo/app", "octo/lib"])
    resources = await run.discover()
    assert [(r.id, r.description) for r in resources] == [
        ("octo/app", "Public, default branch main. About octo/app"),
        ("octo/lib", "Public, default branch main. About octo/lib"),
    ]
    assert "/user/repos" not in [request.url.path for request in source.requests]

    assert await anonymous(MockSource(), repositories=[]).discover() == []


async def test_the_rate_limit_of_anonymous_requests_is_reported_with_its_reset_time():
    reset = int(time.time()) + 1800
    source = MockSource()
    source.add(
        "GET",
        f"{API}/repos/octo/app",
        status=403,
        json={"message": "API rate limit exceeded for 203.0.113.9"},
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)},
    )
    run = anonymous(source)
    result = await run.pull(raise_errors=False)

    assert isinstance(result.error, RateLimitedError)
    assert 1790 <= result.error.retry_after <= 1802
    assert "without an access token" in result.error.message
    assert "Add an access token" in result.error.fix
    assert run.sleeps == []


async def test_the_rate_limit_message_is_not_changed_when_there_is_a_token():
    source = MockSource()
    source.add(
        "GET",
        f"{API}/repos/octo/app",
        status=429,
        headers={"Retry-After": "900"},
    )
    result = await connect_all(source).pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert result.error.retry_after == 900
    assert result.error.message == "The source is limiting the number of requests."


async def test_pulling_a_repository_that_is_not_public_says_so():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", status=404, json={"message": "Not Found"})
    result = await anonymous(source).pull(raise_errors=False)
    assert isinstance(result.error, PermissionLostError)
    assert result.error.message == "The repository octo/app is not public, or it does not exist."


async def test_check_explains_a_token_without_access_to_the_files():
    source = github()
    source.add("GET", f"{API}/user", json=user())
    source.add("GET", f"{API}/repos/octo/app/branches/main", status=403, json={"message": "no"})
    result = await connect_all(source).check()
    assert not result.ok
    assert result.message == "The token can see the repository octo/app but cannot read its files."
    assert "Contents" in result.fix


async def test_check_says_when_a_repository_has_no_branch_of_the_chosen_name():
    source = github()
    source.add("GET", f"{API}/user", json=user())
    source.add("GET", f"{API}/repos/octo/app/branches/release", status=404, json={})
    add_branch(source, C1, "main")
    result = await connect_all(source, branch="release").check()
    assert result.ok
    assert result.message == (
        "Connected as ada. 1 repository can be read. octo/app has no branch named release: "
        "files are read from its default branch, main."
    )


async def test_check_notes_private_repositories_that_will_be_skipped_and_empty_code_settings():
    source = github(private=True)
    source.add("GET", f"{API}/user", json=user())
    result = await connect_all(source, private_repositories="skip", code=True).check()
    assert result.ok
    assert result.message == (
        "Connected as ada. 1 repository can be read. "
        "Source code is on but no paths are chosen, so none is imported. "
        "octo/app is private, so it is not imported."
    )


@pytest.mark.parametrize("private", [False, True])
async def test_discover_lists_visibility_and_default_branch(private):
    source = MockSource()
    source.add(
        "GET",
        f"{API}/user/repos",
        json=[
            repository("octo/app", private=private, default_branch="trunk", description=None),
        ],
    )
    (resource,) = await connect_all(source, repositories=[]).discover()
    expected = "Private" if private else "Public"
    assert resource.description == f"{expected}, default branch trunk."
    assert queries(source, "/user/repos") == [{"per_page": "100", "sort": "full_name"}]


async def test_discover_says_when_a_selected_repository_lacks_the_chosen_branch():
    source = MockSource()
    source.add(
        "GET", f"{API}/user/repos", json=[repository("octo/app"), repository("octo/lib", 42)]
    )
    source.add("GET", f"{API}/repos/octo/app/branches/release", status=404, json={})
    add_branch(source, C1, "main")
    resources = await connect_all(source, branch="release").discover()
    # Only the repositories already chosen are probed, not every repository of the account.
    assert resources[0].description == (
        "Public, default branch main. octo/app has no branch named release: "
        "files are read from its default branch, main. About octo/app"
    )
    assert resources[1].description == "Public, default branch main. About octo/lib"
    assert not [r for r in source.requests if "/repos/octo/lib" in r.url.path]


async def test_files_are_not_probed_when_nothing_asks_for_them():
    source = github()
    source.add("GET", f"{API}/user", json=user())
    result = await connect_all(source, documentation=False, releases=False).check()
    assert result.ok
    assert not [r for r in source.requests if "branches" in r.url.path]
