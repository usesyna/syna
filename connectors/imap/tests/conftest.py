"""One loopback-only GreenMail server per test session, with independent test folders."""

import imaplib
import json
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from email import policy
from email.message import EmailMessage
from uuid import uuid4

import pytest
from syna_connector_imap import ImapConnector
from syna_connector_sdk.testing import ConnectorTester

CONTAINER = "syna-test-i15"
IMAGE = "greenmail/standalone:2.1.14"
OPTIONS = (
    "-Dgreenmail.setup.test.imap -Dgreenmail.hostname=0.0.0.0 "
    "-Dgreenmail.users=test:secret@localhost.test"
)


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=60, check=check
    )


@pytest.fixture(scope="session")
def greenmail() -> Iterator[int]:
    if not shutil.which("docker") or docker("info", check=False).returncode:
        pytest.skip("Docker is unavailable")
    existing = docker("container", "inspect", CONTAINER, check=False)
    if existing.returncode == 0:
        info = json.loads(existing.stdout)[0]
        assert not info["HostConfig"]["AutoRemove"]
        bindings = info["HostConfig"]["PortBindings"]
        assert info["Config"]["Image"].split(":")[0] == "greenmail/standalone"
        assert set(bindings) == {"3143/tcp"}
        (binding,) = bindings["3143/tcp"]
        assert binding["HostIp"] == "127.0.0.1"
        port = int(binding["HostPort"])
        assert port >= 1024
        assert port not in {8010, 5180, 5440, 5498}
        docker("start", CONTAINER)
    else:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        assert port not in {8010, 5180, 5440, 5498}
        docker(
            "run",
            "-d",
            "--name",
            CONTAINER,
            "-p",
            f"127.0.0.1:{port}:3143",
            "-e",
            f"GREENMAIL_OPTS={OPTIONS}",
            IMAGE,
        )
    try:
        until = time.monotonic() + 30
        while True:
            try:
                with imaplib.IMAP4("127.0.0.1", port, timeout=2):
                    break
            except (OSError, imaplib.IMAP4.abort):
                if time.monotonic() >= until:
                    pytest.fail("GreenMail did not become ready")
                time.sleep(0.1)
        yield port
    finally:
        docker("stop", CONTAINER)


@dataclass
class Mailbox:
    client: imaplib.IMAP4
    port: int
    folder: str
    other: str

    def tester(self, **config) -> ConnectorTester:
        settings = {
            "host": "127.0.0.1",
            "port": self.port,
            "security": "none",
            "username": "test",
            "folders": [self.folder, self.other],
            **config,
        }
        return ConnectorTester(ImapConnector(), config=settings, secrets={"password": "secret"})

    def append(
        self,
        message: EmailMessage,
        folder: str | None = None,
        received: datetime | None = None,
        flags: str | None = None,
    ) -> None:
        status, _ = self.client.append(
            folder or self.folder, flags, received, message.as_bytes(policy=policy.SMTP)
        )
        assert status == "OK"


@pytest.fixture
def mailbox(greenmail: int, monkeypatch: pytest.MonkeyPatch) -> Iterator[Mailbox]:
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", "127.0.0.1")
    with imaplib.IMAP4("127.0.0.1", greenmail) as client:
        client.login("test", "secret")
        folder, other = ("test-" + uuid4().hex for _ in range(2))
        assert client.create(folder)[0] == "OK"
        assert client.create(other)[0] == "OK"
        yield Mailbox(client, greenmail, folder, other)
