"""Outgoing requests to destinations users choose never reach the server's own network."""

import asyncio
import ipaddress
from collections.abc import AsyncIterator

import pytest

from syna import net

NOBODY = net.Allowlist()


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.215.14", True),
        ("2606:4700::1111", True),
        ("127.0.0.1", False),
        ("10.0.0.1", False),
        ("172.16.0.1", False),
        ("192.168.1.1", False),
        ("100.64.0.1", False),
        ("169.254.169.254", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("::", False),
        ("fd00:ec2::254", False),
        ("fe80::1", False),
        # Site-local: deprecated, still routed inside some networks.
        ("fec0::1", False),
        ("feff::1", False),
        ("ff02::1", False),
        ("::ffff:127.0.0.1", False),
        ("64:ff9b::a9fe:a9fe", False),
        ("2002:7f00:1::", False),
    ],
)
def test_only_public_addresses_are_public(address: str, public: bool) -> None:
    assert net.is_public(ipaddress.ip_address(address)) is public


def test_urls_are_checked_without_resolving() -> None:
    local = net.Allowlist.parse(["localhost", " 10.1.0.0/16 ", ""])

    for url in (
        "http://api.example.com/v1",
        "ftp://api.example.com",
        "https:///v1",
        "https://127.0.0.1/v1",
        "https://[::ffff:169.254.169.254]/",
    ):
        with pytest.raises(net.BlockedDestination):
            net.check_url(url, allow=NOBODY)
    assert net.check_url("https://api.example.com/v1", allow=NOBODY) == "api.example.com"
    assert net.check_url("http://LOCALHOST:11434/v1", allow=local) == "localhost"
    assert net.check_url("http://10.1.2.3:8000", allow=local) == "10.1.2.3"
    with pytest.raises(net.BlockedDestination):
        net.check_url("http://10.2.0.1", allow=local)


def test_plain_http_to_public_addresses_only_when_asked() -> None:
    assert net.check_url("http://example.org/a", allow=NOBODY, public_http=True) == "example.org"
    assert net.check_url("http://93.184.215.14/", allow=NOBODY, public_http=True)
    for url in ("http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest"):
        with pytest.raises(net.BlockedDestination):
            net.check_url(url, allow=NOBODY, public_http=True)
    with pytest.raises(net.BlockedDestination, match="https"):
        net.check_url("http://example.org/a", allow=NOBODY)
    with pytest.raises(net.BlockedDestination):
        net.check_url("ftp://example.org/a", allow=NOBODY, public_http=True)


async def test_destinations_are_checked_by_the_addresses_they_resolve_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(net.BlockedDestination):
        await net.check_destination("https://localhost:8443", allow=NOBODY)
    await net.check_destination("https://localhost:8443", allow=net.Allowlist.parse(["localhost"]))

    async def mixed(host: str, port: int) -> list:
        return [ipaddress.ip_address("93.184.215.14"), ipaddress.ip_address("10.0.0.1")]

    monkeypatch.setattr(net, "_resolve", mixed)
    # One private answer is enough to refuse: the client could connect to it.
    with pytest.raises(net.BlockedDestination):
        await net.check_destination("https://api.example.com", allow=NOBODY)
    await net.check_destination(
        "https://api.example.com", allow=net.Allowlist.parse(["10.0.0.0/8"])
    )


@pytest.fixture
async def local_server() -> AsyncIterator[tuple[int, list[bytes]]]:
    """An HTTP server on the loopback that redirects every request to the metadata address."""
    received: list[bytes] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        received.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(
            b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/latest\r\n"
            b"Content-Length: 0\r\n\r\n"
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    async with server:
        yield server.sockets[0].getsockname()[1], received


async def test_the_guarded_client_connects_only_to_allowed_addresses(
    local_server: tuple[int, list[bytes]], monkeypatch: pytest.MonkeyPatch
) -> None:
    port, received = local_server

    async with net.guarded_client(NOBODY) as client:
        with pytest.raises(net.BlockedDestination):
            await client.get(f"http://127.0.0.1:{port}/")

        # A name that resolved to a public address at check time and to the loopback now.
        async def rebound(host: str, port: int) -> list:
            return [ipaddress.ip_address("127.0.0.1")]

        monkeypatch.setattr(net, "_resolve", rebound)
        with pytest.raises(net.BlockedDestination):
            await client.get(f"http://models.example.com:{port}/")
    assert received == []

    async with net.guarded_client(net.Allowlist.parse(["127.0.0.1"])) as client:
        response = await client.get(f"http://models.example.com:{port}/")

    # Reached at the checked address, under its own name; the redirect is not followed.
    assert response.status_code == 302
    assert len(received) == 1
    assert b"host: models.example.com" in received[0].lower()
