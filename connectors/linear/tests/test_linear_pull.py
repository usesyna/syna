import json
from datetime import UTC, datetime

import httpx
import pytest
import syna_connector_linear.connector as module
from linear_fakes import (
    SECRETS,
    URL,
    comment,
    connect,
    issue,
    linear,
    operations,
    team,
    user,
)
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
)
from syna_connector_sdk.testing import MockSource


def minute(index: int) -> str:
    return f"2026-03-01T{index // 60:02d}:{index % 60:02d}:00.000Z"


async def test_first_sync_imports_issues_and_their_comments():
    source = linear(
        [
            issue(
                1,
                "2026-02-01T10:00:00.000Z",
                project={"id": "p1", "name": "Launch"},
                cycle={"name": None, "number": 7.0},
                parent={"identifier": "ENG-9"},
                estimate=3.0,
                dueDate="2026-03-15",
                labels={"nodes": [{"name": "backend"}, {"name": "bug"}]},
            ),
            issue(2, "2026-02-02T10:30:00.000Z", assignee=None, priorityLabel="No priority"),
        ],
        [comment(1, on=1, updated="2026-02-03T08:00:00.000Z")],
    )
    run = connect(source)
    result = await run.pull()

    second, first, remark = result.upserts
    assert first.external_id == "issue-eng-1"
    assert first.type == "issue"
    assert first.title == "ENG-1: Title 1"
    assert first.body == "Description 1"
    assert first.url == "https://linear.app/acme/issue/ENG-1/title-1"
    assert (first.author.name, first.author.external_id) == ("Ada Lovelace", "user-ada")
    assert first.created_at == datetime(2026, 1, 1, 9, tzinfo=UTC)
    assert first.updated_at == datetime(2026, 2, 1, 10, tzinfo=UTC)
    assert first.labels == ("backend", "bug")
    assert first.restricted is False
    assert first.metadata == {
        "identifier": "ENG-1",
        "team": "ENG",
        "state": "In Progress",
        "state_type": "started",
        "priority": "High",
        "assignee": "Grace Hopper",
        "project": "Launch",
        "cycle": "Cycle 7",
        "parent": "ENG-9",
        "estimate": 3.0,
        "due_date": "2026-03-15",
    }
    assert "assignee" not in second.metadata
    assert second.metadata["priority"] == "No priority"

    assert remark.external_id == "comment-comment-1"
    assert remark.type == "comment"
    assert remark.title is None
    assert remark.body == "Comment 1"
    assert remark.parent_external_id == "issue-eng-1"
    assert remark.url.endswith("#comment-1")
    assert remark.author.name == "Grace Hopper"
    assert remark.metadata == {"issue": "ENG-1", "team": "ENG"}

    issues_query, comments_query = (operations(source, name)[0] for name in ("Issues", "Comments"))
    assert issues_query == {
        "filter": {"team": {"key": {"eq": "ENG"}}},
        "after": None,
        "archived": False,
    }
    assert comments_query["filter"] == {"issue": {"team": {"key": {"eq": "ENG"}}}}
    assert result.cursor == {
        "teams": {
            "ENG": {
                "mode": "open",
                "issues": {"since": "2026-02-02T10:25:00.000Z"},
                "comments": {"since": "2026-02-03T07:55:00.000Z"},
            }
        }
    }
    run.assert_no_secret_leaked(result)


async def test_the_query_stays_within_the_complexity_limit_of_linear():
    source = linear([issue(1)])
    await connect(source, comments=False).pull()
    text = source.requests[1].content.decode()
    assert "first: 50" in text
    # Page size times the cost of one issue (its fields, its objects and its labels).
    assert "labels(first: 25)" in text


async def test_authors_without_a_member_account_are_still_named():
    source = linear(
        [
            issue(1, creator=None, botActor={"name": "Zendesk"}),
            issue(2, creator=None, botActor=None),
        ],
        [comment(1, user=None, externalUser={"name": "Customer"})],
    )
    result = await connect(source).pull()
    names = [item.author.name if item.author else None for item in result.upserts]
    assert names == ["Zendesk", None, "Customer"]


async def test_every_page_is_read_and_the_position_moves_only_at_the_end():
    source = linear(
        [issue(n, minute(n)) for n in range(1, 8)],
        page_size=3,
    )
    result = await connect(source, comments=False).pull()
    assert [item.metadata["identifier"] for item in result.upserts] == [
        f"ENG-{n}" for n in (7, 6, 5, 4, 3, 2, 1)
    ]
    assert [v["after"] for v in operations(source, "Issues")] == [None, "o3", "o6"]
    # Mid-run, the newest change seen is kept apart: the run is not over, so it is not a "since".
    assert result.checkpoints[0] == {
        "teams": {"ENG": {"mode": "open", "issues": {"after": "o3", "newest": minute(7)}}}
    }
    assert result.checkpoints[1]["teams"]["ENG"]["issues"] == {"after": "o6", "newest": minute(7)}
    assert result.cursor["teams"]["ENG"]["issues"] == {"since": "2026-03-01T00:02:00.000Z"}


async def test_an_interrupted_run_resumes_from_its_page_with_the_same_window():
    everything = [issue(n, minute(n)) for n in range(1, 8)]
    healthy = linear(everything, page_size=3).transport.handler
    calls = []

    def fails_on_the_third_page(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) >= 4 else healthy(request)

    failing = MockSource()
    # The first request lists the teams, then come the pages of issues: the third fails.
    failing.add("POST", URL, handler=fails_on_the_third_page)
    interrupted = await connect(failing, comments=False).pull(raise_errors=False)
    assert isinstance(interrupted.error, TransientError)
    assert len(interrupted.upserts) == 6
    assert interrupted.cursor["teams"]["ENG"]["issues"] == {"after": "o6", "newest": minute(7)}

    resumed_source = linear([issue(n, minute(n)) for n in range(1, 8)], page_size=3)
    resumed = await connect(resumed_source, comments=False).pull(interrupted.cursor)
    assert [v["after"] for v in operations(resumed_source, "Issues")] == ["o6"]
    assert [item.metadata["identifier"] for item in resumed.upserts] == ["ENG-1"]
    # The newest change of the whole run, seen before the interruption, sets the new position.
    assert resumed.cursor["teams"]["ENG"]["issues"] == {"since": "2026-03-01T00:02:00.000Z"}


async def test_next_sync_asks_only_for_changes_since_the_overlap():
    source = linear([issue(1, minute(1)), issue(5, minute(5)), issue(9, minute(9))])
    cursor = {"teams": {"ENG": {"mode": "open", "issues": {"since": minute(4)}}}}
    result = await connect(source, comments=False).pull(cursor)

    assert operations(source, "Issues")[0] == {
        "filter": {"team": {"key": {"eq": "ENG"}}, "updatedAt": {"gte": minute(4)}},
        "after": None,
        # Archived and trashed issues are asked for, to learn what has to go.
        "archived": True,
    }
    assert [item.metadata["identifier"] for item in result.upserts] == ["ENG-9", "ENG-5"]
    assert result.cursor["teams"]["ENG"]["issues"] == {"since": "2026-03-01T00:04:00.000Z"}


async def test_a_sync_without_changes_keeps_its_position():
    cursor = {
        "teams": {
            "ENG": {
                "mode": "open",
                "issues": {"since": minute(4)},
                "comments": {"since": minute(6)},
            }
        }
    }
    result = await connect(
        linear([], []),
    ).pull(cursor)
    assert result.upserts == []
    assert result.cursor == cursor


async def test_a_first_sync_of_an_empty_team_still_records_where_it_started(monkeypatch):
    monkeypatch.setattr(module, "_now", lambda: datetime(2026, 3, 1, 12, 0, tzinfo=UTC))
    result = await connect(linear([], [])).pull()
    assert result.cursor["teams"]["ENG"]["issues"] == {"since": "2026-03-01T11:55:00.000Z"}
    assert result.cursor["teams"]["ENG"]["comments"] == {"since": "2026-03-01T11:55:00.000Z"}


async def test_start_date_bounds_the_first_sync_only():
    source = linear([issue(1, "2026-02-01T10:00:00.000Z")])
    result = await connect(source, comments=False, start_date="2026-01-01").pull()
    assert operations(source, "Issues")[0]["filter"]["updatedAt"] == {
        "gte": "2026-01-01T00:00:00.000Z"
    }
    again = linear([])
    await connect(again, comments=False, start_date="2026-01-01").pull(result.cursor)
    assert operations(again, "Issues")[0]["filter"]["updatedAt"] == {
        "gte": "2026-02-01T09:55:00.000Z"
    }


async def test_archived_and_trashed_issues_and_comments_are_removed():
    source = linear(
        [
            issue(1, minute(1), archivedAt="2026-03-01T00:01:00.000Z"),
            issue(2, minute(2), trashed=True),
            issue(3, minute(3)),
        ],
        [
            comment(1, on=3, updated=minute(4), archivedAt=minute(4)),
            comment(2, on=3, updated=minute(5)),
        ],
    )
    cursor = {
        "teams": {
            "ENG": {
                "mode": "open",
                "issues": {"since": minute(0)},
                "comments": {"since": minute(0)},
            }
        }
    }
    result = await connect(source).pull(cursor)
    assert result.deletes == ["issue-eng-2", "issue-eng-1", "comment-comment-1"]
    assert [item.external_id for item in result.upserts] == ["issue-eng-3", "comment-comment-2"]


async def test_a_first_sync_does_not_list_archived_issues():
    source = linear([issue(1, archivedAt="2026-03-01T00:01:00.000Z"), issue(2)])
    result = await connect(source, comments=False).pull()
    assert result.deletes == []
    assert [item.external_id for item in result.upserts] == ["issue-eng-2"]


async def test_comments_of_an_issue_that_is_gone_are_removed():
    gone = comment(1, updated=minute(4))
    gone["issue"]["trashed"] = True
    source = linear([], [gone])
    cursor = {"teams": {"ENG": {"mode": "open", "comments": {"since": minute(0)}}}}
    result = await connect(source).pull(cursor)
    assert result.deletes == ["comment-comment-1"]


async def test_comments_can_be_left_out():
    source = linear([issue(1)], [comment(1)])
    result = await connect(source, comments=False).pull()
    assert [item.type for item in result.upserts] == ["issue"]
    assert operations(source, "Comments") == []


async def test_comments_on_something_else_than_an_issue_are_ignored():
    project_comment = comment(1)
    source = linear([issue(1)], [project_comment])
    project_comment["issue"] = None
    result = await connect(source).pull()
    assert [item.type for item in result.upserts] == ["issue"]


async def test_comments_keep_the_passage_they_are_about_and_their_thread():
    source = linear(
        [issue(1)],
        [
            comment(
                1,
                quotedText="the first line\nthe second",
                resolvedAt="2026-02-05T00:00:00.000Z",
                body="Reword this",
            ),
            comment(2, parent={"id": "comment-1"}, updated="2026-02-01T12:00:00.000Z"),
        ],
    )
    result = await connect(source).pull()
    _, reply, quoted = result.upserts
    assert quoted.body == "> the first line\n> the second\n\nReword this"
    assert quoted.metadata == {"issue": "ENG-1", "team": "ENG", "resolved": True}
    assert reply.metadata["reply_to"] == "comment-comment-1"
    assert reply.parent_external_id == "issue-eng-1"


async def test_each_team_keeps_its_own_cursor():
    source = linear(
        [issue(1, minute(10)), issue(2, minute(20), key="WEB")],
        teams=[team("ENG"), team("WEB")],
    )
    cursor = {"teams": {"ENG": {"mode": "open", "issues": {"since": minute(5)}}}}
    result = await connect(source, teams=["ENG", "WEB"], comments=False).pull(cursor)
    filters = [v["filter"] for v in operations(source, "Issues")]
    assert filters == [
        {"team": {"key": {"eq": "ENG"}}, "updatedAt": {"gte": minute(5)}},
        {"team": {"key": {"eq": "WEB"}}},
    ]
    assert result.cursor["teams"]["ENG"]["issues"] == {"since": "2026-03-01T00:05:00.000Z"}
    assert result.cursor["teams"]["WEB"]["issues"] == {"since": "2026-03-01T00:15:00.000Z"}


async def test_a_team_the_key_cannot_see_does_not_block_the_others():
    source = linear([issue(1)], teams=[team("ENG")])
    run = connect(source, teams=["HR", "ENG"], comments=False)
    result = await run.pull(raise_errors=False)
    assert [item.external_id for item in result.upserts] == ["issue-eng-1"]
    assert isinstance(result.error, PermissionLostError)
    assert result.error.message == "The account cannot read the team HR."


async def test_no_team_chosen_imports_nothing():
    source = linear([issue(1)])
    result = await connect(source, teams=[]).pull()
    assert result.events == []
    assert source.requests == []


async def test_rejected_key_stops_the_sync_with_an_explanation():
    source = MockSource()
    source.add("POST", URL, status=401, json={})
    with pytest.raises(AuthenticationError) as raised:
        await connect(source).pull()
    assert "API key" in raised.value.message
    assert "Security & access" in raised.value.fix


async def test_a_short_rate_limit_is_waited_out():
    healthy = linear([issue(1)])
    source = MockSource()
    source.add("POST", URL, status=429, headers={"Retry-After": "7"})
    source.add("POST", URL, handler=healthy.transport.handler)
    run = connect(source, comments=False)
    result = await run.pull()
    assert len(result.upserts) == 1
    assert run.sleeps == [7.0]


async def test_a_long_rate_limit_hands_back_to_the_engine_with_the_delay():
    source = MockSource()
    source.add("POST", URL, status=429, headers={"Retry-After": "900"})
    with pytest.raises(RateLimitedError) as raised:
        await connect(source).pull()
    assert raised.value.retry_after == 900


async def test_a_rate_limit_reported_in_the_body_hands_back_to_the_engine():
    source = MockSource()
    source.add(
        "POST",
        URL,
        status=400,
        headers={"Retry-After": "120"},
        json={"errors": [{"message": "Rate limit", "extensions": {"code": "RATELIMITED"}}]},
    )
    with pytest.raises(RateLimitedError) as raised:
        await connect(source).pull()
    assert raised.value.retry_after == 120


async def test_reads_are_retried_after_a_server_error():
    healthy = linear([issue(1)])
    source = MockSource()
    source.add("POST", URL, status=503)
    source.add("POST", URL, handler=healthy.transport.handler)
    run = connect(source, comments=False)
    assert len((await run.pull()).upserts) == 1
    assert len(run.sleeps) == 1


async def test_no_secret_appears_anywhere():
    source = linear([issue(1)], [comment(1)])
    run = connect(source)
    result = await run.pull()
    run.assert_no_secret_leaked(result)
    assert SECRETS["api_key"] not in "".join(str(r.url) for r in source.requests)
    assert user()["id"] == "user-ada"


def refusing_cursors(source, *cursors: str, code: str = "BAD_USER_INPUT") -> MockSource:
    """The mocked Linear, refusing the page cursors given as an invalid argument."""
    healthy = source.transport.handler
    refused = {
        "errors": [
            {
                "message": "Argument Validation Error",
                "extensions": {"code": code, "type": "invalid input"},
            }
        ]
    }

    def answer(request):
        if json.loads(request.content)["variables"].get("after") in cursors:
            return httpx.Response(200, json=refused)
        return healthy(request)

    wrapped = MockSource()
    wrapped.add("POST", URL, handler=answer)
    return wrapped


async def test_a_page_cursor_that_linear_no_longer_knows_restarts_the_listing_once():
    issues = [issue(n, minute(n)) for n in range(1, 5)]
    source = refusing_cursors(linear(issues, page_size=3), "gone")
    stale = {
        "teams": {
            "ENG": {
                "mode": "open",
                "issues": {"since": minute(2), "after": "gone", "newest": minute(4)},
            }
        }
    }
    result = await connect(source, comments=False).pull(stale)

    # The window of the interrupted run is kept; the listing restarts from its top.
    assert [v["after"] for v in operations(source, "Issues")] == ["gone", None]
    assert {v["filter"]["updatedAt"]["gte"] for v in operations(source, "Issues")} == {minute(2)}
    assert [item.metadata["identifier"] for item in result.upserts] == [
        "ENG-4",
        "ENG-3",
        "ENG-2",
    ]
    assert result.cursor["teams"]["ENG"]["issues"] == {"since": "2026-02-28T23:59:00.000Z"}


async def test_a_refused_cursor_of_the_run_itself_is_an_error():
    issues = [issue(n, minute(n)) for n in range(1, 8)]
    source = refusing_cursors(linear(issues, page_size=3), "o3")
    with pytest.raises(ConnectorError, match="Linear refused the request"):
        await connect(source, comments=False).pull()


async def test_a_stored_cursor_is_forgiven_only_once_per_listing():
    issues = [issue(n, minute(n)) for n in range(1, 8)]
    source = refusing_cursors(linear(issues, page_size=3), "gone", "o3")
    stale = {"teams": {"ENG": {"mode": "open", "issues": {"after": "gone", "newest": minute(7)}}}}
    with pytest.raises(ConnectorError, match="Linear refused the request"):
        await connect(source, comments=False).pull(stale)
    assert [v["after"] for v in operations(source, "Issues")] == ["gone", None, "o3"]


async def test_other_refusals_of_a_stored_cursor_are_not_swallowed():
    issues = [issue(1)]
    healthy = linear(issues).transport.handler
    source = MockSource()
    source.add(
        "POST",
        URL,
        handler=lambda r: (
            httpx.Response(
                200,
                json={
                    "errors": [
                        {
                            "message": "Query too complex",
                            "extensions": {"code": "GRAPHQL_VALIDATION_FAILED"},
                        }
                    ]
                },
            )
            if json.loads(r.content)["variables"].get("after") == "gone"
            else healthy(r)
        ),
    )
    stale = {"teams": {"ENG": {"mode": "open", "issues": {"after": "gone", "newest": minute(7)}}}}
    with pytest.raises(ConnectorError, match="too complex"):
        await connect(source, comments=False).pull(stale)
