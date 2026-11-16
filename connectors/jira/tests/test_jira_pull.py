import base64
from datetime import UTC, datetime

import pytest
from jira_fakes import (
    API,
    SECRETS,
    SPRINT_FIELD,
    comment,
    connect,
    issue,
    jira,
    page,
    queries,
)
from syna_connector_sdk import (
    AuthenticationError,
    PermissionLostError,
    RateLimitedError,
)
from syna_connector_sdk.testing import MockSource

SEARCH = f"{API}/search/jql"
ORDER = " ORDER BY updated ASC, key ASC"


def minute(index: int) -> str:
    return f"2026-03-01T{index // 60:02d}:{index % 60:02d}:00.000+0000"


def jqls(source: MockSource) -> list[str]:
    return [query["jql"] for query in queries(source, "/search/jql")]


async def test_first_sync_imports_issues_and_their_comments():
    source = jira(
        [
            issue(
                1,
                "2026-02-01T10:00:00.000+0000",
                comments=[comment(900), comment(901, body=None)],
                parent={"id": "20000", "key": "DOCS-0", "fields": {"summary": "Big epic"}},
                **{SPRINT_FIELD: [{"name": "Sprint 4"}, {"name": "Sprint 5"}]},
            ),
            issue(2, "2026-02-02T10:30:00.000+0100", priority=None, assignee=None),
        ]
    )
    run = connect(source)
    result = await run.pull()

    first, first_comment, second_comment, second = result.upserts
    assert first.external_id == "20001"
    assert first.type == "issue"
    assert first.title == "DOCS-1: Summary 1"
    assert first.body == "Description 1"
    assert first.url == "https://acme.atlassian.net/browse/DOCS-1"
    assert (first.author.name, first.author.external_id) == ("Ada Lovelace", "557058:ada")
    assert first.created_at == datetime(2026, 1, 1, 9, tzinfo=UTC)
    assert first.updated_at == datetime(2026, 2, 1, 10, tzinfo=UTC)
    assert first.labels == ("backend",)
    assert first.metadata == {
        "project": "DOCS",
        "key": "DOCS-1",
        "status": "In Progress",
        "status_category": "In Progress",
        "type": "Task",
        "priority": "High",
        "assignee": "Grace Hopper",
        "parent": "DOCS-0",
        "parent_summary": "Big epic",
        "sprint": "Sprint 5",
    }

    assert first_comment.external_id == "20001#comment-900"
    assert first_comment.type == "comment"
    assert first_comment.title is None
    assert first_comment.body == "Comment 900"
    assert first_comment.parent_external_id == "20001"
    assert first_comment.url == "https://acme.atlassian.net/browse/DOCS-1?focusedCommentId=900"
    assert first_comment.author.name == "Grace Hopper"
    assert second_comment.body == ""

    assert "priority" not in second.metadata
    assert "assignee" not in second.metadata

    assert result.cursor == {"projects": {"DOCS": {"issues": "2026-02-02T09:30:00.000Z"}}}
    (query,) = queries(source, "/search/jql")
    assert query["jql"] == f"project = 10000{ORDER}"
    assert query["maxResults"] == "100"
    assert query["fields"].split(",")[-2:] == [SPRINT_FIELD, "comment"]
    assert "description" in query["fields"]
    pair = f"{SECRETS['email']}:{SECRETS['api_token']}".encode()
    assert source.requests[0].headers["Authorization"] == f"Basic {base64.b64encode(pair).decode()}"
    run.assert_no_secret_leaked(result)


async def test_long_searches_restart_from_the_newest_minute_without_duplicates():
    first_page = [issue(n, minute(n)) for n in range(1, 101)]
    # The next search restarts from the last minute, so its issue comes back once more.
    second_page = [issue(100, minute(100)), issue(101, minute(101))]
    source = jira()
    source.add("GET", SEARCH, json=page(first_page, token="t2"))
    source.add(
        "GET",
        SEARCH,
        params={"jql": f'project = 10000 AND updated >= "2026-03-01 01:40"{ORDER}'},
        json=page(second_page),
    )

    result = await connect(source, comments=False).pull()

    assert [item.metadata["key"] for item in result.upserts] == [f"DOCS-{n}" for n in range(1, 102)]
    assert "nextPageToken" not in queries(source, "/search/jql")[1]
    assert [c["projects"]["DOCS"]["issues"] for c in result.checkpoints] == [
        "2026-03-01T01:40:00.000Z",
        "2026-03-01T01:41:00.000Z",
    ]


async def test_a_full_page_updated_in_the_same_minute_follows_the_page_token():
    same = "2026-03-01T00:00:10.000+0000"
    source = MockSource()
    source.add("GET", f"{API}/myself", json={"timeZone": "UTC"})
    source.add("GET", f"{API}/field", json=[])
    source.add("GET", f"{API}/project/DOCS", json={"id": "10000", "key": "DOCS"})
    source.add("GET", SEARCH, json=page([issue(n, same) for n in range(1, 101)], token="t2"))
    restart = f'project = 10000 AND updated >= "2026-03-01 00:00"{ORDER}'
    source.add(
        "GET",
        SEARCH,
        params={"jql": restart},
        json=page([issue(n, same) for n in range(1, 101)], token="t3"),
    )
    source.add(
        "GET",
        SEARCH,
        params={"jql": restart, "nextPageToken": "t3"},
        json=page([issue(101, same), issue(102, "2026-03-01T00:01:05.000+0000")]),
    )

    result = await connect(source, comments=False).pull()

    assert [item.metadata["key"] for item in result.upserts] == [f"DOCS-{n}" for n in range(1, 103)]
    assert [q.get("nextPageToken") for q in queries(source, "/search/jql")] == [None, None, "t3"]
    assert result.cursor["projects"]["DOCS"]["issues"] == "2026-03-01T00:01:05.000Z"


async def test_next_sync_asks_only_for_what_changed_in_the_account_time_zone():
    cursor = {"projects": {"DOCS": {"issues": "2026-02-02T09:30:59.000Z"}}}
    source = jira(
        [issue(2, "2026-02-02T09:30:59.000+0000"), issue(4, "2026-02-05T10:00:00Z")],
        time_zone="Europe/Rome",
    )
    result = await connect(source).pull(cursor)

    # 09:30 UTC is 10:30 in Rome, and JQL compares by the minute in the account time zone.
    assert jqls(source) == [f'project = 10000 AND updated >= "2026-02-02 10:30"{ORDER}']
    assert [item.metadata["key"] for item in result.upserts] == ["DOCS-2", "DOCS-4"]
    assert result.cursor == {"projects": {"DOCS": {"issues": "2026-02-05T10:00:00.000Z"}}}


async def test_resume_after_a_checkpoint_continues_from_its_cursor():
    source = jira()
    source.add("GET", SEARCH, json=page([issue(n, minute(n)) for n in range(1, 101)], token="t2"))
    source.add(
        "GET",
        SEARCH,
        params={"jql": f'project = 10000 AND updated >= "2026-03-01 01:40"{ORDER}'},
        status=500,
    )
    run = connect(source, comments=False)
    interrupted = await run.pull(raise_errors=False)
    assert interrupted.error is not None
    assert len(interrupted.upserts) == 100
    assert interrupted.cursor == {"projects": {"DOCS": {"issues": "2026-03-01T01:40:00.000Z"}}}

    resumed_source = jira([issue(100, minute(100)), issue(101, minute(101))])
    resumed = await connect(resumed_source, comments=False).pull(interrupted.cursor)
    assert jqls(resumed_source) == [f'project = 10000 AND updated >= "2026-03-01 01:40"{ORDER}']
    assert [item.metadata["key"] for item in resumed.upserts] == ["DOCS-100", "DOCS-101"]


async def test_each_project_keeps_its_own_cursor():
    source = jira(DOCS="10000", OPS="10001")
    source.add(
        "GET",
        SEARCH,
        params={"jql": f'project = 10000 AND updated >= "2026-01-15 00:00"{ORDER}'},
        json=page([issue(1, "2026-02-01T10:00:00.000+0000")]),
    )
    source.add(
        "GET",
        SEARCH,
        params={"jql": f"project = 10001{ORDER}"},
        json=page([issue(1, "2026-04-01T10:00:00.000+0000", key="OPS")]),
    )
    cursor = {"projects": {"DOCS": {"issues": "2026-01-15T00:00:00.000Z"}}}
    result = await connect(source, projects=["DOCS", "OPS"]).pull(cursor)

    assert [item.metadata["key"] for item in result.upserts] == ["DOCS-1", "OPS-1"]
    assert result.cursor == {
        "projects": {
            "DOCS": {"issues": "2026-02-01T10:00:00.000Z"},
            "OPS": {"issues": "2026-04-01T10:00:00.000Z"},
        }
    }


async def test_start_date_bounds_the_first_sync_only():
    source = jira([issue(1, "2026-02-01T10:00:00.000+0000")])
    result = await connect(source, start_date="2026-01-01").pull()
    assert jqls(source) == [f'project = 10000 AND updated >= "2026-01-01"{ORDER}']

    again = jira([])
    await connect(again, start_date="2026-01-01").pull(result.cursor)
    assert jqls(again) == [f'project = 10000 AND updated >= "2026-02-01 10:00"{ORDER}']


async def test_long_conversations_are_read_page_by_page():
    source = jira([issue(1, comments=[comment(1)], total=3)])
    comments = f"{API}/issue/20001/comment"
    source.add(
        "GET",
        comments,
        json={"comments": [comment(1), comment(2)], "startAt": 0, "maxResults": 2, "total": 3},
    )
    source.add(
        "GET",
        comments,
        params={"startAt": 2},
        json={"comments": [comment(3)], "startAt": 2, "maxResults": 2, "total": 3},
    )
    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == [
        "20001",
        "20001#comment-1",
        "20001#comment-2",
        "20001#comment-3",
    ]
    assert queries(source, "/issue/20001/comment")[0] == {"orderBy": "created", "maxResults": "100"}


async def test_restricted_issues_and_comments_are_not_imported():
    hidden = {"type": "role", "value": "Administrators"}
    source = jira(
        [
            issue(1, comments=[comment(900), comment(901, visibility=hidden)]),
            issue(2, security={"id": "10100", "name": "Staff only"}, comments=[comment(902)]),
        ]
    )
    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == ["20001", "20001#comment-900"]
    assert result.deletes == ["20001#comment-901", "20002"]


async def test_comments_can_be_left_out():
    source = jira([issue(1, comments=[comment(900)])])
    result = await connect(source, comments=False).pull()
    assert [item.type for item in result.upserts] == ["issue"]
    assert "comment" not in queries(source, "/search/jql")[0]["fields"].split(",")


async def test_a_site_without_sprints_still_syncs():
    source = MockSource()
    source.add("GET", f"{API}/myself", json={"accountId": "557058:ada"})
    source.add("GET", f"{API}/field", json=[])
    source.add("GET", f"{API}/project/DOCS", json={"id": "10000", "key": "DOCS"})
    source.add("GET", SEARCH, json=page([issue(1)]))
    result = await connect(source).pull()
    assert "sprint" not in result.upserts[0].metadata
    assert SPRINT_FIELD not in queries(source, "/search/jql")[0]["fields"]


async def test_short_rate_limit_is_waited_out():
    source = jira()
    source.add(
        "GET",
        SEARCH,
        status=429,
        headers={
            "Retry-After": "3",
            "X-RateLimit-Reset": "2026-03-01T00:00:03Z",
            "RateLimit-Reason": "jira-burst-based",
        },
    )
    source.add("GET", SEARCH, json=page([issue(1)]))
    run = connect(source)
    result = await run.pull()
    assert run.sleeps == [3.0]
    assert len(result.upserts) == 1


async def test_exhausted_rate_limit_stops_the_sync_at_the_last_checkpoint():
    source = jira()
    source.add("GET", SEARCH, json=page([issue(n, minute(n)) for n in range(1, 101)], token="t2"))
    source.add(
        "GET",
        SEARCH,
        params={"jql": f'project = 10000 AND updated >= "2026-03-01 01:40"{ORDER}'},
        status=429,
        headers={"Retry-After": "1800", "RateLimit-Reason": "jira-quota-tenant-based"},
    )
    run = connect(source, comments=False)
    result = await run.pull(raise_errors=False)

    assert isinstance(result.error, RateLimitedError)
    assert result.error.retry_after == 1800
    assert run.sleeps == []
    assert len(result.upserts) == 100
    assert result.cursor == {"projects": {"DOCS": {"issues": "2026-03-01T01:40:00.000Z"}}}


async def test_temporary_errors_are_retried():
    source = jira()
    source.add("GET", SEARCH, status=503)
    source.add("GET", SEARCH, json=page([issue(1)]))
    run = connect(source)
    result = await run.pull()
    assert len(run.sleeps) == 1
    assert len(result.upserts) == 1


async def test_an_unreadable_project_does_not_block_the_others():
    source = jira([issue(1, "2026-02-01T10:00:00.000+0000", key="OPS")], OPS="10001")
    source.add("GET", f"{API}/project/GONE", status=404, json={"errorMessages": ["No project"]})
    run = connect(source, projects=["GONE", "OPS"])

    result = await run.pull(raise_errors=False)

    assert isinstance(result.error, PermissionLostError)
    assert result.error.message == "The account cannot read the project GONE."
    assert "remove it from the connection" in result.error.fix
    assert [item.external_id for item in result.upserts] == ["20001"]
    assert result.cursor == {"projects": {"OPS": {"issues": "2026-02-01T10:00:00.000Z"}}}


async def test_losing_access_during_the_search_is_a_permission_error():
    source = jira()
    source.add("GET", SEARCH, status=400, json={"errorMessages": ["The value does not exist"]})
    with pytest.raises(PermissionLostError, match="project DOCS"):
        await connect(source).pull()


async def test_rejected_credentials_are_explained():
    source = MockSource()
    source.add("GET", f"{API}/myself", status=401, text="Unauthorized")
    with pytest.raises(AuthenticationError) as raised:
        await connect(source).pull()
    assert raised.value.message.startswith("Jira rejected the email and API token")


async def test_no_project_means_nothing_to_do():
    source = MockSource()
    result = await connect(source, projects=[]).pull()
    assert result.events == []
    assert source.requests == []
