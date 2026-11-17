"""The connectors installed with this instance (entry point group ``syna.connectors``).

A connector is a Python package that declares an entry point in that group; it
is found at startup without any registration in the core. In this repository
the first-party connectors are dependencies of the backend, as uv workspace
members: adding one means adding its package to ``connectors/`` and to the
dependencies (and ``[tool.uv.sources]``) of ``backend/pyproject.toml``.
"""

import logging
from functools import lru_cache
from typing import Any

from syna_connector_sdk import Connector, Registry, load_connectors

logger = logging.getLogger("syna.connections")


@lru_cache
def get_registry() -> Registry:
    registry = load_connectors()
    for failure in registry.failures:
        logger.warning("Connector %s is not usable: %s", failure.entry_point, failure.reason)
    return registry


def get_connector(key: str) -> Connector | None:
    return get_registry().connectors.get(key)


def describe(connector: Connector) -> dict[str, Any]:
    """What the setup wizard needs: the forms, the secret fields and the actions."""
    manifest = connector.manifest
    secrets = manifest.secrets_model
    return {
        **manifest.describe(),
        "secret_fields": [
            {
                "name": name,
                "title": field.title or name,
                "description": field.description,
                "required": field.is_required(),
            }
            for name, field in secrets.model_fields.items()
        ],
        "actions": [action.describe() for action in connector.actions()],
    }
