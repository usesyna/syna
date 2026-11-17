"""Outgoing requests to destinations that users choose: model endpoints, link previews, webhooks.

A URL given by a user must never make the server reach its own network. What
such a request needs is here:

* :class:`Allowlist`: what the operator lets through anyway, host names and
  CIDR ranges (a model server on the same machine, a compose service, the
  LAN). Plain http is accepted only for a host listed by name or an address
  inside a listed range.
* :func:`check_url`: the scheme and the host of a URL, without resolving it.
* :func:`check_destination`: :func:`check_url` plus every address the host
  resolves to. For configuration time, so that a bad URL is refused when it is
  saved.
* :func:`guarded_transport` and :func:`guarded_client`: for request time. The
  transport resolves the host itself and connects only to an address it has
  just checked, so a DNS answer that changes after the check (rebinding) gains
  nothing. Build clients that never follow redirects and ignore the proxy
  settings of the environment, as :func:`guarded_client` does.

Refused unless allowed: loopback, private, shared, link-local (where cloud
metadata lives), unique-local, multicast, unspecified and reserved addresses,
also when an IPv6 address embeds one of them.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx

__all__ = [
    "Allowlist",
    "BlockedDestination",
    "check_destination",
    "check_url",
    "guarded_client",
    "guarded_transport",
    "is_public",
]

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network

_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_BLOCKED = "This address is not reachable from Syna: it points into a private network"


class BlockedDestination(ValueError):
    """The destination is not one Syna may connect to."""


@dataclass(frozen=True, slots=True)
class Allowlist:
    """Destinations the operator allows even though they are not public."""

    hosts: frozenset[str] = frozenset()
    networks: tuple[Network, ...] = ()

    @classmethod
    def parse(cls, entries: Iterable[str]) -> Self:
        """Host names and CIDR ranges (a single address is a range of one)."""
        hosts, networks = set(), []
        for entry in (entry.strip().lower() for entry in entries):
            if not entry:
                continue
            try:
                networks.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                hosts.add(entry.rstrip("."))
        return cls(frozenset(hosts), tuple(networks))

    def lists_name(self, host: str) -> bool:
        return host.lower().rstrip(".") in self.hosts

    def allows_address(self, address: Address) -> bool:
        return any(address in network for network in self.networks)

    def allows_host(self, host: str) -> bool:
        """Listed by name, or an address inside a listed range."""
        address = _literal(host)
        return self.lists_name(host) or (address is not None and self.allows_address(address))


def _literal(host: str) -> Address | None:
    try:
        return ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None


def is_public(address: Address) -> bool:
    """An address on the public internet, including the IPv4 address an IPv6 one embeds."""
    if isinstance(address, ipaddress.IPv6Address):
        embedded = address.ipv4_mapped or address.sixtofour
        if embedded is None and address.teredo is not None:
            embedded = address.teredo[1]
        if embedded is None and address in _NAT64:
            embedded = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if embedded is not None:
            return is_public(embedded)
    return address.is_global and not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def _allowed(address: Address, allow: Allowlist) -> bool:
    return allow.allows_address(address) or is_public(address)


def check_url(url: str, *, allow: Allowlist) -> str:
    """Check the scheme and the host of ``url`` without resolving it; returns the host."""
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("https", "http") or not host:
        raise BlockedDestination("The address must be an https URL")
    if parts.scheme == "http" and not allow.allows_host(host):
        raise BlockedDestination("The address must use https")
    address = _literal(host)
    if address is not None and not _allowed(address, allow):
        raise BlockedDestination(_BLOCKED)
    return host


async def _resolve(host: str, port: int) -> list[Address]:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise BlockedDestination(f"The host {host} cannot be resolved") from exc
    return list(dict.fromkeys(ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos))


async def _checked_addresses(host: str, port: int, allow: Allowlist) -> list[Address]:
    """The addresses of ``host``, every one of them allowed."""
    literal = _literal(host)
    addresses = [literal] if literal is not None else await _resolve(host, port)
    if not addresses or not all(_allowed(address, allow) for address in addresses):
        raise BlockedDestination(_BLOCKED)
    return addresses


async def check_destination(url: str, *, allow: Allowlist) -> None:
    """Check ``url`` and every address its host resolves to; raises :class:`BlockedDestination`."""
    host = check_url(url, allow=allow)
    if not allow.lists_name(host):
        parts = urlsplit(url)
        await _checked_addresses(
            host, parts.port or (443 if parts.scheme == "https" else 80), allow
        )


class _GuardedBackend:
    """An httpcore network backend that connects only to addresses it checked itself."""

    def __init__(self, inner: Any, allow: Allowlist) -> None:
        self._inner = inner
        self._allow = allow

    async def connect_tcp(self, host: str, port: int, **options: Any) -> Any:
        if self._allow.lists_name(host):
            return await self._inner.connect_tcp(host, port, **options)
        error: Exception = BlockedDestination(_BLOCKED)
        for address in await _checked_addresses(host, port, self._allow):
            try:
                # TLS still checks the certificate against the host name of the URL.
                return await self._inner.connect_tcp(str(address), port, **options)
            except Exception as exc:
                error = exc
        raise error

    async def connect_unix_socket(self, *args: Any, **kwargs: Any) -> Any:
        raise BlockedDestination("Unix sockets are not reachable this way")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def guarded_transport(allow: Allowlist, *, http: ModuleType = httpx) -> Any:
    """An ``AsyncHTTPTransport`` of ``http`` that connects only to allowed addresses.

    ``http`` is ``httpx``, or the fork the model SDKs are built on (``httpx2``).
    """
    transport = http.AsyncHTTPTransport()
    pool = transport._pool
    pool._network_backend = _GuardedBackend(pool._network_backend, allow)
    return transport


def guarded_client(allow: Allowlist, *, http: ModuleType = httpx, **options: Any) -> Any:
    """An ``AsyncClient`` on :func:`guarded_transport`: no redirects, no proxies from the
    environment (a proxy would connect in our place)."""
    return http.AsyncClient(
        transport=guarded_transport(allow, http=http),
        follow_redirects=False,
        trust_env=False,
        **options,
    )
