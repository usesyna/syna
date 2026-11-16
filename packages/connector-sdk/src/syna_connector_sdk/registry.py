"""Discovery of installed connectors through the ``syna.connectors`` entry point group."""

from dataclasses import dataclass, field
from importlib.metadata import entry_points

from .connector import Connector
from .manifest import Manifest
from .version import SDK_VERSION, is_compatible

ENTRY_POINT_GROUP = "syna.connectors"


@dataclass(frozen=True)
class LoadFailure:
    """A registered connector that cannot be used, and why in plain language."""

    entry_point: str
    reason: str


@dataclass(frozen=True)
class Registry:
    """Usable connectors by key, plus the ones that were left out."""

    connectors: dict[str, Connector] = field(default_factory=dict)
    failures: tuple[LoadFailure, ...] = ()


def load_connectors() -> Registry:
    """Load every installed connector.

    An entry point is named after the connector key and points at the ``Connector`` subclass,
    which is instantiated without arguments. A connector that fails to import, breaks the
    interface or targets an incompatible SDK is reported in ``failures`` and never stops the
    others from loading.
    """
    connectors: dict[str, Connector] = {}
    failures: list[LoadFailure] = []
    for entry_point in sorted(entry_points(group=ENTRY_POINT_GROUP), key=lambda ep: ep.name):
        try:
            connectors[entry_point.name] = _load(entry_point.name, entry_point.load())
        except Exception as exc:
            failures.append(LoadFailure(entry_point.name, str(exc) or type(exc).__name__))
    return Registry(connectors, tuple(failures))


def _load(name: str, target: object) -> Connector:
    if not (isinstance(target, type) and issubclass(target, Connector)):
        raise TypeError("the entry point must reference a Connector subclass")
    manifest = getattr(target, "manifest", None)
    if not isinstance(manifest, Manifest):
        raise TypeError("the connector has no manifest")
    if manifest.key != name:
        raise ValueError(f"the entry point is named '{name}' but the key is '{manifest.key}'")
    if not is_compatible(manifest.sdk_version):
        raise ValueError(
            f"built for connector SDK {manifest.sdk_version}, this instance runs {SDK_VERSION}"
        )
    return target()
