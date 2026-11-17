"""What happens to private and internal repositories, in each of the three modes."""

import pytest
from github_fakes import (
    API,
    REPO_ID,
    Memory,
    add_releases,
    comment,
    commit_sha,
    connect,
    connect_all,
    delivery,
    github,
    issue,
    queries,
    release,
    repository,
    repository_with_files,
)
from syna_connector_github.mapping import Repository, issue_item
from syna_connector_sdk import ItemDelete, ItemUpsert, PermissionLostError
from syna_connector_sdk.testing import MockSource

C1 = commit_sha("one")
ISSUES = "/repos/octo/app/issues"
# Everything a repository left: its ids start with its numeric id.
GONE = [ItemDelete(f"{REPO_ID}#", prefix=True), ItemDelete(f"{REPO_ID}:", prefix=True)]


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
    assert result.events[: len(GONE)] == GONE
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
    assert result.events[: len(GONE)] == GONE
    assert result.cursor == {"repositories": {"octo/app": {"skipped": True}}}
    assert queries(source, ISSUES) == []

    # Public again: imported from scratch.
    public = repo()
    back = await connect_all(public, private_repositories="skip").pull(result.cursor)
    assert "since" not in queries(public, ISSUES)[0]
    assert len(back.upserts) == 4
    assert "skipped" not in back.cursor["repositories"]["octo/app"]


async def test_a_removal_lists_nothing_even_for_issues_stored_by_an_earlier_version():
    # A cursor of an earlier version: its issues were stored without the repository as parent.
    imported = {"repositories": {"octo/app": {"issues": "2026-02-01T10:00:00Z"}}}
    source = github(issues=[issue(n) for n in range(1, 101)], private=True)
    result = await connect_all(source, private_repositories="skip").pull(imported)
    assert result.events[: len(GONE)] == GONE
    assert result.deletes == [f"{REPO_ID}#", f"{REPO_ID}:"]
    assert [request.url.path for request in source.requests] == ["/repos/octo/app"]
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
    assert events[:2] == GONE
    first_upsert = next(i for i, event in enumerate(events) if isinstance(event, ItemUpsert))
    assert not [event for event in events[first_upsert:] if isinstance(event, ItemDelete)]

    memory = Memory().apply(first.events).apply(result.events)
    assert len(memory.items) == 6
    assert all(item.restricted for item in memory.items.values())


async def stranded(memory: Memory) -> Memory:
    """Add what the parents of a repository do not reach."""
    # A comment delivered before its issue was ever imported.
    orphan = await connect_all(MockSource()).webhook(
        delivery(
            "issue_comment", {"action": "created", "issue": issue(77), "comment": comment(977, 77)}
        )
    )
    # An issue an earlier version stored, without the repository as parent.
    legacy = issue_item(Repository.from_api(repository()), issue(78), pull_request=False)
    memory.apply(orphan.events)
    memory.apply([ItemUpsert(legacy.model_copy(update={"parent_external_id": None}))])
    assert {f"{REPO_ID}#comment-977", f"{REPO_ID}#78"} <= set(memory.items)
    return memory


async def other_repository() -> dict:
    source = github(
        issues=[issue(1, repo="octo/lib")],
        comments=[comment(5, 1, repo="octo/lib")],
        repo="octo/lib",
        repo_id=42,
    )
    result = await connect(source, repositories=["octo/lib"]).pull()
    return {item.external_id: item for item in result.upserts}


async def test_privatisation_removes_comments_without_their_issue_and_legacy_issues():
    first = await connect_all(everything()).pull()
    memory = await stranded(Memory().apply(first.events))
    other = await other_repository()
    memory.items.update(other)

    result = await connect_all(MockSource(), private_repositories="skip").webhook(privatized())
    assert memory.apply(result.events).items == other


async def test_a_repository_gone_removes_comments_without_their_issue_and_legacy_issues():
    first = await connect_all(everything()).pull()
    memory = await stranded(Memory().apply(first.events))
    other = await other_repository()
    memory.items.update(other)

    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app", status=404, json={"message": "Not Found"})
    result = await connect_all(source).pull(first.cursor, raise_errors=False)
    assert isinstance(result.error, PermissionLostError)
    assert memory.apply(result.events).items == other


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
