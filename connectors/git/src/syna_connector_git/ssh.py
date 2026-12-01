"""Deploy-key authentication and per-connection OpenSSH host key verification."""

import base64
import hashlib
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from pydantic import SecretStr
from syna_connector_sdk import ConnectorError, InvalidConfigurationError

from .git import CacheEntry, _Failed, _write_private
from .remote import RemoteUrl


class HostKeyError(InvalidConfigurationError):
    """The connection has lost its pin or the server presented a different key."""


class SshTransport:
    def __init__(
        self,
        remote: RemoteUrl,
        addresses: list[str],
        private_key: SecretStr,
        connection_id: str,
        *,
        record: str | None,
        allow_enrollment: bool,
        established: bool = False,
        remember: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._addresses = iter(addresses)
        self.address = next(self._addresses)
        self.remote = remote
        self.private_key = private_key
        self.alias = remote.host if remote.port == 22 else f"[{remote.host}]:{remote.port}"
        if record and record.split()[:1] != [self.alias]:
            # The admin pointed the connection at another server: that is a new first use.
            record, established = None, False
        self.record = record
        self.remember = remember
        self.allow_enrollment = allow_enrollment and not established
        identity = hashlib.sha256(f"{connection_id}\n{self.alias}".encode()).hexdigest()
        # Outside the bare repository so a failed fetch or a rebuild cannot reset trust.
        self.trust = CacheEntry(f"ssh-{identity}")
        self.fingerprint: str | None = None

    def command(self, scratch: Path, *, probe: bool = False) -> list[str]:
        # Git invokes GIT_SSH_COMMAND through a shell and appends the port, user and command.
        # UserKnownHostsFile also has its own OpenSSH configuration quoting.
        hosts = str(scratch / "known_hosts").replace('"', '\\"').replace("%", "%%")
        options = [
            f"HostName={self.address}",
            f"HostKeyAlias={self.alias}",
            f'UserKnownHostsFile="{hosts}"',
            "GlobalKnownHostsFile=/dev/null",
            f"StrictHostKeyChecking={'accept-new' if probe else 'yes'}",
            "CheckHostIP=no",
            "HashKnownHosts=no",
            "UpdateHostKeys=no",
            "FingerprintHash=sha256",
            "IdentitiesOnly=yes",
            "IdentityAgent=none",
            "BatchMode=yes",
            f"PreferredAuthentications={'none' if probe else 'publickey'}",
            "PasswordAuthentication=no",
            "KbdInteractiveAuthentication=no",
            "ForwardAgent=no",
            "ClearAllForwardings=yes",
            "ProxyCommand=none",
            "PermitLocalCommand=no",
            "ConnectTimeout=10",
        ]
        command = ["ssh", "-F", "/dev/null"]
        if not probe:
            command.extend(["-i", str(scratch / "deploy_key")])
        command.extend(arg for option in options for arg in ("-o", option))
        if probe:
            user = self.remote.url.removeprefix("ssh://").split("@", 1)[0]
            command.extend(["-p", str(self.remote.port), f"{user}@{self.remote.host}", "true"])
        return command

    async def verify(
        self, scratch: Path, probe: Callable[[list[str]], Awaitable[bytes]], remaining: float
    ) -> None:
        """Restore or enroll the pin under the lock before making the deploy key available."""
        if self.fingerprint is not None:
            return
        hosts = scratch / "known_hosts"
        async with self.trust.locked(min(60, remaining)):
            try:
                cached = self.trust.path.read_bytes()
            except FileNotFoundError:
                cached = None
            record = self.record
            if record is None and cached is not None:
                record = cached.decode("utf-8", errors="replace")
            hosts.touch(mode=0o600)
            if record is None:
                if not self.allow_enrollment:
                    raise HostKeyError(
                        "The SSH host key pin was lost. Recreate the connection and verify "
                        "the fingerprint with the Git server administrator."
                    )
                try:
                    await probe(self.command(scratch, probe=True))
                except _Failed:
                    # An authentication failure is expected after OpenSSH records the key.
                    if not hosts.stat().st_size:
                        raise
                learned = hosts.read_text()
                fingerprint = self._fingerprint(learned)
                record = f"{learned.rstrip()} {fingerprint}\n"
            else:
                fingerprint = self._fingerprint(record)
            if cached != record.encode():
                temporary = self.trust.path.with_suffix(".tmp")
                temporary.write_text(record)
                temporary.replace(self.trust.path)
            hosts.write_text(record)
            self.record = record
            if self.remember is not None:
                await self.remember(record)
            self.fingerprint = fingerprint
        key = self.private_key.get_secret_value().replace("\r\n", "\n")
        _write_private(scratch / "deploy_key", key.rstrip("\n") + "\n")

    def advance(self, errors: str) -> bool:
        """Try another validated address only when SSH could not connect."""
        if not re.search(
            r"^(?:ssh: connect to host .+: )?(?:(?:Connection|Operation) timed out"
            r"(?: during banner exchange)?|Connection refused|No route to host|"
            r"Network is unreachable)$",
            errors,
            re.MULTILINE | re.IGNORECASE,
        ):
            return False
        address = next(self._addresses, None)
        if address is None:
            return False
        self.address = address
        return True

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

    def changed_key(self, errors: str) -> HostKeyError | None:
        if "REMOTE HOST IDENTIFICATION HAS CHANGED" not in errors:
            return None
        received = re.search(r"SHA256:[A-Za-z0-9+/]+", errors)
        fingerprint = received[0] if received else "unavailable"
        return HostKeyError(
            f"The SSH server key changed for {self.alias}. "
            f"Saved fingerprint: {self.fingerprint}. Received fingerprint: {fingerprint}.",
            fix="Verify the new fingerprint with the Git server administrator. "
            "If the rotation is legitimate, recreate the connection.",
        )
