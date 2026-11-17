import json

import pytest
from github_fakes import API, SECRETS, connect, issue, repository
from pydantic import ValidationError
from syna_connector_github import AddedComment, CreatedIssue, GitHubConnector
from syna_connector_github.actions import AddCommentInput, CreateIssueInput
from syna_connector_github.mapping import Repository, issue_item
from syna_connector_sdk import (
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    TransientError,
)
from syna_connector_sdk.testing import MockSource, target_finds

ISSUES = f"{API}/repos/octo/app/issues"
COMMENTS = f"{API}/repos/octo/app/issues/12/comments"


def test_actions_are_declared_with_their_schemas():
    create, comment = GitHubConnector.actions()
    assert (create.name, comment.name) == ("create_issue", "add_comment")
    assert create.describe()["input_schema"]["required"] == ["repository", "title"]
    assert comment.describe()["input_schema"]["required"] == ["repository", "number", "body"]
    assert set(create.describe()["output_schema"]["properties"]) == {"number", "url"}


async def test_create_issue():
    source = MockSource()
    source.add(
        "POST",
        ISSUES,
        status=201,
        json={"number": 12, "html_url": "https://github.com/octo/app/issues/12"},
    )
    run = connect(source)
    output = await run.action(
        "create_issue",
        {"repository": "octo/app", "title": "Crash", "body": "Steps", "labels": ["bug"]},
    )
    assert output == CreatedIssue(number=12, url="https://github.com/octo/app/issues/12")
    (request,) = source.requests
    assert json.loads(request.content) == {"title": "Crash", "body": "Steps", "labels": ["bug"]}
    assert request.headers["Authorization"] == f"Bearer {SECRETS['access_token']}"
    run.assert_no_secret_leaked(output)


async def test_add_comment():
    source = MockSource()
    url = "https://github.com/octo/app/issues/12#issuecomment-77"
    # GitHub ignores case in repository names, and so does the check against the connection.
    source.add(
        "POST",
        f"{API}/repos/Octo/App/issues/12/comments",
        status=201,
        json={"id": 77, "html_url": url},
    )
    output = await connect(source).action(
        "add_comment", {"repository": "Octo/App", "number": 12, "body": "Fixed in v2."}
    )
    assert output == AddedComment(id=77, url=url)
    assert json.loads(source.requests[0].content) == {"body": "Fixed in v2."}


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("create_issue", {"repository": "octo/other", "title": "Crash"}),
        ("add_comment", {"repository": "octo/other", "number": 1, "body": "Hello"}),
    ],
)
async def test_actions_stay_inside_the_connection(name, data):
    source = MockSource()
    with pytest.raises(InvalidConfigurationError, match="not part of this connection"):
        await connect(source).action(name, data)
    assert source.requests == []


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("create_issue", {"repository": "octo/app", "title": ""}),
        ("create_issue", {"repository": "not a repository", "title": "Crash"}),
        ("add_comment", {"repository": "octo/app", "number": 0, "body": "Hello"}),
        ("add_comment", {"repository": "octo/app", "number": 1, "body": ""}),
    ],
)
async def test_invalid_input_never_reaches_github(name, data):
    source = MockSource()
    with pytest.raises(ValidationError):
        await connect(source).action(name, data)
    assert source.requests == []


@pytest.mark.parametrize("status", [403, 404])
async def test_create_issue_without_write_access(status):
    source = MockSource()
    source.add("POST", ISSUES, status=status, json={"message": "Not Found"})
    with pytest.raises(PermissionLostError) as raised:
        await connect(source).action("create_issue", {"repository": "octo/app", "title": "Crash"})
    assert raised.value.message == "The token cannot create issues in the repository octo/app."
    assert raised.value.fix == "Grant the token write access to Issues on GitHub."


async def test_add_comment_to_a_missing_issue():
    source = MockSource()
    source.add("POST", COMMENTS, status=404, json={"message": "Not Found"})
    with pytest.raises(PermissionLostError, match="no issue or pull request #12"):
        await connect(source).action(
            "add_comment", {"repository": "octo/app", "number": 12, "body": "Hello"}
        )


async def test_issues_turned_off_and_rejected_requests_are_explained():
    source = MockSource()
    source.add("POST", ISSUES, status=410, json={"message": "Issues are disabled"})
    source.add("POST", ISSUES, status=422, json={"message": "Validation Failed"})
    run = connect(source)
    with pytest.raises(ConnectorError, match="Issues are turned off"):
        await run.action("create_issue", {"repository": "octo/app", "title": "Crash"})
    with pytest.raises(ConnectorError, match="did not accept the request: Validation Failed"):
        await run.action("create_issue", {"repository": "octo/app", "title": "Crash"})


async def test_a_failed_write_is_not_sent_twice():
    source = MockSource()
    source.add("POST", ISSUES, status=502)
    run = connect(source)
    with pytest.raises(TransientError):
        await run.action("create_issue", {"repository": "octo/app", "title": "Crash"})
    assert len(source.requests) == 1
    assert run.sleeps == []


async def test_a_short_rate_limit_on_a_write_is_waited_out():
    source = MockSource()
    source.add("POST", COMMENTS, status=403, headers={"Retry-After": "5"})
    source.add("POST", COMMENTS, status=201, json={"id": 77, "html_url": "https://x.test/c"})
    run = connect(source)
    output = await run.action(
        "add_comment", {"repository": "octo/app", "number": 12, "body": "Hello"}
    )
    assert output.id == 77
    assert run.sleeps == [5.0]


def test_a_comment_names_the_imported_issue_or_pull_request_it_goes_to():
    create, comment = GitHubConnector.actions()
    repo = Repository.from_api(repository())
    targets = comment.targets(AddCommentInput(repository="Octo/App", number=12, body="Hi"))

    for imported in (
        issue_item(repo, issue(12), pull_request=False),
        issue_item(repo, issue(12, pull_request=True), pull_request=True),
    ):
        assert any(target_finds(target, imported) for target in targets)
    other = issue_item(repo, issue(13), pull_request=False)
    assert not any(target_finds(target, other) for target in targets)
    assert create.targets(CreateIssueInput(repository="octo/app", title="New")) == ()
