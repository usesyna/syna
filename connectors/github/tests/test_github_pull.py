import time
from datetime import UTC, datetime

import pytest
from github_fakes import (
    API,
    REPO_ID,
    SECRETS,
    add_repository,
    comment,
    connect,
    github,
    issue,
    queries,
    repository,
)
from syna_connector_sdk import AuthenticationError, PermissionLostError, RateLimitedError
from syna_connector_sdk.testing import MockSource

ISSUES = "/repos/octo/app/issues"
COMMENTS = "/repos/octo/app/issues/comments"
#: What the cursor of a repository records besides its positions.
KNOWN = {"id": REPO_ID, "scoped": True}


def minute(index: int) -> str:
    return f"2026-03-01T{index // 60:02d}:{index % 60:02d}:00Z"


async def test_first_sync_imports_issues_pull_requests_and_comments():
    source = github(
        issues=[
            issue(1, "2026-02-01T10:00:00Z", state="closed", state_reason="completed"),
            issue(
                2,
                "2026-02-02T10:00:00Z",
                pull_request=True,
                draft=True,
                milestone={"title": "v1"},
            ),
        ],
        comments=[
            comment(900, 1, "2026-02-01T11:00:00Z"),
            comment(901, 2, "2026-02-03T08:00:00Z", on_pull_request=True),
        ],
    )
    run = connect(source)
    result = await run.pull()

    bug, change, first_comment, second_comment = result.upserts
    assert bug.external_id == f"{REPO_ID}#1"
    assert bug.type == "issue"
    assert bug.title == "Title 1"
    assert bug.body == "Body 1"
    assert bug.url == "https://github.com/octo/app/issues/1"
    assert (bug.author.name, bug.author.external_id) == ("ada", "7")
    assert bug.created_at == datetime(2026, 1, 1, 9, tzinfo=UTC)
    assert bug.updated_at == datetime(2026, 2, 1, 10, tzinfo=UTC)
    assert bug.labels == ("bug",)
    assert bug.metadata == {
        "repository": "octo/app",
        "number": 1,
        "state": "closed",
        "state_reason": "completed",
        "assignees": ["grace"],
    }

    assert change.external_id == f"{REPO_ID}#2"
    assert change.type == "pull_request"
    assert change.metadata["milestone"] == "v1"
    assert change.metadata["merged"] is False
    assert change.metadata["draft"] is True

    assert first_comment.external_id == f"{REPO_ID}#comment-900"
    assert first_comment.type == "comment"
    assert first_comment.title is None
    assert first_comment.parent_external_id == bug.external_id
    # A comment waits for its issue; an issue never waits for its repository.
    assert (first_comment.parent_is_scope, bug.parent_is_scope) == (False, True)
    assert first_comment.url.endswith("#issuecomment-900")
    assert second_comment.parent_external_id == change.external_id

    assert result.cursor == {
        "repositories": {
            "octo/app": {
                **KNOWN,
                "issues": "2026-02-02T10:00:00Z",
                "comments": "2026-02-03T08:00:00Z",
            }
        }
    }
    assert queries(source, ISSUES) == [
        {"state": "all", "sort": "updated", "direction": "asc", "per_page": "100"}
    ]
    assert queries(source, COMMENTS) == [{"sort": "updated", "direction": "asc", "per_page": "100"}]
    sent = source.requests[0].headers
    assert sent["Authorization"] == f"Bearer {SECRETS['access_token']}"
    assert sent["X-GitHub-Api-Version"] == "2022-11-28"
    run.assert_no_secret_leaked(result)


async def test_merged_pull_request_and_deleted_author():
    merged = issue(3, pull_request=True, user=None, body=None, state="closed")
    merged["pull_request"] = {"merged_at": "2026-02-01T09:30:00Z"}
    result = await connect(github(issues=[merged])).pull()
    (item,) = result.upserts
    assert item.author is None
    assert item.body == ""
    assert item.metadata["merged"] is True


async def test_long_listings_are_read_page_by_page_without_duplicates():
    first_page = [issue(n, minute(n)) for n in range(1, 101)]
    # The next request restarts from the last timestamp, so its record comes back once more.
    second_page = [issue(100, minute(100)), issue(101, minute(101))]
    source = github(issues=first_page)
    source.add("GET", f"{API}{ISSUES}", params={"since": minute(100)}, json=second_page)

    result = await connect(source, comments=False).pull()

    numbers = [item.metadata["number"] for item in result.upserts]
    assert numbers == list(range(1, 102))
    assert [query.get("since") for query in queries(source, ISSUES)] == [None, minute(100)]
    assert [c["repositories"]["octo/app"]["issues"] for c in result.checkpoints] == [
        minute(100),
        minute(101),
    ]


async def test_a_full_page_updated_in_the_same_second_is_paged_through():
    same = "2026-03-01T00:00:00Z"
    source = github(issues=[issue(n, same) for n in range(1, 101)])
    source.add(
        "GET",
        f"{API}{ISSUES}",
        params={"since": same},
        json=[issue(n, same) for n in range(1, 101)],
    )
    source.add(
        "GET",
        f"{API}{ISSUES}",
        params={"since": same, "page": 2},
        json=[issue(101, same), issue(102, "2026-03-01T00:00:05Z")],
    )

    result = await connect(source, comments=False).pull()

    assert [item.metadata["number"] for item in result.upserts] == list(range(1, 103))
    assert [query.get("page") for query in queries(source, ISSUES)] == [None, None, "2"]
    assert result.cursor["repositories"]["octo/app"]["issues"] == "2026-03-01T00:00:05Z"


async def test_next_sync_asks_only_for_what_changed_since_the_cursor():
    cursor = {
        "repositories": {
            "octo/app": {
                **KNOWN,
                "issues": "2026-02-02T10:00:00Z",
                "comments": "2026-02-03T08:00:00Z",
            }
        }
    }
    source = github(
        issues=[issue(2, "2026-02-02T10:00:00Z"), issue(4, "2026-02-05T10:00:00Z")],
        comments=[],
    )
    result = await connect(source).pull(cursor)

    assert queries(source, ISSUES)[0]["since"] == "2026-02-02T10:00:00Z"
    assert queries(source, COMMENTS)[0]["since"] == "2026-02-03T08:00:00Z"
    assert [item.metadata["number"] for item in result.upserts] == [2, 4]
    assert result.cursor == {
        "repositories": {
            "octo/app": {
                **KNOWN,
                "issues": "2026-02-05T10:00:00Z",
                "comments": "2026-02-03T08:00:00Z",
            }
        }
    }


async def test_each_repository_keeps_its_own_cursor():
    source = MockSource()
    add_repository(source, [issue(1, "2026-02-01T10:00:00Z")], [])
    docs_issue = issue(1, "2026-04-01T10:00:00Z", repo="octo/Docs")
    add_repository(source, [docs_issue], [], repo="octo/Docs", repo_id=42)
    cursor = {"repositories": {"octo/app": {**KNOWN, "issues": "2026-01-15T00:00:00Z"}}}
    result = await connect(source, repositories=["octo/app", "octo/Docs"], comments=False).pull(
        cursor
    )

    assert queries(source, ISSUES)[0]["since"] == "2026-01-15T00:00:00Z"
    assert "since" not in queries(source, "/repos/octo/Docs/issues")[0]
    assert [item.external_id for item in result.upserts] == [f"{REPO_ID}#1", "42#1"]
    assert result.cursor == {
        "repositories": {
            "octo/app": {**KNOWN, "issues": "2026-02-01T10:00:00Z"},
            "octo/docs": {"id": 42, "scoped": True, "issues": "2026-04-01T10:00:00Z"},
        }
    }


async def test_start_date_bounds_the_first_sync_only():
    source = github(issues=[issue(1, "2026-02-01T10:00:00Z")])
    result = await connect(source, start_date="2026-01-01").pull()
    assert queries(source, ISSUES)[0]["since"] == "2026-01-01T00:00:00Z"
    assert queries(source, COMMENTS)[0]["since"] == "2026-01-01T00:00:00Z"

    again = github()
    await connect(again, start_date="2026-01-01").pull(result.cursor)
    assert queries(again, ISSUES)[0]["since"] == "2026-02-01T10:00:00Z"


async def test_only_the_chosen_kinds_are_imported():
    def source() -> MockSource:
        return github(
            issues=[issue(1), issue(2, pull_request=True)],
            comments=[comment(900, 1), comment(901, 2, on_pull_request=True)],
        )

    issues_only = await connect(source(), pull_requests=False).pull()
    assert [item.external_id for item in issues_only.upserts] == [
        f"{REPO_ID}#1",
        f"{REPO_ID}#comment-900",
    ]

    pulls_only = await connect(source(), issues=False).pull()
    assert [item.external_id for item in pulls_only.upserts] == [
        f"{REPO_ID}#2",
        f"{REPO_ID}#comment-901",
    ]

    without_comments = source()
    result = await connect(without_comments, comments=False).pull()
    assert [item.type for item in result.upserts] == ["issue", "pull_request"]
    assert queries(without_comments, COMMENTS) == []

    comments_only = source()
    result = await connect(comments_only, issues=False, pull_requests=False).pull()
    assert result.upserts == []
    assert queries(comments_only, ISSUES) == []


async def test_a_renamed_repository_keeps_its_identifiers():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", json=repository("octo/renamed"))
    source.add("GET", f"{API}/repos/octo/renamed/issues", json=[issue(1, repo="octo/renamed")])
    source.add("GET", f"{API}/repos/octo/renamed/issues/comments", json=[])
    result = await connect(source).pull()
    (item,) = result.upserts
    assert item.external_id == f"{REPO_ID}#1"
    assert item.metadata["repository"] == "octo/renamed"
    assert list(result.cursor["repositories"]) == ["octo/app"]


async def test_short_rate_limit_is_waited_out():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", json=repository())
    source.add("GET", f"{API}{ISSUES}", status=429, headers={"Retry-After": "3"})
    source.add("GET", f"{API}{ISSUES}", json=[issue(1)])
    source.add("GET", f"{API}{COMMENTS}", json=[])
    run = connect(source)
    result = await run.pull()
    assert run.sleeps == [3.0]
    assert len(result.upserts) == 1


async def test_exhausted_rate_limit_stops_the_sync_at_the_last_checkpoint():
    reset = int(time.time()) + 1800
    source = github(issues=[issue(n, minute(n)) for n in range(1, 101)])
    source.add(
        "GET",
        f"{API}{ISSUES}",
        params={"since": minute(100)},
        status=403,
        json={"message": "API rate limit exceeded"},
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)},
    )
    run = connect(source)

    with pytest.raises(RateLimitedError):
        await connect(source).pull()

    result = await run.pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert 1790 <= result.error.retry_after <= 1802
    assert run.sleeps == []
    assert len(result.upserts) == 100
    assert result.cursor == {"repositories": {"octo/app": {**KNOWN, "issues": minute(100)}}}

    # Once the limit is lifted, the next run resumes from that cursor.
    resumed_source = github(issues=[issue(100, minute(100)), issue(101, minute(101))])
    resumed = await connect(resumed_source).pull(result.cursor)
    assert queries(resumed_source, ISSUES)[0]["since"] == minute(100)
    assert [item.metadata["number"] for item in resumed.upserts] == [100, 101]


async def test_an_unreadable_repository_does_not_block_the_others():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/gone", status=404, json={"message": "Not Found"})
    add_repository(source, [issue(1, "2026-02-01T10:00:00Z")], [])
    run = connect(source, repositories=["octo/gone", "octo/app"])

    result = await run.pull(raise_errors=False)

    assert isinstance(result.error, PermissionLostError)
    assert result.error.message == "The token cannot read the repository octo/gone."
    assert "remove it from the connection" in result.error.fix
    assert [item.external_id for item in result.upserts] == [f"{REPO_ID}#1"]
    assert result.cursor == {
        "repositories": {"octo/app": {**KNOWN, "issues": "2026-02-01T10:00:00Z"}}
    }


async def test_losing_access_to_issues_is_a_permission_error():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", json=repository())
    source.add("GET", f"{API}{ISSUES}", status=403, json={"message": "Resource not accessible"})
    with pytest.raises(PermissionLostError, match="octo/app"):
        await connect(source).pull()


async def test_a_rejected_token_is_explained():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", status=401, json={"message": "Bad credentials"})
    with pytest.raises(AuthenticationError) as raised:
        await connect(source).pull()
    assert raised.value.message == (
        "GitHub rejected the access token: it is wrong, expired or revoked."
    )
    assert "new token" in raised.value.fix


async def test_github_enterprise_address_is_used():
    base = "https://github.corp.example/api/v3"
    source = MockSource()
    source.add("GET", f"{base}/repos/octo/app", json=repository())
    source.add("GET", f"{base}/repos/octo/app/issues", json=[])
    source.add("GET", f"{base}/repos/octo/app/issues/comments", json=[])
    result = await connect(source, api_url=f"{base}/").pull()
    assert result.upserts == []
    assert len(source.requests) == 3
