import json

import pytest
from jira_fakes import API, SITE, comment, connect, issue
from pydantic import ValidationError
from syna_connector_jira import AddedComment, CreatedIssue, JiraConnector, TransitionedIssue
from syna_connector_jira.actions import (
    AddCommentInput,
    CreateIssueInput,
    TransitionIssueInput,
)
from syna_connector_jira.mapping import comment_item, issue_item
from syna_connector_sdk import (
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    TransientError,
)
from syna_connector_sdk.testing import MockSource, target_finds

ISSUE = f"{API}/issue"
COMMENTS = f"{API}/issue/DOCS-12/comment"
TRANSITIONS = f"{API}/issue/DOCS-12/transitions"

TRANSITION_LIST = {
    "transitions": [
        {"id": "11", "name": "Start progress", "to": {"name": "In Progress"}},
        {"id": "31", "name": "Done", "to": {"name": "Done"}},
    ]
}


def test_actions_are_declared_with_their_schemas():
    create, comment, transition = JiraConnector.actions()
    assert (create.name, comment.name, transition.name) == (
        "create_issue",
        "add_comment",
        "transition_issue",
    )
    assert create.describe()["input_schema"]["required"] == ["project", "summary"]
    assert comment.describe()["input_schema"]["required"] == ["issue", "body"]
    assert transition.describe()["input_schema"]["required"] == ["issue", "transition"]


async def test_create_issue():
    source = MockSource()
    source.add(
        "POST",
        ISSUE,
        status=201,
        json={"id": "20012", "key": "DOCS-12", "self": f"{API}/issue/20012"},
    )
    run = connect(source)
    output = await run.action(
        "create_issue",
        {
            "project": "docs",
            "summary": "Crash on save",
            "description": "Steps:\nopen\nsave\n\nExpected: no crash",
            "issue_type": "Bug",
            "labels": ["backend"],
        },
    )
    assert output == CreatedIssue(
        id="20012", key="DOCS-12", url="https://acme.atlassian.net/browse/DOCS-12"
    )
    (request,) = source.requests
    fields = json.loads(request.content)["fields"]
    assert fields["project"] == {"key": "DOCS"}
    assert fields["issuetype"] == {"name": "Bug"}
    assert fields["summary"] == "Crash on save"
    assert fields["labels"] == ["backend"]
    assert fields["description"] == {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Steps:"},
                    {"type": "hardBreak"},
                    {"type": "text", "text": "open"},
                    {"type": "hardBreak"},
                    {"type": "text", "text": "save"},
                ],
            },
            {"type": "paragraph", "content": [{"type": "text", "text": "Expected: no crash"}]},
        ],
    }
    assert request.headers["Authorization"].startswith("Basic ")
    run.assert_no_secret_leaked(output)


async def test_create_issue_without_description_sends_none():
    source = MockSource()
    source.add("POST", ISSUE, status=201, json={"id": "1", "key": "DOCS-1"})
    await connect(source).action("create_issue", {"project": "DOCS", "summary": "Hi"})
    fields = json.loads(source.requests[0].content)["fields"]
    assert "description" not in fields
    assert fields["issuetype"] == {"name": "Task"}


async def test_create_issue_rejected_by_jira_is_explained():
    source = MockSource()
    source.add(
        "POST",
        ISSUE,
        status=400,
        json={"errorMessages": [], "errors": {"issuetype": "Specify a valid issue type"}},
    )
    source.add("POST", ISSUE, status=403, json={"errorMessages": ["No permission"]})
    run = connect(source)
    with pytest.raises(
        ConnectorError, match="did not accept the issue: Specify a valid issue type"
    ):
        await run.action("create_issue", {"project": "DOCS", "summary": "Hi", "issue_type": "X"})
    with pytest.raises(PermissionLostError, match="cannot create issues in the project DOCS"):
        await run.action("create_issue", {"project": "DOCS", "summary": "Hi"})


async def test_add_comment():
    source = MockSource()
    source.add("POST", COMMENTS, status=201, json={"id": "10077"})
    output = await connect(source).action(
        "add_comment", {"issue": "docs-12", "body": "Fixed in v2."}
    )
    assert output == AddedComment(
        id="10077", url="https://acme.atlassian.net/browse/DOCS-12?focusedCommentId=10077"
    )
    assert json.loads(source.requests[0].content) == {
        "body": {
            "type": "doc",
            "version": 1,
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Fixed in v2."}]}
            ],
        }
    }


async def test_add_comment_to_a_missing_issue():
    source = MockSource()
    source.add("POST", COMMENTS, status=404, json={"errorMessages": ["Issue does not exist"]})
    with pytest.raises(PermissionLostError, match="no issue DOCS-12"):
        await connect(source).action("add_comment", {"issue": "DOCS-12", "body": "Hello"})


@pytest.mark.parametrize("transition", ["Done", "done", "31"])
async def test_transition_issue_by_name_status_or_id(transition):
    source = MockSource()
    source.add("GET", TRANSITIONS, json=TRANSITION_LIST)
    source.add("POST", TRANSITIONS, status=204)
    output = await connect(source).action(
        "transition_issue", {"issue": "DOCS-12", "transition": transition}
    )
    assert output == TransitionedIssue(
        key="DOCS-12", status="Done", url="https://acme.atlassian.net/browse/DOCS-12"
    )
    assert json.loads(source.requests[1].content) == {"transition": {"id": "31"}}


async def test_transition_issue_by_target_status():
    source = MockSource()
    source.add("GET", TRANSITIONS, json=TRANSITION_LIST)
    source.add("POST", TRANSITIONS, status=204)
    output = await connect(source).action(
        "transition_issue", {"issue": "DOCS-12", "transition": "in progress"}
    )
    assert output.status == "In Progress"
    assert json.loads(source.requests[1].content) == {"transition": {"id": "11"}}


async def test_unavailable_transition_lists_the_possible_ones():
    source = MockSource()
    source.add("GET", TRANSITIONS, json=TRANSITION_LIST)
    with pytest.raises(ConnectorError) as raised:
        await connect(source).action("transition_issue", {"issue": "DOCS-12", "transition": "Ship"})
    assert raised.value.message == (
        "The issue DOCS-12 cannot move with 'Ship' now. "
        "Available transitions: Start progress, Done."
    )
    assert len(source.requests) == 1


async def test_transition_needing_more_fields_is_explained():
    source = MockSource()
    source.add("GET", TRANSITIONS, json=TRANSITION_LIST)
    source.add(
        "POST",
        TRANSITIONS,
        status=400,
        json={"errorMessages": [], "errors": {"resolution": "Resolution is required."}},
    )
    with pytest.raises(ConnectorError, match="Resolution is required") as raised:
        await connect(source).action("transition_issue", {"issue": "DOCS-12", "transition": "Done"})
    assert "move the issue in Jira" in raised.value.fix


async def test_transition_of_a_hidden_issue():
    source = MockSource()
    source.add("GET", TRANSITIONS, status=404, json={"errorMessages": ["Issue does not exist"]})
    with pytest.raises(PermissionLostError, match="no issue DOCS-12"):
        await connect(source).action("transition_issue", {"issue": "DOCS-12", "transition": "Done"})


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("create_issue", {"project": "OPS", "summary": "Crash"}),
        ("add_comment", {"issue": "OPS-1", "body": "Hello"}),
        ("transition_issue", {"issue": "OPS-1", "transition": "Done"}),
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
        ("create_issue", {"project": "DOCS", "summary": ""}),
        ("create_issue", {"project": "DOCS", "summary": "Hi", "labels": ["two words"]}),
        ("create_issue", {"project": "not a key", "summary": "Hi"}),
        ("add_comment", {"issue": "DOCS", "body": "Hello"}),
        ("add_comment", {"issue": "DOCS-1", "body": ""}),
        ("transition_issue", {"issue": "DOCS-0", "transition": "Done"}),
        ("transition_issue", {"issue": "DOCS-1", "transition": ""}),
    ],
)
async def test_invalid_input_never_reaches_jira(name, data):
    source = MockSource()
    with pytest.raises(ValidationError):
        await connect(source).action(name, data)
    assert source.requests == []


async def test_a_failed_write_is_not_sent_twice():
    source = MockSource()
    source.add("POST", ISSUE, status=502)
    run = connect(source)
    with pytest.raises(TransientError):
        await run.action("create_issue", {"project": "DOCS", "summary": "Crash"})
    assert len(source.requests) == 1
    assert run.sleeps == []


async def test_a_short_rate_limit_on_a_write_is_waited_out():
    source = MockSource()
    source.add(
        "POST",
        COMMENTS,
        status=429,
        headers={"Retry-After": "5", "RateLimit-Reason": "jira-per-issue-on-write"},
    )
    source.add("POST", COMMENTS, status=201, json={"id": "10077"})
    run = connect(source)
    output = await run.action("add_comment", {"issue": "DOCS-12", "body": "Hello"})
    assert output.id == "10077"
    assert run.sleeps == [5.0]


def test_comments_and_transitions_name_the_imported_issue_they_change():
    actions = {spec.name: spec for spec in JiraConnector.actions()}
    imported = issue_item(SITE, issue(12))
    reply = comment_item(SITE, "20012", "DOCS-12", comment(1))
    for name, payload in (
        ("add_comment", AddCommentInput(issue="docs-12", body="Hi")),
        ("transition_issue", TransitionIssueInput(issue="DOCS-12", transition="Done")),
    ):
        (target,) = actions[name].targets(payload)
        assert target_finds(target, imported)
        assert not target_finds(target, reply)
        assert not target_finds(target, issue_item(SITE, issue(13)))
    assert actions["create_issue"].targets(CreateIssueInput(project="DOCS", summary="x")) == ()
