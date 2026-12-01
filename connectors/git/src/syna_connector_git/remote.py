"""Validate HTTPS and SSH clone addresses and resolve their permitted network destinations."""

import asyncio
import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from syna_connector_sdk import ConnectorError, InvalidConfigurationError
from syna_connector_sdk.addresses import Network, is_public, parse_allowed

ALLOWED_HOSTS_VARIABLE = "SYNA_CONNECTOR_ALLOWED_HOSTS"

_FORBIDDEN_CHARACTERS = re.compile(r"[\x00-\x20\x7f-\x9f\\]")
_HOST_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*")

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address


@dataclass(frozen=True)
class RemoteUrl:
    """A validated clone address, retaining home-relative scp paths."""

    url: str
    host: str
    port: int
    path: str
    is_ssh: bool = False

    @property
    def web_url(self) -> str:
        """The address of the repository's page: the clone address without ``.git``."""
        if self.is_ssh:
            host = f"[{self.host}]" if ":" in self.host else self.host
            return f"https://{host}/{self.path.lstrip('/').removesuffix('.git')}"
        return self.url.removesuffix(".git")

    @property
    def is_ip_literal(self) -> bool:
        return _ip(self.host) is not None


def parse_url(value: str) -> RemoteUrl:
    """Validate a clone address. Raises ``ValueError`` with a message for the admin."""
    text = value.strip(" ")
    if not text:
        raise ValueError("enter the HTTPS or SSH clone address of the repository")
    if len(text) > 2048:
        raise ValueError("the address is too long")
    if _FORBIDDEN_CHARACTERS.search(text):
        raise ValueError("the address must not contain spaces, backslashes or control characters")
    if text.startswith("-"):
        raise ValueError("the address must not start with '-'")
    if "?" in text or "#" in text:
        raise ValueError("the address must not contain '?' or '#'")
    scp = "://" not in text
    if scp:
        match = re.fullmatch(r"((?:[^@/:]+@)?(?:\[[^\]]+\]|[^@/:]+)):(.+)", text)
        if not match or match[2].startswith(":") or re.match(r"^[A-Za-z]:", text):
            raise ValueError("enter an HTTPS or SSH clone address")
        authority, path = match.groups()
        scheme = "ssh"
    else:
        parts = urlsplit(text)
        scheme, authority, path = parts.scheme, parts.netloc, parts.path
        if scheme not in ("https", "ssh"):
            raise ValueError("enter an HTTPS or SSH clone address")

    ssh = scheme == "ssh"
    user = "git"
    if "@" in authority:
        if not ssh:
            raise ValueError(
                "the address must not contain a user name or a token: remove the part before '@' "
                "and save the credentials in the secrets of the connection"
            )
        user, authority = authority.split("@", 1)
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user):
            raise ValueError("the SSH user name is not valid")
    endpoint = re.fullmatch(r"(\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::([0-9]+))?", authority)
    if not endpoint:
        raise ValueError("the server name or port in the address is not valid")
    name, port_text = endpoint.groups()
    host = name.strip("[]").lower()
    if name.startswith("["):
        if not isinstance(_ip(host), ipaddress.IPv6Address):
            raise ValueError("the IPv6 address is not valid")
    elif not _HOST_NAME.fullmatch(host):
        raise ValueError("the server name in the address is not valid")
    default_port = 22 if ssh else 443
    port = int(port_text) if port_text else default_port
    if not 1 <= port <= 65535:
        raise ValueError("the port in the address is not valid")
    path = path.rstrip("/")
    if not path or (scp and path.startswith("-")):
        raise ValueError("the address must include the path of the repository")
    # Git decodes SSH URL paths before quoting them for the remote shell. Scp paths are literal.
    checked_path = unquote(path) if ssh and not scp else path
    if re.search(r"[\x00-\x1f\x7f-\x9f\\]", checked_path):
        raise ValueError("the path must not contain backslashes or control characters")
    if any(segment in (".", "..") for segment in checked_path.split("/")):
        raise ValueError("the path of the address must not contain '.' or '..' segments")
    netloc = name.lower()
    if port != default_port:
        netloc = f"{netloc}:{port}"
    if ssh:
        netloc = f"{user}@{netloc}"
    url = f"{netloc}:{path}" if scp else f"{scheme}://{netloc}{path}"
    return RemoteUrl(url=url, host=host, port=port, path=path, is_ssh=ssh)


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
            is_public(address) or any(address in network for network in networks)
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


def allowed_hosts() -> tuple[frozenset[str], tuple[Network, ...]]:
    """Server names and address ranges the operator allows despite being private."""
    return parse_allowed(os.environ.get(ALLOWED_HOSTS_VARIABLE, "").split(","))


def _ip(text: str) -> Address | None:
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None
