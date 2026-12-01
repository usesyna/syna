"""Exercise host key enrollment and restore using the system OpenSSH client and server."""

import asyncio
import os
import pwd
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from git_fakes import Recorder, SourceRepo, git
from syna_connector_git import GitConnector
from syna_connector_git import git as git_module
from syna_connector_sdk import InvalidConfigurationError
from syna_connector_sdk.testing import ConnectorTester

SSHD = Path("/usr/sbin/sshd")


def unavailable(reason: str, *, module_level: bool = False) -> None:
    if os.environ.get("SYNA_REQUIRE_SSHD") == "1":
        pytest.fail(reason, pytrace=not module_level)
    pytest.skip(reason, allow_module_level=module_level)


if not SSHD.is_file() or not all(shutil.which(name) for name in ("ssh-keygen", "git-upload-pack")):
    unavailable("Requires /usr/sbin/sshd, ssh-keygen and git-upload-pack", module_level=True)


def keypair(path: Path) -> str:
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", path], check=True)
    return subprocess.check_output(["ssh-keygen", "-E", "sha256", "-lf", path]).decode().split()[1]


@pytest.mark.parametrize("required", [False, True])
def test_unavailable_sshd(monkeypatch: pytest.MonkeyPatch, required: bool):
    monkeypatch.setenv("SYNA_REQUIRE_SSHD", "1" if required else "0")
    with pytest.raises(
        pytest.fail.Exception if required else pytest.skip.Exception, match="missing"
    ):
        unavailable("missing sshd")


def free_port() -> int:
    while True:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port > 1024 and port not in (5440, 8010, 5180):
            return port


@pytest.fixture
def ssh_server(tmp_path: Path, repo: SourceRepo, monkeypatch: pytest.MonkeyPatch):
    port = free_port()
    user = pwd.getpwuid(os.getuid()).pw_name
    deploy = tmp_path / "deploy"
    keypair(deploy)
    bare = tmp_path / "repo.git"
    git(repo.path, "clone", "--quiet", "--bare", str(repo.path), str(bare))
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", "127.0.0.1")
    tester = ConnectorTester(
        GitConnector(),
        config={"url": f"ssh://{user}@127.0.0.1:{port}{bare}"},
        secrets={"ssh_private_key": deploy.read_text()},
    )

    @contextmanager
    def serve(name: str):
        host = tmp_path / name
        fingerprint = keypair(host)
        config = tmp_path / "sshd_config"
        config.write_text(
            f"Port {port}\nListenAddress 127.0.0.1\n"
            f'HostKey "{host}"\nAuthorizedKeysFile "{deploy}.pub"\n'
            f'PidFile "{tmp_path / "sshd.pid"}"\nAllowUsers {user}\n'
            "UsePAM no\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n"
            "StrictModes no\nPermitRootLogin prohibit-password\nLogLevel VERBOSE\n"
        )
        log = tmp_path / f"{name}.log"
        with (
            log.open("w") as stream,
            subprocess.Popen([SSHD, "-D", "-e", "-f", config], stderr=stream) as process,
        ):
            try:
                deadline = time.monotonic() + 5
                while process.poll() is None and time.monotonic() < deadline:
                    if f"port {port}." in log.read_text():
                        break
                    time.sleep(0.02)
                else:
                    unavailable(f"sshd could not listen as {user}: {log.read_text().strip()}")
                # Verify this account can start a session, independently of the connector.
                hosts = tmp_path / "fixture_known_hosts"
                hosts.write_text(f"[127.0.0.1]:{port} " + host.with_suffix(".pub").read_text())
                check = subprocess.run(
                    [
                        "ssh",
                        "-F",
                        "/dev/null",
                        "-p",
                        str(port),
                        "-i",
                        deploy,
                        "-o",
                        "BatchMode=yes",
                        "-o",
                        "IdentitiesOnly=yes",
                        "-o",
                        "StrictHostKeyChecking=yes",
                        "-o",
                        "GlobalKnownHostsFile=/dev/null",
                        "-o",
                        f'UserKnownHostsFile="{hosts}"',
                        f"{user}@127.0.0.1",
                        "true",
                    ],
                    capture_output=True,
                    timeout=10,
                )
                if check.returncode:
                    unavailable(f"sshd cannot open a session as {user}: {log.read_text().strip()}")
                yield fingerprint
            finally:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()

    return tester, serve


def cached_pins(cache: Path) -> list[str]:
    return [p.read_text() for p in cache.glob("ssh-*") if not p.suffix]


async def test_real_openssh_enrollment_and_restore(
    ssh_server, cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    tester, serve = ssh_server
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)
    with serve("original") as original:
        checks = await asyncio.gather(tester.check(), tester.check())
        assert all(check.ok and original in check.message for check in checks), checks
        pulled = await tester.pull()
        assert len(pulled.upserts) == 3
        pin = pulled.cursor["ssh_host_key"]
        assert pin.endswith(f" {original}\n")
        assert cached_pins(cache) == [pin]
        assert sum(argv[0] == "ssh" for argv, _ in recorder.calls) == 1
        assert all(
            "StrictHostKeyChecking=yes" in env["GIT_SSH_COMMAND"]
            for argv, env in recorder.calls
            if argv[0] == "git"
        )
        restored = tmp_path / "restored"
        monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(restored))
        with pytest.raises(InvalidConfigurationError, match="pin was lost"):
            await tester.pull({"v": 1})
        assert (await tester.pull(pulled.cursor)).cursor == pulled.cursor
        assert cached_pins(restored) == [pin]

    with serve("rotated") as rotated:
        monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(tmp_path / "another-restore"))
        with pytest.raises(InvalidConfigurationError, match="server key changed") as error:
            await tester.pull(pulled.cursor)
        assert original in error.value.message
        assert rotated in error.value.message
    assert sum(argv[0] == "ssh" for argv, _ in recorder.calls) == 1
