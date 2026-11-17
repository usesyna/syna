"""The address of a repository: which forms are accepted, and which servers may be reached.

Only ``https://`` addresses are accepted. Everything else git understands (``file://``,
local paths, ``git://``, ``http://``, ``ssh://``, scp-style ``host:path``, ``ext::`` and
other remote helpers) is refused, as are addresses carrying a user name or a token.

Before git runs, the server name is resolved and every address it resolves to must be public:
loopback, private, link-local (cloud metadata), shared and reserved ranges are refused unless
the operator lists the server, or its range, in ``SYNA_CONNECTOR_ALLOWED_HOSTS``. The
addresses checked are then pinned for git (``http.curloptResolve``), so a second lookup cannot
lead it elsewhere.
"""

import asyncio
import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from syna_connector_sdk import ConnectorError, InvalidConfigurationError

ALLOWED_HOSTS_VARIABLE = "SYNA_CONNECTOR_ALLOWED_HOSTS"

_FORBIDDEN_CHARACTERS = re.compile(r"[\x00-\x20\x7f\\]")
_HOST_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*")

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class RemoteUrl:
    """A validated https address of a repository."""

    url: str
    host: str
    port: int
    path: str

    @property
    def web_url(self) -> str:
        """The address of the repository's page: the clone address without ``.git``."""
        return self.url.removesuffix(".git")

    @property
    def is_ip_literal(self) -> bool:
        return _ip(self.host) is not None


def parse_url(value: str) -> RemoteUrl:
    """Validate a clone address. Raises ``ValueError`` with a message for the admin."""
    text = value.strip()
    if not text:
        raise ValueError("enter the HTTPS clone address of the repository")
    if len(text) > 2048:
        raise ValueError("the address is too long")
    if _FORBIDDEN_CHARACTERS.search(text):
        raise ValueError("the address must not contain spaces, backslashes or control characters")
    if text.startswith("-"):
        raise ValueError("the address must not start with '-'")
    if not text.lower().startswith("https://"):
        raise ValueError(
            "the address must start with https:// (ssh, git://, http:// and local paths "
            "are not supported)"
        )
    parts = urlsplit(text)
    if "@" in parts.netloc:
        raise ValueError(
            "the address must not contain a user name or a token: remove the part before '@' "
            "and save the credentials in the secrets of the connection"
        )
    if "?" in text or "#" in text:
        raise ValueError("the address must not contain '?' or '#'")
    host = parts.hostname or ""
    try:
        port = parts.port or 443
    except ValueError:
        raise ValueError("the port in the address is not valid") from None
    if not (_HOST_NAME.fullmatch(host) or _ip(host) is not None):
        raise ValueError("the server name in the address is not valid")
    path = parts.path.rstrip("/")
    if not path:
        raise ValueError("the address must include the path of the repository")
    if any(segment in (".", "..") for segment in path.split("/")):
        raise ValueError("the path of the address must not contain '.' or '..' segments")
    netloc = f"[{host}]" if ":" in host else host
    if port != 443:
        netloc = f"{netloc}:{port}"
    return RemoteUrl(url=f"https://{netloc}{path}", host=host, port=port, path=path)


async def _getaddrinfo(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def resolve(remote: RemoteUrl) -> list[str]:
    """Addresses of the server, after checking that connections may reach them.

    Raises ``InvalidConfigurationError`` naming the operator setting when an address is
    private or local and not allowed.
    """
    names, networks = allowed_hosts()
    try:
        found = await _getaddrinfo(remote.host, remote.port)
    except (OSError, UnicodeError):
        raise ConnectorError(
            f"The server {remote.host} could not be found.",
            fix="Check the address of the repository, or try again if the network is down.",
        ) from None
    addresses = sorted({address.split("%", 1)[0] for address in found})
    if not addresses:
        raise ConnectorError(f"The server {remote.host} could not be found.")
    if remote.host in names:
        return addresses
    for text in addresses:
        address = _ip(text)
        if address is None or not (
            _public(address) or any(address in network for network in networks)
        ):
            raise InvalidConfigurationError(
                f"The server {remote.host} is on a private or local network ({text}), which "
                "connections may not reach unless the operator allows it.",
                fix=(
                    "If this Git server is meant to be used, ask the operator of Syna to add "
                    f"it to the {ALLOWED_HOSTS_VARIABLE} environment variable (for example "
                    f"{ALLOWED_HOSTS_VARIABLE}={remote.host}) and to restart Syna."
                ),
            )
    return addresses


def pin(remote: RemoteUrl, addresses: list[str]) -> str | None:
    """The ``http.curloptResolve`` value that makes git connect to the checked addresses."""
    if remote.is_ip_literal:
        return None
    listed = ",".join(f"[{a}]" if ":" in a else a for a in addresses)
    return f"{remote.host}:{remote.port}:{listed}"


def allowed_hosts() -> tuple[set[str], list[Network]]:
    """Server names and address ranges the operator allows despite being private."""
    names: set[str] = set()
    networks: list[Network] = []
    for entry in os.environ.get(ALLOWED_HOSTS_VARIABLE, "").split(","):
        entry = entry.strip().lower()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            names.add(entry)
    return names, networks


def _ip(text: str) -> Address | None:
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def _public(address: Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast
