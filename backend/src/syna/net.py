"""Outgoing requests to destinations that users choose: model endpoints, link previews, webhooks.

A URL given by a user must never make the server reach its own network. What
such a request needs is here:

* :class:`Allowlist`: what the operator lets through anyway, host names and
  CIDR ranges (a model server on the same machine, a compose service, the
  LAN). Plain http is accepted only for a host listed by name or an address
  inside a listed range.
* :func:`check_url`: the scheme and the host of a URL, without resolving it.
  Plain http to a public address only for a caller that asks for it
  (``public_http``: quick capture, which reads web pages).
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
import logging
import socket
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx
from syna_connector_sdk.addresses import is_public, parse_allowed

__all__ = [
    "Allowlist",
    "BlockedDestination",
    "address_hidden",
    "check_destination",
    "check_url",
    "guarded_client",
    "guarded_transport",
    "is_public",
]

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network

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
        return cls(*parse_allowed(entries))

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


def _allowed(address: Address, allow: Allowlist) -> bool:
    return allow.allows_address(address) or is_public(address)


def check_url(url: str, *, allow: Allowlist, public_http: bool = False) -> str:
    """Check the scheme and the host of ``url`` without resolving it; returns the host.

    ``public_http`` accepts plain http for any host, under the same address rules
    (quick capture reads public pages that have no https). Nothing else passes it.
    """
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("https", "http") or not host:
        raise BlockedDestination("The address must be an https URL")
    if parts.scheme == "http" and not public_http and not allow.allows_host(host):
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


_hiding: ContextVar[bool] = ContextVar("net_address_hidden", default=False)


@contextmanager
def address_hidden() -> Iterator[None]:
    """For requests to an address with a secret in its path or query: the HTTP client logs
    each request it makes with its address, which keeps only the host here."""
    token = _hiding.set(True)
    try:
        yield
    finally:
        _hiding.reset(token)


class _HideAddress(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if _hiding.get() and isinstance(record.args, tuple):
            record.args = tuple(_hidden(arg) for arg in record.args)
        return True


def _hidden(arg: object) -> object:
    if isinstance(arg, httpx.URL) or (
        isinstance(arg, str) and arg.startswith(("http://", "https://"))
    ):
        url = httpx.URL(str(arg))
        port = f":{url.port}" if url.port else ""
        return f"{url.scheme}://{url.host}{port}/[hidden]"
    return arg


logging.getLogger("httpx").addFilter(_HideAddress())
