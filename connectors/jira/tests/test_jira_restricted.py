"""Content that Jira restricts: skipped by default, imported and flagged on request."""

import pytest
from jira_fakes import API, FIELDS, comment, connect, delivery, event_payload, issue, jira
from syna_connector_jira import JiraConnector
from syna_connector_sdk import ItemDelete, ItemUpsert
from syna_connector_sdk.testing import MockSource

LEVEL = {"id": "10100", "name": "Staff only"}
HIDDEN = {"type": "role", "value": "Administrators"}
ISSUE = f"{API}/issue/20001"
COMMENT = f"{API}/issue/20001/comment/900"


def flags(result) -> dict[str, bool]:
    return {item.external_id: item.restricted for item in result.upserts}


def source_with(security=None, visibility=None) -> MockSource:
    return jira(
        [
            issue(1, comments=[comment(900)]),
            issue(2, security=security, comments=[comment(901, visibility=visibility)]),
        ]
    )


def test_the_option_defaults_to_skip():
    config = JiraConnector.manifest.config_model(site_url="https://acme.atlassian.net")
    assert config.restricted_content == "skip"
    field = type(config).model_fields["restricted_content"]
    assert field.title
    assert field.description


async def test_import_flags_restricted_issues_and_their_comments():
    result = await connect(source_with(security=LEVEL), restricted_content="import").pull()
    assert flags(result) == {
        "20001": False,
        "20001#comment-900": False,
        "20002": True,
        "20002#comment-901": True,
    }
    assert result.deletes == []


async def test_import_flags_a_restricted_comment_of_a_visible_issue():
    result = await connect(source_with(visibility=HIDDEN), restricted_content="import").pull()
    assert flags(result)["20002"] is False
    assert flags(result)["20002#comment-901"] is True
    assert result.deletes == []


async def test_skip_keeps_removing_restricted_content():
    result = await connect(source_with(security=LEVEL)).pull()
    assert flags(result) == {"20001": False, "20001#comment-900": False}
    assert result.deletes == ["20002"]
    assert not any(item.restricted for item in result.upserts)


async def test_content_becoming_restricted_is_reemitted_with_the_flag():
    before = await connect(source_with(), restricted_content="import").pull()
    after = await connect(source_with(security=LEVEL), restricted_content="import").pull()
    assert flags(before)["20002"] is False
    assert flags(after)["20002"] is True
    assert after.deletes == []


async def test_content_no_longer_restricted_loses_the_flag():
    before = await connect(source_with(security=LEVEL), restricted_content="import").pull()
    after = await connect(source_with(), restricted_content="import").pull()
    assert flags(before)["20002"] is True
    assert flags(after)["20002"] is False


async def test_switching_from_skip_to_import_and_back():
    source = source_with(security=LEVEL)
    skipped = await connect(source).pull()
    imported = await connect(source_with(security=LEVEL), restricted_content="import").pull()
    skipped_again = await connect(source_with(security=LEVEL)).pull()
    assert "20002" not in flags(skipped)
    assert flags(imported)["20002"] is True
    assert skipped_again.deletes == ["20002"]


def issue_source(**answer) -> MockSource:
    source = MockSource()
    source.add("GET", f"{API}/field", json=FIELDS)
    source.add("GET", ISSUE, **answer)
    return source


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("import", [True]), ("skip", [])],
)
async def test_webhook_issue_event(mode, expected):
    source = issue_source(json=issue(1, security=LEVEL))
    result = await connect(source, restricted_content=mode).webhook(
        delivery(event_payload("jira:issue_updated"))
    )
    if expected:
        (event,) = result.events
        assert isinstance(event, ItemUpsert)
        assert event.item.restricted
    else:
        assert result.events == (ItemDelete("20001"),)


async def test_webhook_unrestricted_issue_is_not_flagged():
    source = issue_source(json=issue(1))
    result = await connect(source, restricted_content="import").webhook(
        delivery(event_payload("jira:issue_updated"))
    )
    assert result.events[0].item.restricted is False


@pytest.mark.parametrize(
    ("issue_security", "visibility", "flagged"),
    [(LEVEL, None, True), (None, HIDDEN, True), (None, None, False)],
    ids=["restricted-issue", "restricted-comment", "open"],
)
async def test_webhook_comment_event_in_import_mode(issue_security, visibility, flagged):
    source = MockSource()
    source.add(
        "GET", ISSUE, json={"id": "20001", "key": "DOCS-1", "fields": {"security": issue_security}}
    )
    source.add("GET", COMMENT, json=comment(900, visibility=visibility))
    payload = event_payload("comment_created", comment={"id": "900", "body": "x"})
    result = await connect(source, restricted_content="import").webhook(delivery(payload))
    (event,) = result.events
    assert event.item.restricted is flagged


async def test_webhook_comment_event_in_skip_mode_removes_restricted_comments():
    source = MockSource()
    source.add("GET", ISSUE, json={"id": "20001", "key": "DOCS-1", "fields": {"security": LEVEL}})
    payload = event_payload("comment_created", comment={"id": "900", "body": "x"})
    result = await connect(source).webhook(delivery(payload))
    assert result.events == (ItemDelete("20001#comment-900"),)
