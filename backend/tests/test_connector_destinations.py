"""The Git connector and the guarded transport of the other connectors reach the same servers."""

import ipaddress

import pytest
from syna_connector_git import remote
from syna_connector_sdk import InvalidConfigurationError

from syna import net

ADDRESSES = [
    "93.184.215.14",
    "2606:4700::1111",
    "127.0.0.1",
    "10.20.0.5",
    "192.168.1.1",
    "169.254.169.254",
    "::1",
    "fd00:ec2::254",
    "::ffff:10.20.0.5",
    "64:ff9b::a9fe:a9fe",
    "64:ff9b::a14:5",
    "2002:7f00:1::",
    "2001:0:4136:e378:8000:63bf:f5eb:fffa",
]
ALLOWLISTS = ["", "10.20.0.0/16", "git.internal", "Git.Internal.", "64:ff9b::/96"]
# Plain http is a separate rule: the Git connector accepts https addresses only.


@pytest.mark.parametrize("allowed", ALLOWLISTS)
@pytest.mark.parametrize("address", ADDRESSES)
async def test_the_git_guard_and_the_transport_agree(
    monkeypatch: pytest.MonkeyPatch, address: str, allowed: str
) -> None:
    async def resolved(host: str, port: int) -> list[str]:
        return [address]

    async def checked(host: str, port: int) -> list[net.Address]:
        return [ipaddress.ip_address(address)]

    monkeypatch.setattr(remote, "_getaddrinfo", resolved)
    monkeypatch.setattr(net, "_resolve", checked)
    monkeypatch.setenv(remote.ALLOWED_HOSTS_VARIABLE, allowed)
    allow = net.Allowlist.parse(allowed.split(","))
    url = "https://git.internal/team/app.git"

    try:
        await net.check_destination(url, allow=allow)
        transport = True
    except net.BlockedDestination:
        transport = False
    try:
        await remote.resolve(remote.parse_url(url))
        git = True
    except InvalidConfigurationError:
        git = False

    assert git is transport
