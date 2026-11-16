"""The extension seam: discovery through entry points and what the registry feeds."""

from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient

from syna import extensions
from syna.extensions import Registry, registry
from syna.main import create_app


@dataclass
class FakeEntryPoint:
    name: str
    target: Any
    value: str = "fake:register"

    def load(self) -> Any:
        return self.target


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch):
    """Pretend the given entry points are installed; the registry is restored afterwards."""

    def install(*entry_points: FakeEntryPoint) -> Registry:
        for name in vars(Registry()):
            monkeypatch.setattr(registry, name, [])
        monkeypatch.setattr(extensions, "_loaded", None)
        monkeypatch.setattr(extensions, "entry_points", lambda group: list(entry_points))
        return registry

    return install


def test_core_runs_without_extensions() -> None:
    assert extensions.load_extensions() == []
    assert registry == Registry()


def test_each_extension_registers_once(installed) -> None:
    calls = []

    def register(reg: Registry) -> None:
        calls.append(reg)
        reg.add_capability("acme_reports")

    installed(FakeEntryPoint("acme", register), FakeEntryPoint("beta", lambda reg: None))

    assert extensions.load_extensions() == ["acme", "beta"]
    assert extensions.load_extensions() == ["acme", "beta"]
    assert calls == [registry]
    assert registry.capabilities == ["acme_reports"]


def test_failing_extension_stops_startup_with_its_name(installed) -> None:
    def register(reg: Registry) -> None:
        raise ValueError("boom")

    installed(FakeEntryPoint("broken", register))

    with pytest.raises(RuntimeError, match="'broken'"):
        extensions.load_extensions()


async def test_extension_router_is_served_under_the_api_prefix(installed) -> None:
    router = APIRouter()

    @router.get("/acme/ping")
    async def acme_ping() -> dict[str, bool]:
        return {"pong": True}

    installed(FakeEntryPoint("acme", lambda reg: reg.add_router(router)))
    transport = ASGITransport(app=create_app())

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/v1/acme/ping")).json() == {"pong": True}
        assert (await client.get("/api/v1/health")).status_code == 200


async def test_registered_capabilities_and_auth_providers_are_reported(
    anonymous: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    @dataclass
    class Sso:
        key: str = "oidc"
        label: str = "Company SSO"
        kind: str = "redirect"

    monkeypatch.setattr(registry, "capabilities", ["acme_reports"])
    monkeypatch.setattr(registry, "auth_providers", [Sso()])

    info = (await anonymous.get("/instance")).json()

    assert "acme_reports" in info["capabilities"]
    assert "audit_log" in info["capabilities"]
    assert info["auth_providers"] == [
        {"key": "local", "label": "Email and password", "kind": "password"},
        {"key": "oidc", "label": "Company SSO", "kind": "redirect"},
    ]
