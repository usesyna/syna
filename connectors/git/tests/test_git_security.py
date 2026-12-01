import os
import socket
from pathlib import Path

import pytest
from git_fakes import URL, GitHttpServer, Recorder, SourceRepo, connect, git
from pydantic import ValidationError
from syna_connector_git import GitConfig, GitConnector
from syna_connector_git import connector as connector_module
from syna_connector_git import git as git_module
from syna_connector_git import remote as remote_module
from syna_connector_git.git import Credentials, Git
from syna_connector_git.remote import parse_url, resolve
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    TransientError,
)
from syna_connector_sdk.testing import ConnectorTester

ALLOWED_COMMANDS = {"ls-remote", "rev-parse", "init", "fetch", "ls-tree", "cat-file", "update-ref"}

# --- Addresses -----------------------------------------------------------------

REJECTED = [
    "",
    "   ",
    "http://git.example.com/acme/handbook.git",
    "git://git.example.com/acme/handbook.git",
    "file:///etc/passwd",
    "/srv/git/handbook.git",
    "./handbook",
    "ext::sh -c touch% /tmp/pwned",
    "fd::17",
    "ext::helper",
    "C:/repo.git",
    "dir/repo:name",
    "ssh://-oProxyCommand=x/repo",
    "-user@host:repo",
    "ssh://-user@host/repo",
    "ssh://user:password@host/repo",
    "ssh://foo@bar@host/repo",
    "ssh://host:0/repo",
    "ssh://host:99999/repo",
    "ssh://[::1]extra/repo",
    "git@host:",
    "git@host:-option",
    "git@host:a/../repo",
    "git@host:repo\n",
    "ssh://host%0aevil/repo",
    "ssh://host/repo%00extra",
    "ssh://host/team/%2e%2e/repo",
    "-uhttps://git.example.com/acme/handbook.git",
    "--upload-pack=touch /tmp/pwned",
    "https://user:password@git.example.com/acme/handbook.git",
    "https://ghp_token@git.example.com/acme/handbook.git",
    "https://@git.example.com/acme/handbook.git",
    "https://git.example.com/acme/handbook.git?private_token=x",
    "https://git.example.com/acme/handbook.git#main",
    "https://git.example.com",
    "https://git.example.com/",
    "https://git.example.com/acme/../handbook.git",
    "https://-oProxyCommand=x/acme/handbook.git",
    "https://git.example.com:99999/acme/handbook.git",
    "https://git.example.com/acme/hand book.git",
    "https://git.example.com/acme/handbook.git\n--upload-pack=x",
    "https://git.example.com\\@evil.example/acme",
    "https://exa_mple.com/acme/handbook.git",
]


@pytest.mark.parametrize("address", REJECTED)
def test_unsafe_addresses_are_refused(address: str):
    with pytest.raises(ValueError, match=r"\w"):
        parse_url(address)
    with pytest.raises(ValidationError):
        GitConfig(url=address)


def test_credentials_in_the_address_are_explained():
    with pytest.raises(ValueError, match="save the credentials in the secrets"):
        parse_url("https://ada:token@gitlab.com/acme/handbook.git")


def test_addresses_are_normalized():
    remote = parse_url("  HTTPS://GitLab.Example.com/Acme/Handbook.git/ ")
    assert remote.url == "https://gitlab.example.com/Acme/Handbook.git"
    assert remote.web_url == "https://gitlab.example.com/Acme/Handbook"
    assert parse_url("https://git.example.com:8443/a/b.git").url == (
        "https://git.example.com:8443/a/b.git"
    )
    assert parse_url("https://git.example.com:443/a/b").url == "https://git.example.com/a/b"
    assert parse_url("https://[2001:db8::1]/a/b.git").host == "2001:db8::1"


@pytest.mark.parametrize(
    "branch", ["--upload-pack=x", "-b", "a..b", "a b", "a:b", "main^", "x/", "a.lock", "@{u}"]
)
def test_unsafe_branch_names_are_refused(branch: str):
    with pytest.raises(ValidationError):
        GitConfig(url=URL, branch=branch)


def test_the_settings_cannot_enable_the_local_transport():
    assert set(GitConfig.model_fields) == {
        "url",
        "branch",
        "documentation",
        "code",
        "code_paths",
        "exclude_paths",
        "max_file_kb",
        "max_files",
        "max_download_mb",
        "web_url_template",
        "visibility",
    }
    config = GitConfig.model_validate({"url": URL, "local_remotes": {URL: "/tmp/x"}})
    assert not hasattr(config, "local_remotes")


async def test_the_connector_syna_loads_never_uses_the_local_transport(
    repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    async def loopback(host: str, port: int) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(remote_module, "_getaddrinfo", loopback)
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    tester = ConnectorTester(
        GitConnector(), config={"url": URL, "local_remotes": {URL: repo.location}}
    )
    result = await tester.check()
    assert not result.ok
    assert "private or local network" in result.message
    assert recorder.calls == []


# --- Private networks ----------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.5",
        "192.168.1.10",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "::1",
        "fe80::1",
        "fd00:ec2::254",
        "::ffff:127.0.0.1",
        "224.0.0.1",
    ],
)
async def test_private_and_local_addresses_are_refused(
    address: str, monkeypatch: pytest.MonkeyPatch
):
    async def resolver(host: str, port: int) -> list[str]:
        return ["93.184.215.14", address]

    monkeypatch.setattr(remote_module, "_getaddrinfo", resolver)
    with pytest.raises(InvalidConfigurationError) as raised:
        await resolve(parse_url(URL))
    assert "SYNA_CONNECTOR_ALLOWED_HOSTS=git.example.com" in raised.value.fix


async def test_public_addresses_are_allowed(monkeypatch: pytest.MonkeyPatch):
    async def resolver(host: str, port: int) -> list[str]:
        return ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"]

    monkeypatch.setattr(remote_module, "_getaddrinfo", resolver)
    remote = parse_url(URL)
    addresses = await resolve(remote)
    assert remote_module.pin(remote, addresses) == (
        "git.example.com:443:[2606:2800:21f:cb07:6820:80da:af6b:8b2c],93.184.215.14"
    )


async def test_the_operator_allowlist_accepts_names_and_ranges(monkeypatch: pytest.MonkeyPatch):
    async def resolver(host: str, port: int) -> list[str]:
        return {"git.internal": ["10.0.0.7"], "git.example.com": ["192.168.5.5"]}[host]

    monkeypatch.setattr(remote_module, "_getaddrinfo", resolver)
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", " Git.Internal , 192.168.0.0/16")
    assert await resolve(parse_url("https://git.internal/team/docs.git")) == ["10.0.0.7"]
    assert await resolve(parse_url(URL)) == ["192.168.5.5"]
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", "192.168.9.9")
    with pytest.raises(InvalidConfigurationError):
        await resolve(parse_url(URL))


async def test_an_unknown_server_name_is_explained(monkeypatch: pytest.MonkeyPatch):
    async def resolver(host: str, port: int) -> list[str]:
        raise socket.gaierror("nodename nor servname provided")

    monkeypatch.setattr(remote_module, "_getaddrinfo", resolver)
    with pytest.raises(ConnectorError, match=r"git\.example\.com could not be found"):
        await resolve(parse_url(URL))


async def test_a_literal_private_address_is_refused_before_running_git(
    monkeypatch: pytest.MonkeyPatch,
):
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    tester = ConnectorTester(GitConnector(), config={"url": "https://127.0.0.1/acme/docs.git"})
    result = await tester.check()
    assert not result.ok
    assert "SYNA_CONNECTOR_ALLOWED_HOSTS" in result.fix
    assert recorder.calls == []


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def test_production_git_runs_https_only_and_pinned(monkeypatch: pytest.MonkeyPatch):
    port = closed_port()

    async def resolver(host: str, port: int) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(remote_module, "_getaddrinfo", resolver)
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", "127.0.0.0/8")
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    url = f"https://git.example.com:{port}/acme/handbook.git"
    tester = ConnectorTester(GitConnector(), config={"url": url})
    result = await tester.check()
    assert not result.ok
    assert result.message == "The Git server could not be reached or stopped answering."

    [(argv, env)] = recorder.calls
    options = [argv[i + 1] for i, value in enumerate(argv) if value == "-c"]
    assert f"http.curloptResolve=git.example.com:{port}:127.0.0.1" in options
    assert "protocol.allow=never" in options
    assert [o for o in options if o.startswith("protocol.") and o.endswith("=always")] == [
        "protocol.https.allow=always"
    ]
    assert "http.followRedirects=false" in options
    assert "GIT_SSH_COMMAND" not in env
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert argv[-4:] == ["--", url, "HEAD", "refs/heads/*"]


PROXY_VARIABLES = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY")


async def pinned_check(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], dict[str, str]]:
    """The options and environment of git checking a pinned server, with proxies around."""

    async def resolver(host: str, port: int) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(remote_module, "_getaddrinfo", resolver)
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", "127.0.0.0/8")
    for name in PROXY_VARIABLES:
        monkeypatch.setenv(name, "http://proxy.example.com:3128")
    monkeypatch.setenv("NO_PROXY", "localhost")
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    url = f"https://git.example.com:{closed_port()}/acme/handbook.git"
    await ConnectorTester(GitConnector(), config={"url": url}).check()
    [(argv, env)] = recorder.calls
    return [argv[i + 1] for i, value in enumerate(argv) if value == "-c"], env


async def test_git_never_goes_through_a_proxy_that_would_bypass_the_pinned_address(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("SYNA_CONNECTOR_GIT_PROXY", raising=False)
    options, env = await pinned_check(monkeypatch)
    assert not [name for name in env if name.lower().endswith("_proxy")]
    # An empty proxy also overrides any configuration that would set one.
    assert "http.proxy=" in options


async def test_a_proxy_is_used_only_when_the_operator_names_it(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SYNA_CONNECTOR_GIT_PROXY", "http://egress.internal:3128")
    options, env = await pinned_check(monkeypatch)
    assert {name: value for name, value in env.items() if name.lower().endswith("_proxy")} == {
        "HTTPS_PROXY": "http://egress.internal:3128"
    }
    assert not [option for option in options if option.startswith("http.proxy")]


# --- Credentials ---------------------------------------------------------------

USER, PASSWORD = "syna-reader", "glpat-S3cretToken-value"


def cached_files(cache: Path) -> dict[Path, bytes]:
    """Every file of the cache except the object packs, which hold the repository content."""
    return {
        path: path.read_bytes()
        for path in cache.rglob("*")
        if path.is_file() and path.parent.name != "pack"
    }


def cached_repositories(cache: Path) -> list[Path]:
    return [path for path in cache.iterdir() if path.is_dir()]


def served(tmp_path: Path, repo: SourceRepo, **options) -> tuple[GitHttpServer, str]:
    server = GitHttpServer(tmp_path, auth=(USER, PASSWORD), **options)
    return server, server.url(f"{repo.path.name}/.git")


async def test_credentials_reach_git_only_through_askpass(
    tmp_path: Path, repo: SourceRepo, monkeypatch: pytest.MonkeyPatch, cache: Path
):
    server, location = served(tmp_path, repo)
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    secrets = {"username": USER, "password_or_token": PASSWORD}
    with server.running():
        tester = connect(location, secrets=secrets)
        result = await tester.pull()
    assert len(result.upserts) == 3
    expected = "Basic " + __import__("base64").b64encode(f"{USER}:{PASSWORD}".encode()).decode()
    assert expected in server.authorizations

    tester.assert_no_secret_leaked(result)
    for argv, env in recorder.calls:
        assert not any(PASSWORD in value or USER in value for value in argv)
        assert not any(PASSWORD in value for value in env.values())
        assert "GIT_ASKPASS" in env
    # The private folder with the askpass script and the secrets is gone.
    scratch = Path(recorder.calls[0][1]["SYNA_GIT_SECRETS"]).parent
    assert not scratch.exists()
    # Nothing about the remote or the credentials is stored in the cached repository.
    stored = cached_files(cache)
    assert all(PASSWORD.encode() not in data for data in stored.values())
    assert all(b"127.0.0.1" not in data for data in stored.values())
    configs = [data.decode() for path, data in stored.items() if path.name == "config"]
    assert configs
    assert all("[remote" not in text and "url" not in text for text in configs)


async def test_wrong_or_missing_credentials_are_explained(tmp_path: Path, repo: SourceRepo):
    server, location = served(tmp_path, repo)
    with server.running():
        anonymous = await connect(location, secrets={}).check()
        wrong = connect(location, secrets={"username": USER, "password_or_token": "wrong-token"})
        refused = await wrong.check()
        with pytest.raises(AuthenticationError) as raised:
            await connect(
                location, secrets={"username": USER, "password_or_token": "wrong-token"}
            ).pull()
    assert anonymous.message == "The server asks for credentials to read this repository."
    assert refused.message == (
        "The server refused the credentials: they are wrong, expired or revoked."
    )
    assert "wrong-token" not in f"{raised.value.message} {raised.value.fix}"
    wrong.assert_no_secret_leaked(refused)


def test_error_output_is_scrubbed():
    runner = Git("https://git.example.com/a.git", credentials=Credentials(USER, PASSWORD))
    text = (
        f"fatal: unable to access 'https://{USER}:{PASSWORD}@git.example.com/a.git/': boom\n"
        f"Authorization: Basic {PASSWORD}\x1b[31m\n"
    )
    scrubbed = runner._scrub(text)
    assert PASSWORD not in scrubbed
    assert "https://***@git.example.com" in scrubbed
    assert "\x1b" not in scrubbed


# --- What the repository cannot make happen --------------------------------------


async def test_hooks_links_submodules_filters_and_lfs_are_inert(
    tmp_path: Path, repo: SourceRepo, monkeypatch: pytest.MonkeyPatch, cache: Path
):
    marker = tmp_path / "executed"
    secret = tmp_path / "outside.md"
    secret.write_text("# Outside secret\n")
    other = SourceRepo(tmp_path / "other")
    other.commit({"README.md": "# Submodule content\n"})
    script = f"#!/bin/sh\ntouch {marker}\n"

    (repo.path / "docs").mkdir(exist_ok=True)
    os.symlink(secret, repo.path / "docs" / "secret.md")
    os.symlink("/etc", repo.path / "docs" / "etc")
    repo.write(
        {
            ".gitattributes": "*.md filter=evil\n*.pdf filter=lfs diff=lfs merge=lfs -text\n",
            ".gitmodules": (
                f'[submodule "vendor/lib"]\n\tpath = vendor/lib\n\turl = {other.location}\n'
            ),
            "hooks/post-checkout": script,
            "docs/manual.md": (
                "version https://git-lfs.github.com/spec/v1\n"
                "oid sha256:4d7a214614ab2935c943f9e0ff69d22eadbb8f32b1258daaa5e2ca24d17e2393\n"
                "size 12345\n"
            ),
        }
    )
    git(repo.path, "add", "docs/secret.md", "docs/etc")
    git(
        repo.path,
        "update-index",
        "--add",
        "--cacheinfo",
        f"160000,{other.head()},vendor/lib",
    )
    repo.commit(message="Hostile")
    git(repo.path, "config", "filter.evil.smudge", f"touch {marker}")
    git(repo.path, "config", "filter.evil.clean", "cat")
    for hook in ("reference-transaction", "post-checkout", "post-merge", "pre-push"):
        target = repo.path / ".git" / "hooks" / hook
        target.write_text(script)
        target.chmod(0o755)

    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    tester = connect(repo)
    result = await tester.pull()

    assert sorted(item.metadata["path"] for item in result.upserts) == [
        "README.md",
        "docs/notes.txt",
        "docs/onboarding.md",
    ]
    bodies = "\n".join(item.body for item in result.upserts)
    assert "Outside secret" not in bodies
    assert "Submodule content" not in bodies
    report = "\n".join(tester.logs)
    assert (
        "1 file stored in Git LFS (only their pointer is in the repository) (docs/manual.md)"
        in report
    )
    assert "symbolic links (never followed) (docs/secret.md)" in report
    assert "submodules (never fetched) (vendor/lib)" in report
    assert not marker.exists()

    assert set(recorder.commands()) <= ALLOWED_COMMANDS
    fetch = next(argv for argv, _ in recorder.calls if "fetch" in argv)
    assert "--no-recurse-submodules" in fetch
    assert "--depth=1" in fetch
    [repository] = cached_repositories(cache)
    names = {
        path.relative_to(repository).as_posix()
        for path in cached_files(cache)
        if path.is_relative_to(repository)
    }
    assert "shallow" in names
    assert not any(name.startswith("hooks/") or name.endswith(".md") for name in names)


# --- Limits --------------------------------------------------------------------


async def test_a_slow_server_is_stopped(
    tmp_path: Path, repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    server = GitHttpServer(tmp_path, delay=3)
    monkeypatch.setattr(git_module, "LS_REMOTE_TIMEOUT", 0.5)
    with server.running():
        result = await connect(server.url(f"{repo.path.name}/.git"), secrets={}).check()
    assert not result.ok
    assert result.message == "Git did not finish within 0.5 seconds and was stopped."


async def test_a_fetch_that_runs_out_of_time_is_stopped(
    repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(connector_module, "FETCH_TIMEOUT", 0.000001)
    with pytest.raises(TransientError, match="did not finish within"):
        await connect(repo).pull()


async def test_the_download_limit_stops_the_fetch_while_downloading(
    tmp_path: Path, repo: SourceRepo, cache: Path
):
    repo.commit({"docs/large.md": os.urandom(3 * 1024 * 1024)})
    server = GitHttpServer(tmp_path, throttle=64 * 1024)
    with server.running():
        tester = connect(server.url(f"{repo.path.name}/.git"), secrets={}, max_download_mb=1)
        with pytest.raises(ConnectorError) as raised:
            await tester.pull()
    assert raised.value.message == (
        "The repository needs more than the download limit of 1 MB, so the download was stopped."
    )
    assert server.bytes_sent < 2 * 1024 * 1024
    assert cached_repositories(cache) == []


async def test_the_download_limit_applies_to_a_fast_fetch(repo: SourceRepo):
    repo.commit({"docs/large.md": os.urandom(2 * 1024 * 1024)})
    with pytest.raises(ConnectorError, match="download limit of 1 MB"):
        await connect(repo, max_download_mb=1).pull()


async def test_redirections_are_not_followed(tmp_path: Path, repo: SourceRepo):
    server = GitHttpServer(tmp_path)
    with server.running():
        result = await connect(server.url(f"moved/{repo.path.name}/.git"), secrets={}).check()
    assert not result.ok
    assert "redirection" in result.message
    assert all(not path.startswith(f"/{repo.path.name}") for path in server.paths)


async def test_a_missing_git_program_is_explained(
    tmp_path: Path, repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    result = await connect(repo).check()
    assert not result.ok
    assert result.message == "The git program is not installed on the Syna server."
