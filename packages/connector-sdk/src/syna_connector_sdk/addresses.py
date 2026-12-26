"""Which network addresses a connection may reach: one rule for Syna and every connector.

Public addresses always; others only when the operator lists their name or range
(``SYNA_CONNECTOR_ALLOWED_HOSTS``). A connector that opens its own connections (the
Git connector runs git) checks the addresses it resolved with these two functions.
"""

import ipaddress
from collections.abc import Iterable

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network

_NAT64 = ipaddress.ip_network("64:ff9b::/96")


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
        # fec0::/10, deprecated and still used inside some networks: global for Python.
        if address.is_site_local:
            return False
    return address.is_global and not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def parse_allowed(entries: Iterable[str]) -> tuple[frozenset[str], tuple[Network, ...]]:
    """Host names (lower case, without a final dot) and CIDR ranges an operator listed.

    A single address is a range of one; blank entries are ignored.
    """
    hosts, networks = set(), []
    for entry in (entry.strip().lower() for entry in entries):
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            hosts.add(entry.rstrip("."))
    return frozenset(hosts), tuple(networks)
