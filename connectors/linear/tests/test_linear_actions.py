import json

import httpx
import pytest
from linear_fakes import URL, connect, issue, team
from pydantic import ValidationError
from syna_connector_linear import (
    AddCommentInput,
    AddedComment,
    CreatedIssue,
    CreateIssueInput,
    LinearConnector,
)
from syna_connector_linear.mapping import issue_item
from syna_connector_sdk import (
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    TransientError,
)
from syna_connector_sdk.testing import MockSource, target_finds


def api(**answers) -> MockSource:
    """A Linear that answers each operation with the given data, by operation name."""
    source = MockSource()

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        for name, data in answers.items():
            if f"{name}" in body["query"]:
                if isinstance(data, httpx.Response):
                    return data
                return httpx.Response(200, json={"data": data})
        raise AssertionError(f"Unexpected query: {body['query']}")

    source.add("POST", URL, handler=answer)
    return source


def sent(source: MockSource, word: str) -> dict:
    return next(
        json.loads(r.content)["variables"]
        for r in source.requests
        if word in json.loads(r.content)["query"]
    )


TEAMS = {
    "teams": {"nodes": [team("ENG")], "pageInfo": {"hasNextPage": False, "endCursor": None}},
    "viewer": {"name": "Ada", "organization": {"name": "Acme", "urlKey": "acme"}},
}
CREATED = {
    "issueCreate": {
        "success": True,
        "issue": {
            "id": "i-1",
            "identifier": "ENG-12",
            "url": "https://linear.app/acme/issue/ENG-12",
        },
    }
}


def test_actions_are_declared_with_their_schemas():
    create, remark = LinearConnector.actions()
    assert (create.name, remark.name) == ("create_issue", "add_comment")
    assert create.describe()["input_schema"]["required"] == ["team", "title"]
    assert remark.describe()["input_schema"]["required"] == ["issue", "body"]


async def test_create_issue_with_everything():
    source = api(
        Teams=TEAMS,
        users={"users": {"nodes": [{"id": "user-grace"}]}},
        issueLabels={
            "issueLabels": {
                "nodes": [
                    {"id": "l-workspace", "name": "bug", "team": None},
                    {"id": "l-team", "name": "bug", "team": {"key": "ENG"}},
                    {"id": "l-other", "name": "api", "team": {"key": "WEB"}},
                    {"id": "l-api", "name": "api", "team": None},
                ]
            }
        },
        issueCreate=CREATED,
    )
    run = connect(source)
    output = await run.action(
        "create_issue",
        {
            "team": "eng",
            "title": "Fix the login",
            "description": "It fails.",
            "assignee": "grace@acme.example",
            "labels": ["bug", "api"],
            "priority": "urgent",
        },
    )
    assert output == CreatedIssue(
        id="i-1", identifier="ENG-12", url="https://linear.app/acme/issue/ENG-12"
    )
    assert sent(source, "issueCreate")["input"] == {
        "teamId": "team-eng",
        "title": "Fix the login",
        "description": "It fails.",
        "priority": 1,
        "assigneeId": "user-grace",
        "labelIds": ["l-team", "l-api"],
    }
    assert sent(source, "users")["filter"] == {"email": {"eqIgnoreCase": "grace@acme.example"}}
    run.assert_no_secret_leaked(output)


async def test_create_issue_with_only_what_is_required():
    source = api(Teams=TEAMS, issueCreate=CREATED)
    await connect(source).action("create_issue", {"team": "ENG", "title": "Plain"})
    assert sent(source, "issueCreate")["input"] == {"teamId": "team-eng", "title": "Plain"}


async def test_priority_none_is_sent_as_zero():
    source = api(Teams=TEAMS, issueCreate=CREATED)
    await connect(source).action(
        "create_issue", {"team": "ENG", "title": "Plain", "priority": "none"}
    )
    assert sent(source, "issueCreate")["input"]["priority"] == 0


async def test_create_issue_only_in_the_teams_of_the_connection():
    source = api()
    with pytest.raises(InvalidConfigurationError, match="team WEB is not part"):
        await connect(source).action("create_issue", {"team": "WEB", "title": "Nope"})
    assert source.requests == []


async def test_create_issue_in_a_team_the_key_cannot_see():
    empty = {**TEAMS, "teams": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}
    with pytest.raises(PermissionLostError, match="cannot see the team ENG"):
        await connect(api(Teams=empty)).action("create_issue", {"team": "ENG", "title": "Nope"})


async def test_create_issue_for_somebody_who_is_not_a_member():
    source = api(Teams=TEAMS, users={"users": {"nodes": []}})
    with pytest.raises(ConnectorError, match=r"no member of the workspace with the email x@y\.z"):
        await connect(source).action(
            "create_issue", {"team": "ENG", "title": "Nope", "assignee": "x@y.z"}
        )
    assert "issueCreate" not in "".join(r.content.decode() for r in source.requests)


async def test_create_issue_with_a_label_that_does_not_exist():
    source = api(Teams=TEAMS, issueLabels={"issueLabels": {"nodes": []}})
    with pytest.raises(ConnectorError) as raised:
        await connect(source).action(
            "create_issue", {"team": "ENG", "title": "Nope", "labels": ["urgent-ish"]}
        )
    assert raised.value.message == "There is no label named 'urgent-ish' for the team ENG."
    assert "Create the label" in raised.value.fix


async def test_create_issue_that_linear_does_not_create():
    source = api(Teams=TEAMS, issueCreate={"issueCreate": {"success": False, "issue": None}})
    with pytest.raises(ConnectorError, match="did not create the issue"):
        await connect(source).action("create_issue", {"team": "ENG", "title": "Nope"})


async def test_create_issue_is_never_repeated_after_a_server_error():
    source = api(Teams=TEAMS, issueCreate=httpx.Response(503))
    with pytest.raises(TransientError):
        await connect(source).action("create_issue", {"team": "ENG", "title": "Once"})
    assert sum("issueCreate" in r.content.decode() for r in source.requests) == 1


async def test_create_issue_without_permission():
    forbidden = httpx.Response(
        200, json={"errors": [{"message": "Forbidden", "extensions": {"code": "FORBIDDEN"}}]}
    )
    source = api(Teams=TEAMS, issueCreate=forbidden)
    with pytest.raises(PermissionLostError) as raised:
        await connect(source).action("create_issue", {"team": "ENG", "title": "Nope"})
    assert "member of the team" in raised.value.fix


async def test_add_comment():
    source = api(
        issue={"issue": {"id": "i-1", "team": {"key": "ENG"}}},
        commentCreate={
            "commentCreate": {
                "success": True,
                "comment": {"id": "c-9", "url": "https://linear.app/acme/issue/ENG-12#comment-c-9"},
            }
        },
    )
    run = connect(source)
    output = await run.action("add_comment", {"issue": "eng-12", "body": "Looks **right**."})
    assert output == AddedComment(id="c-9", url="https://linear.app/acme/issue/ENG-12#comment-c-9")
    assert sent(source, "issue(id")["id"] == "ENG-12"
    assert sent(source, "commentCreate")["input"] == {
        "issueId": "i-1",
        "body": "Looks **right**.",
    }


async def test_add_comment_only_in_the_teams_of_the_connection():
    source = api()
    with pytest.raises(InvalidConfigurationError, match="team WEB"):
        await connect(source).action("add_comment", {"issue": "WEB-1", "body": "Hi"})
    assert source.requests == []

    # An old identifier still finds an issue that has moved to another team since.
    moved = api(issue={"issue": {"id": "i-2", "team": {"key": "WEB"}}})
    with pytest.raises(PermissionLostError):
        await connect(moved).action("add_comment", {"issue": "ENG-1", "body": "Hi"})
    assert not any("commentCreate" in r.content.decode() for r in moved.requests)


async def test_add_comment_to_an_issue_that_does_not_exist():
    missing = httpx.Response(
        200,
        json={
            "errors": [
                {"message": "Entity not found: Issue", "extensions": {"type": "invalid input"}}
            ]
        },
    )
    with pytest.raises(PermissionLostError, match="no issue ENG-99"):
        await connect(api(issue=missing)).action("add_comment", {"issue": "ENG-99", "body": "Hi"})


async def test_add_comment_that_linear_does_not_add():
    source = api(
        issue={"issue": {"id": "i-1", "team": {"key": "ENG"}}},
        commentCreate={"commentCreate": {"success": False, "comment": None}},
    )
    with pytest.raises(ConnectorError, match="did not add the comment"):
        await connect(source).action("add_comment", {"issue": "ENG-1", "body": "Hi"})


def test_inputs_are_validated():
    for data in (
        {"team": "ENG", "title": ""},
        {"team": "e-ng", "title": "x"},
        {"team": "ENG", "title": "x", "priority": "asap"},
    ):
        with pytest.raises(ValidationError):
            CreateIssueInput(**data)
    for data in ({"issue": "12", "body": "x"}, {"issue": "ENG-1", "body": ""}):
        with pytest.raises(ValidationError):
            AddCommentInput(**data)


def test_a_comment_names_the_imported_issue_it_goes_to():
    actions = {spec.name: spec for spec in LinearConnector.actions()}
    (target,) = actions["add_comment"].targets(AddCommentInput(issue="eng-12", body="Hi"))
    assert target_finds(target, issue_item(issue(12)))
    assert not target_finds(target, issue_item(issue(13)))
    assert actions["create_issue"].targets(CreateIssueInput(team="ENG", title="x")) == ()
