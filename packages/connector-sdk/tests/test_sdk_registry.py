from importlib.metadata import EntryPoint

import pytest
from sdk_sample import NotesConnector
from syna_connector_sdk import ENTRY_POINT_GROUP, CheckResult, Connector, Manifest
from syna_connector_sdk import registry as registry_module


class FromTheFuture(Connector):
    manifest = Manifest(
        key="future",
        name="Future",
        description="Targets an SDK that does not exist yet.",
        version="1.0.0",
        sdk_version="99.0.0",
        capabilities=set(),
    )

    async def check(self, ctx):
        return CheckResult.success()


NOT_A_CONNECTOR = object()


@pytest.fixture
def installed(monkeypatch):
    def install(**targets: str) -> None:
        found = [
            EntryPoint(name=name, value=value, group=ENTRY_POINT_GROUP)
            for name, value in targets.items()
        ]
        monkeypatch.setattr(registry_module, "entry_points", lambda group: found)

    return install


def test_loads_compatible_connectors(installed):
    installed(notes="sdk_sample:NotesConnector")
    registry = registry_module.load_connectors()
    assert isinstance(registry.connectors["notes"], NotesConnector)
    assert registry.failures == ()


def test_broken_connectors_are_reported_and_skipped(installed):
    installed(
        notes="sdk_sample:NotesConnector",
        future="test_sdk_registry:FromTheFuture",
        renamed="sdk_sample:NotesConnector",
        missing="module_that_does_not_exist:Thing",
        wrong="test_sdk_registry:NOT_A_CONNECTOR",
    )
    registry = registry_module.load_connectors()
    assert list(registry.connectors) == ["notes"]
    reasons = {failure.entry_point: failure.reason for failure in registry.failures}
    assert "built for connector SDK 99.0.0" in reasons["future"]
    assert "the key is 'notes'" in reasons["renamed"]
    assert "module_that_does_not_exist" in reasons["missing"]
    assert "Connector subclass" in reasons["wrong"]


def test_no_connector_installed(installed):
    installed()
    assert registry_module.load_connectors().connectors == {}
