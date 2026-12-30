import asyncio
import base64
import hashlib
import json
import logging
import math
import os
import shlex
import sys
from pathlib import Path

import pytest
from git_fakes import SECRETS, Recorder, SourceRepo, push_request
from pydantic import SecretStr
from syna_connector_git import GitConfig, GitConnector, remote
from syna_connector_git import git as git_module
from syna_connector_git import ssh as ssh_module
from syna_connector_git.remote import parse_url
from syna_connector_git.ssh import SshTransport
from syna_connector_sdk import InvalidConfigurationError, TransientError, open_context
from syna_connector_sdk.testing import ConnectorTester

URL = "ssh://reader@git.internal:2222/team/docs.git"
KEY = """-----BEGIN OPENSSH PRIVATE KEY-----
private-line-one
private-line-two
-----END OPENSSH PRIVATE KEY-----"""
ADDRESS = "10.0.0.7"


@pytest.mark.parametrize(
    ("address", "normalized", "port"),
    [
        (URL, URL, 2222),
        ("SSH://Git.Internal:22/team/docs.git/", "ssh://git@git.internal/team/docs.git", 22),
        ("git.internal:team/docs.git", "git@git.internal:team/docs.git", 22),
        ("Ada@Git.Internal:/team/docs.git", "Ada@git.internal:/team/docs.git", 22),
        ("[2001:db8::1]:team/docs.git", "git@[2001:db8::1]:team/docs.git", 22),
    ],
)
def test_ssh_clone_addresses(address: str, normalized: str, port: int):
    parsed = parse_url(address)
    assert parsed.is_ssh
    assert parsed.port == port
    assert GitConfig(url=address).url == normalized
    assert parse_url(normalized) == parsed
    assert parsed.web_url.endswith("/team/docs")
    assert "@" not in parsed.web_url
    assert ":2222" not in parsed.web_url


@pytest.fixture
def ssh(repo: SourceRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Run real Git against the fixture repository using a fake OpenSSH executable."""
    executable = tmp_path / "ssh"
    executable.write_text(
        f"#!{sys.executable}\n" + Path(__file__).with_name("fake_ssh.py").read_text()
    )
    executable.chmod(0o700)
    (tmp_path / "expected-key").write_text(KEY + "\n")
    (tmp_path / "server-key").write_bytes(b"first server key")

    async def lookup(host: str, port: int) -> list[str]:
        assert host == "git.internal"
        assert port in (22, 2222)
        return [ADDRESS]

    monkeypatch.setattr(remote, "_getaddrinfo", lookup)
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", ADDRESS)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/unused/agent")
    return ConnectorTester(
        GitConnector(), config={"url": URL}, secrets={"ssh_private_key": KEY, **SECRETS}
    )


def fingerprint(key: bytes) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key).digest()).decode().rstrip("=")


def host_key_records(cache: Path) -> list[str]:
    return [path.read_text() for path in cache.glob("ssh-*") if not path.suffix]


async def test_check_sync_and_host_key_rotation(
    ssh: ConnectorTester, tmp_path: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
):
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    first = fingerprint(b"first server key")
    # Simultaneous first checks must enroll only once.
    results = await asyncio.gather(ssh.check(), ssh.check())
    assert all(result.ok and first in result.message for result in results)
    pulled = await ssh.pull()
    assert len(pulled.upserts) == 3
    assert pulled.upserts[0].metadata["repository"] == "https://git.internal/team/docs"
    calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    assert [opts["StrictHostKeyChecking"] for opts in calls] == [
        "accept-new",
        "yes",
        "yes",
        "yes",
        "yes",
    ]
    for opts in calls:
        assert (
            opts.items()
            >= {
                "GlobalKnownHostsFile": "/dev/null",
                "IdentitiesOnly": "yes",
                "IdentityAgent": "none",
                "BatchMode": "yes",
                "PasswordAuthentication": "no",
                "KbdInteractiveAuthentication": "no",
                "ForwardAgent": "no",
                "ProxyCommand": "none",
                "PermitLocalCommand": "no",
                "ConnectTimeout": "10",
            }.items()
        )
    for argv, env in recorder.calls:
        if argv[0] == "ssh":
            assert "-i" not in argv
            continue
        assert env["GIT_ALLOW_PROTOCOL"] == "ssh"
        assert "protocol.allow=never" in argv
        assert "protocol.ssh.allow=always" in argv
        assert "protocol.https.allow=always" not in argv
        if URL in argv:
            assert argv[argv.index(URL) - 1] == "--"
        command = shlex.split(env["GIT_SSH_COMMAND"])
        assert not Path(command[command.index("-i") + 1]).parent.exists()
        assert not any(line in str([argv, env]) for line in KEY.splitlines())
    ssh.assert_no_secret_leaked(pulled, results)

    other = ConnectorTester(GitConnector(), config=ssh.config, secrets=ssh.secrets)
    (tmp_path / "server-key").write_bytes(b"rotated key")
    second = fingerprint(b"rotated key")
    assert second in (await other.check()).message
    rejected = await ssh.check()
    assert not rejected.ok
    assert first in rejected.message
    assert second in rejected.message
    assert "recreate the connection" in rejected.fix
    with pytest.raises(InvalidConfigurationError, match="server key changed") as error:
        await ssh.pull(pulled.cursor)
    assert first in error.value.message
    assert second in error.value.message
    with pytest.raises(InvalidConfigurationError, match="server key changed") as error:
        await ssh.webhook(push_request())
    assert first in error.value.message
    assert second in error.value.message
    records = host_key_records(cache)
    assert len(records) == 2
    assert any(first in record for record in records)
    assert all(line not in str(records + ssh.logs) for line in KEY.splitlines())


async def test_ssh_requires_an_allowed_address_and_deploy_key(
    ssh: ConnectorTester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("SYNA_CONNECTOR_ALLOWED_HOSTS")
    blocked = await ssh.check()
    assert not blocked.ok
    assert "private or local network" in blocked.message
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", ADDRESS)
    ssh.secrets.clear()
    missing = await ssh.check()
    assert not missing.ok
    assert "deploy key" in missing.fix
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize(("cached", "refused"), [(False, False), (False, True), (True, True)])
async def test_check_remembers_the_pin_before_any_pull(
    ssh: ConnectorTester,
    tmp_path: Path,
    cache: Path,
    monkeypatch: pytest.MonkeyPatch,
    cached: bool,
    refused: bool,
    caplog: pytest.LogCaptureFixture,
):
    caplog.set_level(logging.DEBUG, logger="syna.connectors.git")
    if cached:
        assert (await ssh.check()).ok
    if refused:
        (tmp_path / "refuse").touch()
    persisted = []

    async def persist_cursor():
        persisted.append(ctx.cursor["ssh_host_key"])

    def write_key(path, key):
        assert persisted == host_key_records(cache)
        git_module._write_private(path, key)

    monkeypatch.setattr(ssh_module, "_write_private", write_key)
    async with open_context(
        ssh.connector.manifest,
        config=ssh.config,
        secrets=ssh.secrets,
        connection_id=ssh.connection_id,
        persist_cursor=persist_cursor,
    ) as ctx:
        checked = await ssh.connector.check(ctx)
        cursor = dict(ctx.cursor)
    assert checked.ok == (not refused)
    assert fingerprint(b"first server key") in checked.message
    assert all(
        line not in str([checked.message, checked.fix, caplog.text]) for line in KEY.splitlines()
    )
    [pin] = host_key_records(cache)
    assert persisted == [pin]
    assert cursor == {"ssh_host_key": pin}
    monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(tmp_path / "empty"))
    (tmp_path / "server-key").write_bytes(b"rotated")
    with pytest.raises(InvalidConfigurationError, match="server key changed"):
        await ssh.pull(cursor)


async def test_scp_check_and_sync_preserve_home_relative_path(ssh: ConnectorTester):
    ssh.config["url"] = "git.internal:team/docs.git"
    assert (await ssh.check()).ok
    assert len((await ssh.pull()).upserts) == 3


def test_scrub_complete_and_partial_multiline_key():
    transport = SshTransport(
        parse_url(URL), [ADDRESS], SecretStr(KEY), "example", record=None, allow_enrollment=False
    )
    git = git_module.Git(URL, ssh=transport)
    assert git._scrub("failure: private-line-one") == "failure: ***"
    assert git._scrub(f"failure: {KEY}") == "failure: ***\n***\n***\n***"


def test_encoded_ssh_path():
    assert parse_url("ssh://host/my%20team/repo.git").url == "ssh://git@host/my%20team/repo.git"


async def test_cursor_pin_restores_cache_and_survives_cursor_changes(
    ssh: ConnectorTester, cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pulled = await ssh.pull()
    [pin] = host_key_records(cache)
    assert all(checkpoint["ssh_host_key"] == pin for checkpoint in pulled.checkpoints)
    # A legacy cursor picks up the cache pin even on an unchanged branch.
    legacy = dict(pulled.cursor)
    del legacy["ssh_host_key"]
    assert (await ssh.pull(legacy)).cursor["ssh_host_key"] == pin
    restored = tmp_path / "restored"
    monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(restored))
    with pytest.raises(InvalidConfigurationError, match="pin was lost"):
        await ssh.pull(legacy)
    with pytest.raises(InvalidConfigurationError, match="pin was lost"):
        await ssh.webhook(push_request())
    calls = (tmp_path / "calls").read_text()
    for change in ({"v": -1}, {"scope": "old"}):
        synced = await ssh.pull({**pulled.cursor, **change})
        assert all(checkpoint["ssh_host_key"] == pin for checkpoint in synced.checkpoints)
        assert host_key_records(restored) == [pin]
        # The next operation must repair a different cache record from its cursor.
        next(path for path in restored.glob("ssh-*") if not path.suffix).write_bytes(b"\xff")
    assert "accept-new" not in (tmp_path / "calls").read_text()[len(calls) :]


@pytest.mark.parametrize("enroll", [True, False])
async def test_ssh_tries_next_address_on_refusal(
    ssh: ConnectorTester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enroll: bool
):
    if not enroll:
        assert (await ssh.check()).ok
    two_addresses(monkeypatch)
    (tmp_path / f"refuse-{ADDRESS}").touch()
    assert (await ssh.check()).ok
    calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    assert [opts["HostName"] for opts in calls[-(3 if enroll else 2) :]] == (
        [ADDRESS, "10.0.0.8", "10.0.0.8"] if enroll else [ADDRESS, "10.0.0.8"]
    )


async def test_ssh_mismatch_does_not_try_next_address(
    ssh: ConnectorTester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    assert (await ssh.check()).ok
    two_addresses(monkeypatch)
    (tmp_path / "server-key").write_bytes(b"rotated")
    checked = await ssh.check()
    assert not checked.ok
    assert "server key changed" in checked.message
    assert "10.0.0.8" not in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("enroll", [True, False])
@pytest.mark.parametrize("limit", [0, 2])
async def test_address_retries_share_one_deadline(
    monkeypatch: pytest.MonkeyPatch, enroll: bool, limit: int
):
    addresses = [f"10.0.0.{i}" for i in range(1, 6)]
    record = None if enroll else "[git.internal]:2222 ssh-ed25519 a2V5\n"
    transport = SshTransport(
        parse_url(URL), addresses, SecretStr(KEY), "deadline", record=record, allow_enrollment=True
    )
    loop = asyncio.get_running_loop()
    # A whole number: adding seconds to it is exact, whatever the clock of the machine says.
    start = now = math.ceil(loop.time())
    monkeypatch.setattr(loop, "time", lambda: now)
    attempts = []

    async def timeout(*argv, **kwargs):
        nonlocal now
        now += 1
        attempts.append(transport.address)
        raise git_module._Failed("Connection timed out")

    monkeypatch.setattr(git_module, "_spawn", timeout)
    with (
        git_module.Git(URL, ssh=transport) as git,
        pytest.raises(TransientError, match=rf"within {limit} seconds and was stopped\."),
    ):
        await git.ls_remote(time_limit=limit)
    assert now - start == limit
    assert attempts == addresses[:limit]


def two_addresses(monkeypatch: pytest.MonkeyPatch):
    async def lookup(host: str, port: int) -> list[str]:
        return [ADDRESS, "10.0.0.8"]

    monkeypatch.setattr(remote, "_getaddrinfo", lookup)
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", "git.internal")


async def test_pin_of_another_server_is_a_new_first_use(ssh: ConnectorTester, cache: Path):
    pulled = await ssh.pull()
    pin_only = {"ssh_host_key": pulled.cursor["ssh_host_key"]}
    ssh.config["url"] = "git.internal:team/docs.git"
    repulled = await ssh.pull(pin_only)
    assert repulled.cursor["ssh_host_key"].startswith("git.internal ssh-ed25519 ")
    assert len(host_key_records(cache)) == 2
