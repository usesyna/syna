"""Synchronization of documentation, source files and releases."""

import pytest
from github_fakes import (
    API,
    REPO_ID,
    add_branch,
    add_compare,
    add_files,
    add_releases,
    add_repository,
    change,
    comment,
    commit_sha,
    connect,
    connect_all,
    github,
    issue,
    release,
    repository_with_files,
    sha_of,
)
from syna_connector_github.config import DEFAULT_EXCLUDE_PATHS
from syna_connector_sdk import ItemDelete, RateLimitedError
from syna_connector_sdk.testing import MockSource

C1, C2, C3 = commit_sha("one"), commit_sha("two"), commit_sha("three")
SCOPE = f"{REPO_ID}:files"
DOCS = {
    "README.md": "---\ntitle: x\n---\n# Octo App\n\nIt does things.\n",
    "docs/setup.rst": "Setup\n=====\n\nRun it.\n",
    "docs/notes.txt": "plain notes",
    "CHANGELOG": "1.0 first release",
    "src/app.py": "print('hi')\n",
    "package-lock.json": "{}",
    "docs/logo.png": b"\x89PNG\0\0",
    "node_modules/pkg/README.md": "# pkg",
}


def files_run(source: MockSource, **config):
    """A connection that imports files only."""
    return connect_all(
        source, releases=False, issues=False, pull_requests=False, comments=False, **config
    )


def paths(source: MockSource) -> list[str]:
    return [request.url.path for request in source.requests]


def file_id(path: str) -> str:
    return f"{REPO_ID}:file:{path}"


def ids(result) -> list[str]:
    return [item.external_id for item in result.upserts]


async def test_defaults_keep_the_old_behaviour_and_add_documentation_and_releases():
    old = github(issues=[issue(1), issue(2, pull_request=True)], comments=[comment(900, 1)])
    before = await connect(old).pull()

    source = github(issues=[issue(1), issue(2, pull_request=True)], comments=[comment(900, 1)])
    add_branch(source, C1)
    add_files(source, C1, {"README.md": "# App"})
    add_releases(source, [release(7)])
    after = await connect_all(source).pull()

    # What was imported before is imported identically, in the same order, and comes first.
    assert after.upserts[:3] == before.upserts
    assert [item.type for item in after.upserts[3:]] == ["document", "release"]
    cursor = after.cursor["repositories"]["octo/app"]
    assert {key: cursor[key] for key in ("id", "scoped", "issues", "comments")} == before.cursor[
        "repositories"
    ]["octo/app"]


async def test_an_existing_connection_picks_up_its_files_on_the_next_sync():
    cursor = {"repositories": {"octo/app": {"issues": "2026-02-01T10:00:00Z"}}}
    source = repository_with_files(
        C1, {"README.md": "# App"}, issues=[issue(1, "2026-02-01T10:00:00Z")], releases=[]
    )
    result = await connect_all(source, comments=False).pull(cursor)
    assert ids(result) == [f"{REPO_ID}#1", file_id("README.md")]
    assert result.cursor["repositories"]["octo/app"]["issues"] == "2026-02-01T10:00:00Z"


async def test_a_full_sync_imports_the_documentation_and_nothing_else():
    source = repository_with_files(C1, DOCS)
    run = files_run(source)
    result = await run.pull()

    assert ids(result) == [
        file_id("CHANGELOG"),
        file_id("README.md"),
        file_id("docs/notes.txt"),
        file_id("docs/setup.rst"),
    ]
    readme = result.upserts[1]
    assert readme.title == "Octo App"
    assert readme.body.startswith("# Octo App")
    assert readme.url == "https://github.com/octo/app/blob/main/README.md"
    assert readme.metadata["branch"] == "main"
    assert result.upserts[3].body_format == "text"

    files = result.cursor["repositories"]["octo/app"]["files"]
    assert (files["head"], files["name"]) == (C1, "octo/app")
    assert "target" not in files
    # One request lists the whole tree, and only the matching blobs are read.
    assert paths(source).count("/repos/octo/app/git/trees/" + C1) == 1
    assert len([path for path in paths(source) if "/git/blobs/" in path]) == 4
    run.assert_no_secret_leaked(result)


async def test_source_code_is_imported_only_for_the_chosen_paths():
    source = repository_with_files(
        C1, {**DOCS, "src/lib/util.py": "x = 1\n", "main.go": "package x"}
    )
    result = await files_run(source, code=True, code_paths=["src/**/*.py"]).pull()
    code = [item for item in result.upserts if item.type == "code"]
    assert [item.external_id for item in code] == [
        file_id("src/app.py"),
        file_id("src/lib/util.py"),
    ]
    assert code[1].body == "```python\nx = 1\n```\n"

    without_paths = repository_with_files(C1, DOCS)
    result = await files_run(without_paths, code=True).pull()
    assert {item.type for item in result.upserts} == {"document"}


async def test_a_truncated_tree_is_read_folder_by_folder_and_skips_excluded_folders():
    files = {**DOCS, "docs/deep/guide.md": "# Deep", "node_modules/pkg/x/y.md": "# y"}
    source = repository_with_files(C1, files, truncated=True)
    result = await files_run(source).pull()

    expected = [
        file_id("CHANGELOG"),
        file_id("README.md"),
        file_id("docs/deep/guide.md"),
        file_id("docs/notes.txt"),
        file_id("docs/setup.rst"),
    ]
    assert sorted(ids(result)) == expected
    tree_paths = [path for path in paths(source) if "/git/trees/" in path]
    assert f"/repos/octo/app/git/trees/tree-{C1}/docs" in tree_paths
    assert f"/repos/octo/app/git/trees/tree-{C1}/docs/deep" in tree_paths
    assert not [path for path in tree_paths if "node_modules" in path]


async def test_binary_oversized_and_surplus_files_are_skipped_and_reported():
    files = {
        "docs/a.md": "# A",
        "docs/b.md": "# B",
        "docs/c.md": "# C",
        "docs/big.md": "x" * 3000,
        "docs/data.dat": b"ab\0cd",
        "docs/latin.txt": b"caf\xe9",
    }
    source = repository_with_files(C1, files)
    run = files_run(source, max_file_size_kb=2, max_files_per_repository=4)
    result = await run.pull()

    assert ids(result) == [file_id("docs/a.md"), file_id("docs/b.md"), file_id("docs/c.md")]
    # The oversized file is known from the tree, so it is never downloaded.
    assert sha_of(b"x" * 3000) not in " ".join(paths(source))
    report = "\n".join(run.logs)
    assert "octo/app: Skipped 1 file larger than 2 KB." in report
    assert "octo/app: Skipped 1 file beyond the limit of 4 per repository." in report
    assert "octo/app: Skipped 1 file that could not be read as text." in report


async def test_the_file_cap_applies_in_path_order():
    source = repository_with_files(C1, {f"docs/{name}.md": f"# {name}" for name in "dcba"})
    result = await files_run(source, max_files_per_repository=2).pull()
    assert ids(result) == [file_id("docs/a.md"), file_id("docs/b.md")]


async def test_an_empty_repository_has_nothing_to_import():
    source = github()
    source.add(
        "GET", f"{API}/repos/octo/app/branches/main", status=404, json={"message": "Not Found"}
    )
    result = await files_run(source).pull()
    assert result.upserts == []
    assert "files" not in result.cursor.get("repositories", {}).get("octo/app", {})


async def test_the_next_sync_applies_what_changed_between_commits():
    first = await files_run(
        repository_with_files(
            C1,
            {
                "README.md": "# App",
                "docs/a.md": "# A",
                "docs/b.md": "# B",
                "docs/old.md": "# Old",
            },
        )
    ).pull()

    source = repository_with_files(
        C2,
        {
            "README.md": "# App 2",
            "docs/a.md": "# A",
            "docs/new.md": "# New",
            "docs/renamed.md": "# Old",
            "src/app.py": "x",
            "node_modules/x/readme.md": "# x",
        },
    )
    add_compare(
        source,
        C1,
        C2,
        [
            change("README.md", "# App 2", "modified"),
            change("docs/new.md", "# New"),
            change("docs/b.md", "", "removed"),
            change("docs/renamed.md", "# Old", "renamed", previous_filename="docs/old.md"),
            change("src/app.py", "x", "modified"),
            change("node_modules/x/readme.md", "# x"),
        ],
    )
    result = await files_run(source).pull(first.cursor)

    assert [type(event).__name__ for event in result.events if not hasattr(event, "cursor")] == [
        "ItemUpsert",
        "ItemUpsert",
        "ItemDelete",
        "ItemDelete",
        "ItemUpsert",
    ]
    assert ids(result) == [file_id("README.md"), file_id("docs/new.md"), file_id("docs/renamed.md")]
    assert result.upserts[0].title == "App 2"
    assert result.deletes == [file_id("docs/b.md"), file_id("docs/old.md")]
    assert result.cursor["repositories"]["octo/app"]["files"]["head"] == C2
    # The tree is listed once, to apply the cap; unchanged files are not downloaded.
    assert len([path for path in paths(source) if "/git/trees/" in path]) == 1
    assert sha_of(b"# A") not in " ".join(paths(source))


async def test_nothing_is_read_when_the_branch_did_not_move():
    first = await files_run(repository_with_files(C1, {"README.md": "# App"})).pull()
    source = repository_with_files(C1, {})
    result = await files_run(source).pull(first.cursor)
    assert (result.upserts, result.deletes) == ([], [])
    assert result.cursor == first.cursor
    assert not [path for path in paths(source) if "/compare/" in path or "/git/" in path]


async def test_a_copied_file_keeps_its_source_and_a_file_that_outgrew_the_limit_goes():
    first = await files_run(
        repository_with_files(C1, {"docs/a.md": "# A", "docs/b.md": "# B"}), max_file_size_kb=1
    ).pull()

    source = repository_with_files(
        C2,
        {
            "docs/a.md": "# A",
            "docs/copy.md": "# A",
            "docs/b.md": "x" * 2000,
            "docs/blob.md": b"\0\1",
        },
    )
    add_compare(
        source,
        C1,
        C2,
        [
            change("docs/copy.md", "# A", "copied", previous_filename="docs/a.md"),
            change("docs/b.md", "x" * 2000, "modified"),
            change("docs/blob.md", b"\0\1", "added"),
        ],
    )
    result = await files_run(source, max_file_size_kb=1).pull(first.cursor)

    assert ids(result) == [file_id("docs/copy.md")]
    assert result.deletes == [file_id("docs/b.md"), file_id("docs/blob.md")]


@pytest.mark.parametrize("how", ["missing", "rewritten", "invalid"])
async def test_when_commits_cannot_be_compared_everything_is_read_again(how):
    first = await files_run(
        repository_with_files(C1, {"README.md": "# App", "docs/gone.md": "# Gone"})
    ).pull()

    source = repository_with_files(C2, {"README.md": "# App 2"})
    url = f"{API}/repos/octo/app/compare/{C1}...{C2}"
    if how == "missing":
        source.add("GET", url, status=404, json={"message": "Not Found"})
    elif how == "invalid":
        source.add("GET", url, status=422, json={"message": "No common ancestor"})
    elif how == "rewritten":
        add_compare(source, C1, C2, [change("README.md", "x", "modified")], status="diverged")
    result = await files_run(source).pull(first.cursor)

    # Deleting the parent removes the files that disappeared; the rest comes back.
    assert result.events[0] == ItemDelete(SCOPE)
    assert ids(result) == [file_id("README.md")]
    assert result.upserts[0].title == "App 2"
    assert result.cursor["repositories"]["octo/app"]["files"]["head"] == C2


@pytest.mark.parametrize("changed", [300, 301])
async def test_a_comparison_cut_at_300_files_is_not_trusted_and_everything_is_read_again(changed):
    first = await files_run(
        repository_with_files(C1, {"README.md": "# App", "docs/gone.md": "# Gone"})
    ).pull()

    source = repository_with_files(C2, {"README.md": "# App 2"})
    # As GitHub answers: at most 300 files, listed on the first page only; later pages
    # carry more commits and no files.
    files = [change(f"docs/f{n:03}.md", "x") for n in range(changed)][:300]
    url = f"{API}/repos/octo/app/compare/{C1}...{C2}"
    source.add("GET", url, json={"status": "ahead", "files": files})
    for page in (2, 3):
        source.add("GET", url, params={"page": page}, json={"status": "ahead", "files": []})
    result = await files_run(source).pull(first.cursor)

    assert result.events[0] == ItemDelete(SCOPE)
    assert ids(result) == [file_id("README.md")]
    assert result.cursor["repositories"]["octo/app"]["files"]["head"] == C2
    assert len([path for path in paths(source) if "/compare/" in path]) == 1


async def test_a_comparison_under_300_files_is_applied():
    first = await files_run(repository_with_files(C1, {"README.md": "# App"})).pull()
    source = repository_with_files(C2, {})
    add_compare(source, C1, C2, [change(f"src/f{n:03}.py", "x") for n in range(299)])
    result = await files_run(source).pull(first.cursor)
    assert (result.upserts, result.deletes) == ([], [])
    assert result.cursor["repositories"]["octo/app"]["files"]["head"] == C2


def blobs_read(source: MockSource) -> list[str]:
    return [path.rsplit("/", 1)[1] for path in paths(source) if "/git/blobs/" in path]


async def capped_change(before: dict[str, str], after: dict[str, str], changes, **config):
    """A sync capped at one file, then the next one after ``changes`` turned before into after."""
    first = await files_run(repository_with_files(C1, before), max_files_per_repository=1).pull()
    source = repository_with_files(C2, after)
    add_compare(source, C1, C2, changes)
    result = await files_run(source, max_files_per_repository=1, **config).pull(first.cursor)
    return first, source, result


async def test_a_change_to_a_file_beyond_the_cap_does_not_import_it():
    first, source, result = await capped_change(
        {"docs/a.md": "# A", "docs/b.md": "# B"},
        {"docs/a.md": "# A", "docs/b.md": "# B 2"},
        [change("docs/b.md", "# B 2", "modified")],
    )
    assert ids(first) == [file_id("docs/a.md")]
    assert ids(result) == []
    assert file_id("docs/a.md") not in result.deletes
    assert blobs_read(source) == []


async def test_a_file_added_before_the_others_in_path_order_takes_the_place_of_the_last():
    _, source, result = await capped_change(
        {"docs/a.md": "# A", "docs/b.md": "# B"},
        {"docs/0.md": "# Zero", "docs/a.md": "# A", "docs/b.md": "# B"},
        [change("docs/0.md", "# Zero")],
    )
    assert ids(result) == [file_id("docs/0.md")]
    assert result.deletes == [file_id("docs/a.md")]
    # Only the new file is downloaded.
    assert blobs_read(source) == [sha_of(b"# Zero")]


async def test_a_removed_file_lets_the_next_one_in():
    _, source, result = await capped_change(
        {"docs/a.md": "# A", "docs/b.md": "# B"},
        {"docs/b.md": "# B"},
        [change("docs/a.md", "", "removed")],
    )
    assert result.deletes == [file_id("docs/a.md")]
    assert ids(result) == [file_id("docs/b.md")]
    assert blobs_read(source) == [sha_of(b"# B")]


async def test_repeated_changes_never_go_beyond_the_cap():
    stored: set[str] = set()
    cursor = None
    tree = {"docs/m.md": "# M"}
    source = repository_with_files(C1, tree)
    result = await files_run(source, max_files_per_repository=1).pull(cursor)
    commits = [C1]
    for step in range(5):
        stored |= set(ids(result))
        stored -= set(result.deletes)
        cursor = result.cursor
        name = f"docs/{chr(ord('l') - step)}.md"  # each new file comes first in path order
        tree = {**tree, name: f"# {name}"}
        commits.append(commit_sha(f"step {step}"))
        source = repository_with_files(commits[-1], tree)
        add_compare(source, commits[-2], commits[-1], [change(name, f"# {name}")])
        result = await files_run(source, max_files_per_repository=1).pull(cursor)
    stored |= set(ids(result))
    stored -= set(result.deletes)
    assert stored == {file_id("docs/h.md")}


async def test_the_configured_branch_is_read_instead_of_the_default_one():
    source = github()
    add_branch(source, C1, "docs")
    add_files(source, C1, {"README.md": "# Docs branch"})
    result = await files_run(source, branch="docs").pull()
    (item,) = result.upserts
    assert item.metadata["branch"] == "docs"
    assert item.url == "https://github.com/octo/app/blob/docs/README.md"
    assert item.external_id == file_id("README.md")
    assert not [path for path in paths(source) if path.endswith("/branches/main")]


async def test_a_branch_with_a_slash_in_its_name():
    source = github()
    add_branch(source, C1, "release/1.x")
    add_files(source, C1, {"README.md": "# R"})
    result = await files_run(source, branch="refs/heads/release/1.x ").pull()
    assert result.upserts[0].url.endswith("/blob/release/1.x/README.md")


async def test_a_missing_branch_falls_back_to_the_default_branch():
    source = github()
    source.add("GET", f"{API}/repos/octo/app/branches/release", status=404, json={"message": "x"})
    add_branch(source, C1, "main")
    add_files(source, C1, {"README.md": "# App"})
    result = await files_run(source, branch="release").pull()
    assert result.upserts[0].metadata["branch"] == "main"


async def test_changing_the_branch_replaces_the_files():
    first = await files_run(
        repository_with_files(C1, {"README.md": "# Main", "docs/m.md": "# M"})
    ).pull()

    source = github()
    add_branch(source, C2, "docs")
    add_files(source, C2, {"README.md": "# Docs"})
    result = await files_run(source, branch="docs").pull(first.cursor)

    assert result.events[0] == ItemDelete(SCOPE)
    assert ids(result) == [file_id("README.md")]
    assert result.upserts[0].metadata["branch"] == "docs"
    assert result.cursor["repositories"]["octo/app"]["files"]["head"] == C2


async def test_changing_the_patterns_replaces_the_files():
    first = await files_run(repository_with_files(C1, DOCS)).pull()

    source = repository_with_files(C1, DOCS)
    narrower = await files_run(source, exclude_paths=[*DEFAULT_EXCLUDE_PATHS, "docs/**"]).pull(
        first.cursor
    )
    assert narrower.events[0] == ItemDelete(SCOPE)
    assert ids(narrower) == [file_id("CHANGELOG"), file_id("README.md")]

    wider = repository_with_files(C1, DOCS)
    result = await files_run(wider, code=True, code_paths=["src/**"]).pull(first.cursor)
    assert result.events[0] == ItemDelete(SCOPE)
    assert file_id("src/app.py") in ids(result)

    # Same settings: nothing is deleted or read.
    unchanged = repository_with_files(C1, DOCS)
    again = await files_run(unchanged).pull(first.cursor)
    assert (again.upserts, again.deletes) == ([], [])


async def test_turning_documentation_off_removes_the_files():
    first = await files_run(repository_with_files(C1, DOCS)).pull()
    source = github()
    result = await files_run(source, documentation=False).pull(first.cursor)
    assert result.deletes == [SCOPE]
    assert "files" not in result.cursor["repositories"]["octo/app"]
    assert not [path for path in paths(source) if "/branches/" in path]


async def test_a_repository_removed_from_the_settings_leaves_nothing_behind():
    source = MockSource()
    add_repository(source, [], [])
    add_repository(source, [], [], repo="octo/lib", repo_id=42)
    for repo in ("octo/app", "octo/lib"):
        add_branch(source, C1, repo=repo)
        add_files(source, C1, {"README.md": f"# {repo}"}, repo=repo)
        add_releases(source, [release(5)], repo=repo)
    both = connect_all(source, repositories=["octo/app", "octo/lib"])
    first = await both.pull()
    assert set(first.cursor["repositories"]) == {"octo/app", "octo/lib"}

    only_app = connect_all(source, repositories=["octo/app"])
    result = await only_app.pull(first.cursor)
    assert result.events[:2] == [ItemDelete("42:files"), ItemDelete("42:releases")]
    assert list(result.cursor["repositories"]) == ["octo/app"]


async def test_a_renamed_repository_refreshes_its_files():
    first = await files_run(repository_with_files(C1, {"README.md": "# App"})).pull()

    source = MockSource()
    from github_fakes import repository

    source.add("GET", f"{API}/repos/octo/app", json=repository("octo/renamed"))
    add_branch(source, C1, repo="octo/renamed")
    add_files(source, C1, {"README.md": "# App"}, repo="octo/renamed")
    result = await files_run(source).pull(first.cursor)
    (item,) = result.upserts
    assert item.url == "https://github.com/octo/renamed/blob/main/README.md"
    assert item.external_id == file_id("README.md")
    # No delete: the identifier is the same.
    assert result.deletes == []


async def test_a_full_read_resumes_where_the_interruption_left_it():
    names = [f"docs/f{number:02d}.md" for number in range(60)]
    files = {name: f"# {name}" for name in names}

    source = github()
    add_branch(source, C1)
    add_files(source, C1, files, rate_limited=(names[40],))
    run = files_run(source)
    stopped = await run.pull(raise_errors=False)

    assert isinstance(stopped.error, RateLimitedError)
    assert len(stopped.upserts) == 40
    saved = stopped.cursor["repositories"]["octo/app"]["files"]
    assert (saved["target"], saved["after"]) == (C1, names[24])
    assert "head" not in saved

    # The branch has moved on, but the commit being read is the one in the cursor.
    resumed_source = repository_with_files(C2, {})
    add_files(resumed_source, C1, files)
    resumed = await files_run(resumed_source).pull(stopped.cursor)
    assert ids(resumed) == [file_id(name) for name in names[25:]]
    blobs = [path for path in paths(resumed_source) if "/git/blobs/" in path]
    assert len(blobs) == 35
    done = resumed.cursor["repositories"]["octo/app"]["files"]
    assert done["head"] == C1
    assert "target" not in done
    assert "after" not in done

    # The following sync catches up with the new commit.
    follow = repository_with_files(C2, {**files, "docs/f00.md": "# new"})
    add_compare(follow, C1, C2, [change("docs/f00.md", "# new", "modified")])
    caught_up = await files_run(follow).pull(resumed.cursor)
    assert ids(caught_up) == [file_id("docs/f00.md")]


async def test_changes_resume_where_the_interruption_left_them():
    names = [f"docs/f{number:02d}.md" for number in range(60)]
    files = {name: f"# {name}" for name in names}
    first = await files_run(repository_with_files(C1, {})).pull()

    source = github()
    add_branch(source, C2)
    add_files(source, C2, files, rate_limited=(names[40],))
    add_compare(source, C1, C2, [change(name, text) for name, text in files.items()])
    stopped = await files_run(source).pull(first.cursor, raise_errors=False)
    assert isinstance(stopped.error, RateLimitedError)
    saved = stopped.cursor["repositories"]["octo/app"]["files"]
    assert (saved["head"], saved["step"]) == (C1, {"commit": C2, "done": names[:25]})

    # The branch has moved on: what was being read is finished, then the new commit is.
    source = repository_with_files(C3, {**files, "docs/f00.md": "# new"})
    add_files(source, C2, files)
    add_compare(source, C1, C2, [change(name, text) for name, text in files.items()])
    add_compare(source, C2, C3, [change("docs/f00.md", "# new", "modified")])
    resumed = await files_run(source).pull(stopped.cursor)
    assert ids(resumed) == [file_id(name) for name in [*names[25:], names[0]]]
    done = resumed.cursor["repositories"]["octo/app"]["files"]
    assert done["head"] == C3
    assert "step" not in done


async def test_checkpoints_follow_each_batch_of_files():
    files = {f"docs/f{number:02d}.md": "# x" for number in range(60)}
    result = await files_run(repository_with_files(C1, files)).pull()
    afters = [c["repositories"]["octo/app"]["files"].get("after") for c in result.checkpoints]
    assert afters == ["docs/f24.md", "docs/f49.md", None]


async def test_releases_are_published_ones_only():
    source = github()
    add_releases(
        source,
        [
            release(1, "v1.0.0", name=""),
            release(2, "v2.0.0-rc1", prerelease=True),
            release(3, "v3.0.0", draft=True),
        ],
    )
    result = await connect_all(source, documentation=False).pull()

    first, second = result.upserts
    assert first.external_id == f"{REPO_ID}:release:1"
    assert first.type == "release"
    assert first.title == "v1.0.0"
    assert first.body == "Notes of v1.0.0"
    assert first.url == "https://github.com/octo/app/releases/tag/v1.0.0"
    assert first.created_at.isoformat() == "2026-03-01T09:00:00+00:00"
    assert (first.parent_external_id, first.parent_is_scope) == (f"{REPO_ID}:releases", True)
    assert first.metadata == {"repository": "octo/app", "tag": "v1.0.0", "prerelease": False}
    assert second.metadata["prerelease"] is True
    assert result.cursor["repositories"]["octo/app"]["releases"] is True


async def test_releases_are_read_page_by_page():
    source = github()
    source.add("GET", f"{API}/repos/octo/app/releases", json=[release(n) for n in range(1, 101)])
    source.add(
        "GET",
        f"{API}/repos/octo/app/releases",
        params={"page": 2},
        json=[release(101)],
    )
    result = await connect_all(source, documentation=False).pull()
    assert len(result.upserts) == 101


async def test_an_edited_release_is_emitted_again_and_turning_releases_off_removes_them():
    source = github()
    add_releases(source, [release(1, body="First notes")])
    first = await connect_all(source, documentation=False).pull()

    edited = github()
    add_releases(edited, [release(1, body="Corrected notes")])
    result = await connect_all(edited, documentation=False).pull(first.cursor)
    assert result.upserts[0].body == "Corrected notes"

    off = github()
    result = await connect_all(off, documentation=False, releases=False).pull(first.cursor)
    assert result.deletes == [f"{REPO_ID}:releases"]
    assert "releases" not in result.cursor["repositories"]["octo/app"]
    assert not [path for path in paths(off) if "releases" in path]


async def test_estimate_counts_files_and_releases_before_anything_is_imported():
    source = repository_with_files(C1, {**DOCS, "docs/big.md": "x" * 3000})
    source.add(
        "GET",
        f"{API}/repos/octo/app/releases",
        params={"per_page": 1},
        json=[release(1)],
        headers={"Link": f'<{API}/repos/octo/app/releases?per_page=1&page=3>; rel="last"'},
    )
    run = connect_all(source, issues=False, pull_requests=False, comments=False, max_file_size_kb=2)
    estimate = await run.estimate()
    assert estimate.items == 4 + 3
    assert estimate.note == "octo/app: Skipped 1 file larger than 2 KB."
    assert not [path for path in paths(source) if "/git/blobs/" in path]


async def test_estimate_explains_branch_code_and_empty_repositories():
    source = github()
    source.add("GET", f"{API}/repos/octo/app/branches/dev", status=404, json={"message": "x"})
    add_branch(source, C1, "main")
    add_files(source, C1, {"README.md": "# A"})
    run = connect_all(
        source,
        issues=False,
        pull_requests=False,
        comments=False,
        releases=False,
        branch="dev",
        code=True,
    )
    estimate = await run.estimate()
    assert estimate.items == 1
    assert estimate.note == (
        "octo/app has no branch named dev: files are read from its default branch, main. "
        "Source code is on but no paths are chosen, so none is imported."
    )

    empty = github()
    empty.add("GET", f"{API}/repos/octo/app/branches/main", status=404, json={"message": "x"})
    result = await connect_all(
        empty, issues=False, pull_requests=False, comments=False, releases=False
    ).estimate()
    assert (result.items, result.note) == (0, "octo/app is empty.")
