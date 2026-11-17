"""What happens to private and internal repositories, in each of the three modes."""

import time

import pytest
from github_fakes import (
    API,
    REPO_ID,
    Memory,
    add_releases,
    comment,
    commit_sha,
    connect_all,
    delivery,
    github,
    issue,
    queries,
    release,
    repository,
    repository_with_files,
)
from syna_connector_sdk import ItemDelete, ItemUpsert, PermissionLostError, RateLimitedError
from syna_connector_sdk.testing import MockSource

C1 = commit_sha("one")
ISSUES = "/repos/octo/app/issues"


def repo(**fields):
    """One repository holding an issue, a comment, a README and a release."""
    return repository_with_files(
        C1,
        {"README.md": "# App"},
        releases=[release(1)],
        issues=[issue(1, "2026-02-01T10:00:00Z")],
        comments=[comment(900, 1)],
        **fields,
    )


async def test_by_default_private_repositories_are_imported_like_the_others():
    result = await connect_all(repo(private=True)).pull()
    assert [item.type for item in result.upserts] == ["issue", "comment", "document", "release"]
    assert not any(item.restricted for item in result.upserts)
    assert "restricted" not in result.cursor["repositories"]["octo/app"]


async def test_restricted_mode_marks_everything_a_private_repository_holds():
    result = await connect_all(repo(private=True), private_repositories="restricted").pull()
    assert [item.type for item in result.upserts] == ["issue", "comment", "document", "release"]
    assert all(item.restricted for item in result.upserts)
    assert result.cursor["repositories"]["octo/app"]["restricted"] is True


async def test_restricted_mode_leaves_public_repositories_alone():
    result = await connect_all(repo(), private_repositories="restricted").pull()
    assert len(result.upserts) == 4
    assert not any(item.restricted for item in result.upserts)


async def test_internal_repositories_count_as_private():
    internal = repo(visibility="internal")
    result = await connect_all(internal, private_repositories="restricted").pull()
    assert all(item.restricted for item in result.upserts)
    skipped = await connect_all(repo(visibility="internal"), private_repositories="skip").pull()
    assert skipped.upserts == []


async def test_a_repository_that_turns_private_is_stored_again_as_restricted():
    first = await connect_all(repo(), private_repositories="restricted").pull()

    source = repo(private=True)
    result = await connect_all(source, private_repositories="restricted").pull(first.cursor)

    # Removed at once, then read again, so that what was stored openly is restricted now.
    assert result.deletes == [f"{REPO_ID}:repository", f"{REPO_ID}:files", f"{REPO_ID}:releases"]
    assert "since" not in queries(source, ISSUES)[0]
    assert [item.type for item in result.upserts] == ["issue", "comment", "document", "release"]
    assert all(item.restricted for item in result.upserts)

    # And back: the items are stored again without the restriction.
    public = repo()
    back = await connect_all(public, private_repositories="restricted").pull(result.cursor)
    assert len(back.upserts) == 4
    assert not any(item.restricted for item in back.upserts)
    assert "restricted" not in back.cursor["repositories"]["octo/app"]


async def test_changing_the_mode_to_restricted_restricts_what_was_already_imported():
    first = await connect_all(repo(private=True)).pull()
    result = await connect_all(repo(private=True), private_repositories="restricted").pull(
        first.cursor
    )
    assert len(result.upserts) == 4
    assert all(item.restricted for item in result.upserts)


async def test_skip_mode_reads_nothing_from_a_private_repository():
    source = github(private=True)
    run = connect_all(source, private_repositories="skip")
    result = await run.pull()
    assert (result.upserts, result.deletes) == ([], [])
    assert [request.url.path for request in source.requests] == ["/repos/octo/app"]
    assert result.cursor == {"repositories": {"octo/app": {"skipped": True}}}

    again = github(private=True)
    await connect_all(again, private_repositories="skip").pull(result.cursor)
    assert len(again.requests) == 1


async def test_skip_mode_still_imports_the_public_repositories():
    result = await connect_all(repo(), private_repositories="skip").pull()
    assert len(result.upserts) == 4


async def test_a_repository_that_turns_private_is_removed_in_skip_mode():
    first = await connect_all(repo(), private_repositories="skip").pull()
    assert len(first.upserts) == 4

    source = github(
        issues=[
            issue(1, "2026-02-01T10:00:00Z"),
            issue(2, "2026-02-02T10:00:00Z", pull_request=True),
        ],
        private=True,
    )
    result = await connect_all(source, private_repositories="skip").pull(first.cursor)

    assert result.upserts == []
    # Each item goes with its parent, comments with their issue: nothing is listed.
    assert result.deletes == [f"{REPO_ID}:repository", f"{REPO_ID}:files", f"{REPO_ID}:releases"]
    assert result.cursor == {"repositories": {"octo/app": {"skipped": True}}}
    assert queries(source, ISSUES) == []

    # Public again: imported from scratch.
    public = repo()
    back = await connect_all(public, private_repositories="skip").pull(result.cursor)
    assert "since" not in queries(public, ISSUES)[0]
    assert len(back.upserts) == 4
    assert "skipped" not in back.cursor["repositories"]["octo/app"]


async def test_a_removal_interrupted_by_a_rate_limit_resumes():
    def minute(index: int) -> str:
        return f"2026-03-01T{index // 60:02d}:{index % 60:02d}:00Z"

    imported = {"repositories": {"octo/app": {"issues": "2026-02-01T10:00:00Z"}}}
    source = github(issues=[issue(n, minute(n)) for n in range(1, 101)], private=True)
    source.add(
        "GET",
        f"{API}{ISSUES}",
        params={"since": minute(100)},
        status=403,
        json={"message": "API rate limit exceeded"},
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 3600)},
    )
    stopped = await connect_all(source, private_repositories="skip").pull(
        imported, raise_errors=False
    )
    assert isinstance(stopped.error, RateLimitedError)
    # What has a parent goes first; issues stored by an earlier version are listed.
    scopes = [f"{REPO_ID}:repository", f"{REPO_ID}:files", f"{REPO_ID}:releases"]
    assert stopped.deletes[:3] == scopes
    assert len(stopped.deletes) == 103
    assert stopped.cursor["repositories"]["octo/app"]["forgetting"] == minute(100)

    rest = github(issues=[issue(100, minute(100)), issue(101, minute(101))], private=True)
    result = await connect_all(rest, private_repositories="skip").pull(stopped.cursor)
    assert queries(rest, ISSUES)[0]["since"] == minute(100)
    assert result.deletes == [*scopes, f"{REPO_ID}#100", f"{REPO_ID}#101"]
    assert result.cursor == {"repositories": {"octo/app": {"skipped": True}}}


async def test_skip_mode_ignores_releases_of_private_repositories_too():
    source = github(private=True)
    add_releases(source, [release(1)])
    result = await connect_all(source, private_repositories="skip").pull()
    assert result.upserts == []
    assert not [r for r in source.requests if r.url.path.endswith("/releases")]
    assert ItemDelete not in {type(event) for event in result.events}


def everything(**fields):
    """One repository holding an issue, a pull request, a comment on each, a README and a
    release."""
    return repository_with_files(
        C1,
        {"README.md": "# App"},
        releases=[release(1)],
        issues=[
            issue(1, "2026-02-01T10:00:00Z"),
            issue(2, "2026-02-01T10:05:00Z", pull_request=True),
        ],
        comments=[comment(900, 1), comment(901, 2, "2026-02-01T11:05:00Z", on_pull_request=True)],
        **fields,
    )


def privatized():
    return delivery("repository", {"action": "privatized", "repository": repository(private=True)})


@pytest.mark.parametrize("mode", ["restricted", "skip"])
async def test_a_repository_made_private_leaves_nothing_readable_as_soon_as_github_says_so(mode):
    first = await connect_all(everything(), private_repositories=mode).pull()
    memory = Memory().apply(first.events)
    assert sorted(item.type for item in memory.items.values()) == [
        "comment",
        "comment",
        "document",
        "issue",
        "pull_request",
        "release",
    ]

    run = connect_all(MockSource(), private_repositories=mode)
    result = await run.webhook(privatized())
    assert memory.apply(result.events).items == {}
    assert run.source.requests == []


async def test_a_sync_that_finds_the_repository_private_removes_everything_without_listing_it():
    first = await connect_all(everything(), private_repositories="skip").pull()
    memory = Memory().apply(first.events)

    source = everything(private=True)
    result = await connect_all(source, private_repositories="skip").pull(first.cursor)
    assert memory.apply(result.events).items == {}
    assert [request.url.path for request in source.requests] == ["/repos/octo/app"]


async def test_a_sync_that_finds_the_repository_private_revokes_before_storing_it_restricted():
    first = await connect_all(everything(), private_repositories="restricted").pull()
    result = await connect_all(everything(private=True), private_repositories="restricted").pull(
        first.cursor
    )
    events = [event for event in result.events if isinstance(event, ItemUpsert | ItemDelete)]
    assert events[0] == ItemDelete(f"{REPO_ID}:repository")
    first_upsert = next(i for i, event in enumerate(events) if isinstance(event, ItemUpsert))
    assert not [event for event in events[first_upsert:] if isinstance(event, ItemDelete)]

    memory = Memory().apply(first.events).apply(result.events)
    assert len(memory.items) == 6
    assert all(item.restricted for item in memory.items.values())


@pytest.mark.parametrize("status", [403, 404])
async def test_a_repository_the_token_can_no_longer_read_leaves_nothing_behind(status):
    first = await connect_all(everything()).pull()
    memory = Memory().apply(first.events)

    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", status=status, json={"message": "Not Found"})
    result = await connect_all(source).pull(first.cursor, raise_errors=False)
    assert isinstance(result.error, PermissionLostError)
    assert memory.apply(result.events).items == {}
    assert [request.url.path for request in source.requests] == ["/repos/octo/app"]

    # Readable again: everything is imported again.
    back = await connect_all(everything()).pull(result.cursor)
    assert memory.apply(back.events).items == Memory().apply(first.events).items


async def test_issues_imported_before_they_had_a_repository_parent_get_it_at_the_next_sync():
    first = await connect_all(everything()).pull()
    # What an earlier version stored: issues and pull requests without a parent, and a
    # cursor that says so by not marking them.
    old = [
        ItemUpsert(event.item.model_copy(update={"parent_external_id": None}))
        if isinstance(event, ItemUpsert) and event.item.type in ("issue", "pull_request")
        else event
        for event in first.events
    ]
    cursor = {"repositories": {"octo/app": dict(first.cursor["repositories"]["octo/app"])}}
    del cursor["repositories"]["octo/app"]["scoped"]
    memory = Memory().apply(old)

    source = everything()
    upgraded = await connect_all(source).pull(cursor)
    assert "since" not in queries(source, ISSUES)[0]
    assert queries(source, "/repos/octo/app/issues/comments")[0]["since"]
    memory.apply(upgraded.events)

    result = await connect_all(MockSource(), private_repositories="skip").webhook(privatized())
    assert memory.apply(result.events).items == {}
