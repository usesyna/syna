import json

import pytest
from syna_connector_sdk import ConnectorError, InvalidConfigurationError, PermissionLostError
from syna_connector_sdk.testing import MockSource, target_finds
from syna_connector_youtrack import AddCommentInput, YouTrackConnector
from syna_connector_youtrack.actions import commented
from syna_connector_youtrack.mapping import issue_item
from youtrack_fakes import API, SITE, connect, issue, project


def api(*, found: str = "ABC", status: int = 200) -> MockSource:
    source = MockSource()
    source.add("GET", f"{API}/admin/projects", json=[project()])
    source.add("GET", f"{API}/issues/ABC-1", json={"project": {"shortName": found}})
    created = {"id": "2-9", "idReadable": "ABC-9"}
    refused = {"error_description": "Priority is required"}
    source.add("POST", f"{API}/issues", status=status, json=created if status == 200 else refused)
    source.add("POST", f"{API}/issues/ABC-1/comments", status=status, json={"id": "4-9"})
    return source


def sent(source: MockSource) -> dict:
    return next(json.loads(r.content) for r in source.requests if r.method == "POST")


def test_actions_are_declared():
    create, remark = YouTrackConnector.actions()
    assert create.describe()["input_schema"]["required"] == ["project", "summary"]
    assert remark.describe()["input_schema"]["required"] == ["issue", "text"]


async def test_create_issue():
    source = api()
    output = await connect(source).action(
        "create_issue", {"project": "abc", "summary": "Broken", "description": "It **is**."}
    )
    assert (output.key, output.url) == ("ABC-9", f"{SITE}/issue/ABC-9")
    assert sent(source) == {
        "project": {"id": "0-1"},
        "summary": "Broken",
        "description": "It **is**.",
    }


async def test_add_comment():
    source = api()
    output = await connect(source).action("add_comment", {"issue": "abc-1", "text": "Done"})
    assert (output.id, output.url) == ("4-9", f"{SITE}/issue/ABC-1")
    assert sent(source) == {"text": "Done"}


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("create_issue", {"project": "OPS", "summary": "x"}),
        ("add_comment", {"issue": "OPS-1", "text": "x"}),
    ],
)
async def test_actions_stay_in_the_projects_of_the_connection(name, data):
    source = api()
    with pytest.raises(InvalidConfigurationError):
        await connect(source).action(name, data)
    assert source.requests == []


async def test_an_issue_that_moved_away_is_not_commented():
    source = api(found="OPS")
    with pytest.raises(PermissionLostError):
        await connect(source).action("add_comment", {"issue": "ABC-1", "text": "x"})
    assert all(r.method == "GET" for r in source.requests)


@pytest.mark.parametrize(("status", "error"), [(403, PermissionLostError), (400, ConnectorError)])
async def test_refusals_are_explained(status, error):
    with pytest.raises(error, match=r"create|Priority is required"):
        await connect(api(status=status)).action("create_issue", {"project": "ABC", "summary": "x"})


def test_the_comment_target_finds_the_imported_issue():
    target = commented(AddCommentInput(issue="ABC-1", text="x"))
    assert target_finds(target, issue_item(SITE, issue(1)))
