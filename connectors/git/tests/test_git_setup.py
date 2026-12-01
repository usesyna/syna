from pathlib import Path

import pytest
from git_fakes import URL, WEB, SourceRepo, connect
from pydantic import ValidationError
from syna_connector_git import DEFAULT_EXCLUDES, GitConfig, GitConnector


def test_manifest_describes_the_setup_form():
    described = GitConnector.manifest.describe()
    assert described["key"] == "git"
    assert described["capabilities"] == ["discovery", "pull", "webhook"]
    assert described["discovery_field"] == "branch"
    assert described["config_schema"]["required"] == ["url"]
    config = described["config_schema"]["properties"]
    assert config["documentation"]["default"] is True
    assert config["code"]["default"] is False
    assert config["max_file_kb"]["default"] == 200
    assert config["max_files"]["default"] == 2000
    assert config["visibility"]["default"] == "connection_level"
    assert "required" not in described["secrets_schema"]
    assert set(described["secrets_schema"]["properties"]) == {
        "username",
        "password_or_token",
        "ssh_private_key",
        "webhook_secret",
    }
    assert GitConnector.actions() == ()


def test_configuration_is_validated():
    config = GitConfig(url=f" {URL}/ ", branch=" refs/heads/release/2.0 ")
    assert config.url == URL
    assert config.branch == "release/2.0"
    assert config.exclude_paths == list(DEFAULT_EXCLUDES)
    # The setup wizard saves the branch chosen among the discovered ones as a list.
    assert GitConfig(url=URL, branch=["develop"]).branch == "develop"
    assert GitConfig(url=URL, branch=[]).branch == ""
    with pytest.raises(ValidationError):
        GitConfig(url=URL, branch=["main", "develop"])
    with pytest.raises(ValidationError):
        GitConfig(url=URL, max_file_kb=0)
    with pytest.raises(ValidationError):
        GitConfig(url=URL, visibility="public")
    with pytest.raises(ValidationError):
        GitConfig(url=URL, code_paths=["src/\n**"])


def test_the_link_template_is_validated():
    assert GitConfig(url=URL, web_url_template=" ").web_url_template is None
    template = "https://code.example.com/{branch}/{path}"
    assert GitConfig(url=URL, web_url_template=template).web_url_template == template
    for bad in ("http://code.example.com/{path}", "https://x/{path.__class__}", "https://x/{0}"):
        with pytest.raises(ValidationError):
            GitConfig(url=URL, web_url_template=bad)


async def test_check_confirms_the_default_branch(repo: SourceRepo):
    result = await connect(repo).check()
    assert result.ok
    assert result.message == (
        "Connected. The branch main, the default branch of the repository, can be read."
    )


async def test_check_confirms_a_chosen_branch(repo: SourceRepo):
    repo.switch("release", create=True)
    repo.commit()
    result = await connect(repo, branch="release").check()
    assert result.ok
    assert result.message == "Connected. The branch release can be read."


async def test_check_names_a_missing_branch(repo: SourceRepo):
    result = await connect(repo, branch="nope").check()
    assert not result.ok
    assert result.message == "The branch nope does not exist in the repository."
    assert result.fix.endswith("leave it empty to use the default one (main).")


async def test_check_explains_an_empty_repository(tmp_path: Path):
    result = await connect(SourceRepo(tmp_path / "empty")).check()
    assert not result.ok
    assert result.message == "The repository is empty: it has no branch yet."


async def test_check_explains_a_wrong_address(tmp_path: Path):
    result = await connect(f"file://{tmp_path}/missing").check()
    assert not result.ok
    assert result.message.startswith("No repository was found at this address.")
    assert "HTTPS clone address" in result.fix


async def test_discover_lists_branches_default_first(repo: SourceRepo):
    for name in ("zeta", "Alpha", "feature/login"):
        repo.switch(name, create=True)
        repo.commit()
    repo.switch("main")
    resources = await connect(repo).discover()
    assert [r.id for r in resources] == ["main", "Alpha", "feature/login", "zeta"]
    assert resources[0].description == "Default branch"
    assert resources[1].description is None
    assert {r.url for r in resources} == {WEB}


async def test_estimate_counts_files_and_explains_what_is_skipped(repo: SourceRepo):
    repo.commit({"docs/huge.md": "x" * 3000})
    estimate = await connect(repo, max_file_kb=2).estimate()
    assert estimate.items == 3
    assert estimate.note == (
        "3 files of the branch main would be imported. Not imported: 1 file larger than "
        "2 KB (docs/huge.md). Binary files found while importing are skipped too."
    )


async def test_estimate_prepares_the_cache_for_the_first_sync(repo: SourceRepo):
    tester = connect(repo)
    await tester.estimate()
    result = await tester.pull()
    assert len(result.upserts) == 3
