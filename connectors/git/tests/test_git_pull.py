import shutil
from contextlib import aclosing
from pathlib import Path

import pytest
from git_fakes import URL, WEB, Recorder, SourceRepo, connect, connector, git
from syna_connector_git import git as git_module
from syna_connector_sdk import Checkpoint, ConnectorError, open_context
from syna_connector_sdk.testing import PullResult


def by_path(result: PullResult) -> dict[str, object]:
    return {item.metadata["path"]: item for item in result.upserts}


def paths(result: PullResult) -> list[str]:
    return sorted(item.metadata["path"] for item in result.upserts)


async def test_first_sync_imports_the_documentation(repo: SourceRepo):
    result = await connect(repo).pull()
    assert paths(result) == ["README.md", "docs/notes.txt", "docs/onboarding.md"]
    assert result.deletes == []
    items = by_path(result)

    readme = items["README.md"]
    assert readme.title == "Handbook"
    assert readme.body == "Path: `README.md`\n\n# Handbook\n\nHow we work.\n"
    assert readme.body_format == "markdown"
    assert readme.url == WEB  # Unknown host: the link goes to the repository.
    assert readme.restricted is False
    assert readme.metadata == {
        "repository": WEB,
        "branch": "main",
        "path": "README.md",
        "commit": repo.head(),
        "kind": "documentation",
    }
    # Front matter is skipped when looking for the first heading.
    assert items["docs/onboarding.md"].title == "First day"
    notes = items["docs/notes.txt"]
    assert (notes.title, notes.body_format) == ("notes.txt", "text")
    assert notes.body == "Path: docs/notes.txt\n\nPlain notes.\n"
    assert result.cursor["commit"] == repo.head()
    assert len(result.cursor["files"]) == 3


async def test_identifiers_depend_on_the_address_and_the_path_only(repo: SourceRepo):
    first = await connect(repo).pull()
    again = await connect(repo, branch="main").pull()
    other = await connect(repo, url="https://git.example.com/acme/other.git").pull()
    assert [i.external_id for i in first.upserts] == [i.external_id for i in again.upserts]
    assert not {i.external_id for i in first.upserts} & {i.external_id for i in other.upserts}
    assert all(i.external_id.startswith("file:") for i in first.upserts)


async def test_code_is_imported_only_with_patterns(repo: SourceRepo):
    without_patterns = await connect(repo, code=True).pull()
    assert "src/app.py" not in paths(without_patterns)
    switched_off = await connect(repo, code=False, code_paths=["src/**"]).pull()
    assert "src/app.py" not in paths(switched_off)

    result = await connect(repo, code=True, code_paths=["src/**/*.py", "*.json"]).pull()
    # package-lock.json matches a code pattern but is excluded by default.
    assert paths(result) == ["README.md", "docs/notes.txt", "docs/onboarding.md", "src/app.py"]
    code = by_path(result)["src/app.py"]
    assert code.title == "app.py"
    assert code.body == "Path: `src/app.py`\n\n```python\nprint('hello')\n```"
    assert code.metadata["kind"] == "code"


async def test_documentation_can_be_turned_off(repo: SourceRepo):
    result = await connect(repo, documentation=False, code=True, code_paths=["src/"]).pull()
    assert paths(result) == ["src/app.py"]


async def test_excluded_paths_are_never_imported(repo: SourceRepo):
    repo.commit(
        {
            "node_modules/lib/README.md": "# Vendored\n",
            "packages/web/node_modules/x/README.md": "# Nested vendored\n",
            "docs/build/index.md": "# Generated\n",
            "docs/internal/plan.md": "# Plan\n",
        }
    )
    result = await connect(repo).pull()
    assert "docs/internal/plan.md" in paths(result)
    assert not any("node_modules" in path or "build" in path for path in paths(result))

    custom = await connect(repo, exclude_paths=["docs/internal/"]).pull()
    assert "docs/internal/plan.md" not in paths(custom)
    assert "node_modules/lib/README.md" in paths(custom)  # The defaults were replaced.


async def test_next_sync_emits_only_what_changed(repo: SourceRepo):
    first = await connect(repo).pull()
    ids = {item.metadata["path"]: item.external_id for item in first.upserts}
    repo.commit(
        {
            "docs/onboarding.md": "# First week\n",
            "docs/notes.txt": None,
            "docs/new.md": "# New page\n",
        }
    )
    git(repo.path, "mv", "README.md", "OVERVIEW.md")
    git(repo.path, "commit", "--quiet", "-m", "Rename")

    second = await connect(repo).pull(first.cursor)
    assert paths(second) == ["OVERVIEW.md", "docs/new.md", "docs/onboarding.md"]
    assert by_path(second)["docs/onboarding.md"].external_id == ids["docs/onboarding.md"]
    assert by_path(second)["docs/onboarding.md"].title == "First week"
    assert sorted(second.deletes) == sorted([ids["README.md"], ids["docs/notes.txt"]])
    assert second.cursor["commit"] == repo.head()
    assert len(second.cursor["files"]) == 3

    third = await connect(repo).pull(second.cursor)
    assert third.upserts == []
    assert third.deletes == []


async def test_an_unchanged_branch_downloads_nothing(
    repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    tester = connect(repo)
    first = await tester.pull()
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    again = await tester.pull(first.cursor)
    assert recorder.commands() == ["ls-remote"]
    assert again.events == [Checkpoint(first.cursor)]


async def test_branch_selection_and_default_branch(tmp_path: Path):
    source = SourceRepo(tmp_path / "trunk-repo", branch="trunk")
    source.commit({"README.md": "# On trunk\n"})
    source.switch("develop", create=True)
    source.commit({"docs/feature.md": "# Feature\n"})
    source.switch("trunk")

    default = await connect(source).pull()
    assert paths(default) == ["README.md"]
    assert default.upserts[0].metadata["branch"] == "trunk"

    develop = await connect(source, branch="develop").pull()
    assert paths(develop) == ["README.md", "docs/feature.md"]
    assert {item.metadata["branch"] for item in develop.upserts} == {"develop"}


async def test_changing_the_branch_leaves_nothing_stale(repo: SourceRepo):
    repo.switch("release", create=True)
    repo.commit({"docs/notes.txt": None, "docs/release.md": "# Release\n"})
    repo.switch("main")

    first = await connect(repo).pull()
    ids = {item.metadata["path"]: item.external_id for item in first.upserts}
    moved = await connect(repo, branch="release").pull(first.cursor)
    # Everything that remains is emitted again for the new branch, the rest is deleted.
    assert paths(moved) == ["README.md", "docs/onboarding.md", "docs/release.md"]
    assert {item.metadata["branch"] for item in moved.upserts} == {"release"}
    assert moved.deletes == [ids["docs/notes.txt"]]


async def test_changing_the_patterns_leaves_nothing_stale(repo: SourceRepo):
    with_code = await connect(repo, code=True, code_paths=["src/**"]).pull()
    code_id = by_path(with_code)["src/app.py"].external_id
    without = await connect(repo).pull(with_code.cursor)
    assert without.deletes == [code_id]
    assert paths(without) == ["README.md", "docs/notes.txt", "docs/onboarding.md"]


async def test_a_lost_cache_is_downloaded_again(repo: SourceRepo, cache: Path):
    first = await connect(repo).pull()
    shutil.rmtree(cache)
    repo.commit({"docs/new.md": "# New\n"})
    second = await connect(repo).pull(first.cursor)
    assert paths(second) == ["docs/new.md"]
    assert second.deletes == []


def corrupt(cache: Path) -> None:
    for folder in cache.iterdir():
        if folder.is_dir():
            (folder / "HEAD").write_text("garbage\n")
            for pack in (folder / "objects" / "pack").iterdir():
                pack.chmod(0o600)
                pack.write_bytes(b"not a pack")


async def test_a_corrupt_cache_is_replaced(repo: SourceRepo, cache: Path):
    first = await connect(repo).pull()
    corrupt(cache)
    repo.commit({"docs/new.md": "# New\n"})
    second = await connect(repo).pull(first.cursor)
    assert paths(second) == ["docs/new.md"]


async def test_force_pushed_history_is_followed(repo: SourceRepo):
    base = repo.head()
    repo.commit({"docs/draft.md": "# Draft\n", "README.md": "# Handbook v2\n"})
    first = await connect(repo).pull()
    draft = by_path(first)["docs/draft.md"].external_id

    # Rewrite the branch: back to the first commit, then a different change.
    git(repo.path, "switch", "--quiet", "--detach", base)
    git(repo.path, "branch", "--quiet", "-f", "main", "HEAD")
    repo.switch("main")
    repo.commit({"docs/other.md": "# Other\n"})

    second = await connect(repo).pull(first.cursor)
    assert paths(second) == ["README.md", "docs/other.md"]
    assert by_path(second)["README.md"].title == "Handbook"
    assert second.deletes == [draft]


async def test_binary_and_oversize_files_are_skipped_and_reported(repo: SourceRepo):
    repo.commit(
        {
            "docs/diagram.md": b"\x89PNG\r\n\x1a\n\x00\x00binary",
            "docs/huge.md": "# Huge\n" + "x" * 3000,
        }
    )
    tester = connect(repo, max_file_kb=2)
    result = await tester.pull()
    assert "docs/diagram.md" not in paths(result)
    assert "docs/huge.md" not in paths(result)
    report = "\n".join(tester.logs)
    assert "1 file larger than 2 KB (docs/huge.md)" in report
    assert "1 file that are binary (docs/diagram.md)" in report

    # A file imported before that turns binary is removed.
    readme = by_path(result)["README.md"].external_id
    repo.commit({"README.md": b"\x00\x01\x02"})
    second = await connect(repo, max_file_kb=2).pull(result.cursor)
    assert second.deletes == [readme]
    # The binary file is remembered and not read again.
    third = await connect(repo, max_file_kb=2).pull(second.cursor)
    assert third.events[-1].cursor["files"] == second.cursor["files"]


async def test_the_file_cap_keeps_documentation_first(repo: SourceRepo):
    tester = connect(repo, max_files=2, code=True, code_paths=["src/**"])
    result = await tester.pull()
    assert paths(result) == ["README.md", "docs/notes.txt"]
    report = "\n".join(tester.logs)
    assert "2 files beyond the limit of 2 files (docs/onboarding.md, src/app.py)" in report


async def test_restricted_visibility_marks_every_item(repo: SourceRepo):
    result = await connect(repo, visibility="restricted").pull()
    assert result.upserts
    assert all(item.restricted for item in result.upserts)


async def test_links_point_to_the_file_on_well_known_hosts(repo: SourceRepo):
    cases = {
        "https://github.com/acme/handbook.git": "https://github.com/acme/handbook/blob/main/README.md",
        "https://gitlab.com/acme/team/handbook.git": (
            "https://gitlab.com/acme/team/handbook/-/blob/main/README.md"
        ),
        "https://bitbucket.org/acme/handbook.git": (
            "https://bitbucket.org/acme/handbook/src/main/README.md"
        ),
        "https://codeberg.org/acme/handbook.git": (
            "https://codeberg.org/acme/handbook/src/branch/main/README.md"
        ),
        "https://dev.azure.com/acme/Docs/_git/handbook": (
            "https://dev.azure.com/acme/Docs/_git/handbook?path=/README.md&version=GBmain"
        ),
    }
    for url, link in cases.items():
        result = await connect(repo, url=url).pull()
        assert by_path(result)["README.md"].url == link

    custom = await connect(
        repo, web_url_template="https://code.example.com/view/{branch}/{path}?raw=0"
    ).pull()
    assert by_path(custom)["docs/onboarding.md"].url == (
        "https://code.example.com/view/main/docs/onboarding.md?raw=0"
    )


async def test_an_interrupted_sync_resumes_where_it_stopped(repo: SourceRepo):
    repo.commit({f"docs/page-{n:03}.md": f"# Page {n}\n" for n in range(120)})
    target = connector(repo)

    # Stop the run right after its first checkpoint, as a crash would.
    emitted: list[str] = []
    cursor: dict = {}
    async with (
        open_context(target.manifest, config={"url": URL}) as ctx,
        aclosing(target.pull(ctx)) as stream,
    ):
        async for event in stream:
            if isinstance(event, Checkpoint):
                cursor = event.cursor
                break
            emitted.append(event.item.metadata["path"])
    assert len(emitted) == 50
    assert cursor["commit"] is None

    rest = await connect(repo).pull(cursor)
    assert not set(emitted) & set(paths(rest))
    assert len(emitted) + len(rest.upserts) == 123
    assert rest.cursor["commit"] == repo.head()


async def test_an_empty_repository_is_explained(tmp_path: Path):
    empty = SourceRepo(tmp_path / "empty")
    with pytest.raises(ConnectorError, match="The repository is empty"):
        await connect(empty).pull()
