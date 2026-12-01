"""Deploy-key authentication and per-connection OpenSSH host key verification."""

import base64
import hashlib
import re
import shlex
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from pydantic import SecretStr
from syna_connector_sdk import ConnectorError, InvalidConfigurationError

from .git import CacheEntry, _write_private
from .remote import RemoteUrl


class SshTransport:
    def __init__(
        self, remote: RemoteUrl, address: str, private_key: SecretStr, connection_id: str
    ) -> None:
        self.address = address
        self.private_key = private_key
        self.alias = remote.host if remote.port == 22 else f"[{remote.host}]:{remote.port}"
        identity = hashlib.sha256(f"{connection_id}\n{self.alias}".encode()).hexdigest()
        # Outside the bare repository so a failed fetch or a rebuild cannot reset trust.
        self.trust = CacheEntry(f"ssh-{identity}")
        self.fingerprint: str | None = None
        self._enrolling = False

    def command(self, scratch: Path) -> str:
        # Git invokes GIT_SSH_COMMAND through a shell and appends the port, user and command.
        # UserKnownHostsFile also has its own OpenSSH configuration quoting.
        hosts = str(scratch / "known_hosts").replace('"', '\\"').replace("%", "%%")
        options = [
            f"HostName={self.address}",
            f"HostKeyAlias={self.alias}",
            f'UserKnownHostsFile="{hosts}"',
            "GlobalKnownHostsFile=/dev/null",
            f"StrictHostKeyChecking={'accept-new' if self._enrolling else 'yes'}",
            "CheckHostIP=no",
            "HashKnownHosts=no",
            "UpdateHostKeys=no",
            "FingerprintHash=sha256",
            "IdentitiesOnly=yes",
            "IdentityAgent=none",
            "BatchMode=yes",
            "PreferredAuthentications=publickey",
            "PasswordAuthentication=no",
            "KbdInteractiveAuthentication=no",
            "ForwardAgent=no",
            "ClearAllForwardings=yes",
            "ProxyCommand=none",
            "PermitLocalCommand=no",
            "ConnectTimeout=10",
        ]
        return shlex.join(
            ["ssh", "-F", "/dev/null", "-i", str(scratch / "deploy_key")]
            + [arg for option in options for arg in ("-o", option)]
        )

    @asynccontextmanager
    async def verify(self, scratch: Path) -> AsyncIterator[None]:
        """Only one first handshake may enroll a key. Later handshakes always verify it."""
        if self.fingerprint is not None:
            yield
            return
        key = self.private_key.get_secret_value().replace("\r\n", "\n")
        _write_private(scratch / "deploy_key", key.rstrip("\n") + "\n")
        hosts = scratch / "known_hosts"
        async with self.trust.locked(60):
            try:
                record = self.trust.path.read_text()
            except FileNotFoundError:
                record = None
            if record is None:
                _write_private(hosts, "")
                self._enrolling = True
                try:
                    yield
                finally:
                    self._enrolling = False
                    # OpenSSH learns the server key before deploy-key authentication.
                    if record := hosts.read_text():
                        self.fingerprint = self._fingerprint(record)
                        temporary = self.trust.path.with_suffix(".tmp")
                        temporary.write_text(f"{record.rstrip()} {self.fingerprint}\n")
                        temporary.replace(self.trust.path)
                if self.fingerprint is None:
                    raise ConnectorError("SSH did not record the server host key.")
                return
            self.fingerprint = self._fingerprint(record)
            _write_private(hosts, record)
        yield

    def _fingerprint(self, record: str) -> str:
        fields = record.split()
        if len(record.splitlines()) == 1 and len(fields) >= 3 and fields[0] == self.alias:
            try:
                blob = base64.b64decode(fields[2], validate=True)
                if blob:
                    digest = hashlib.sha256(blob).digest()
                    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
            except ValueError:
                pass
        raise ConnectorError(
            "The saved SSH host key could not be read.",
            fix="Ask the operator to restore the host key record from backup.",
        )

    def changed_key(self, errors: str) -> InvalidConfigurationError | None:
        if "REMOTE HOST IDENTIFICATION HAS CHANGED" not in errors:
            return None
        received = re.search(r"SHA256:[A-Za-z0-9+/]+", errors)
        fingerprint = received[0] if received else "unavailable"
        return InvalidConfigurationError(
            f"The SSH server key changed for {self.alias}. "
            f"Saved fingerprint: {self.fingerprint}. Received fingerprint: {fingerprint}.",
            fix="Verify the new fingerprint with the Git server administrator. "
            "If the rotation is legitimate, recreate the connection.",
        )
