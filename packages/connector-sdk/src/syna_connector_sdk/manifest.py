"""The manifest: what a connector is, what it needs and what it can do."""

from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from .version import SDK_VERSION


class Capability(StrEnum):
    PULL = "pull"
    WEBHOOK = "webhook"
    ACTIONS = "actions"
    DISCOVERY = "discovery"


class NoConfig(BaseModel):
    """Configuration model of a connector that has nothing to configure."""


class NoSecrets(BaseModel):
    """Secrets model of a connector that needs no credentials."""


class Manifest(BaseModel):
    """Static description of a connector, read by the core without running it."""

    model_config = ConfigDict(frozen=True)

    key: str = Field(
        pattern=r"^[a-z][a-z0-9_]*$",
        description="Unique identifier, equal to the name of the entry point.",
    )
    name: str = Field(min_length=1, description="Name shown to admins.")
    description: str = Field(min_length=1, description="One sentence shown in the catalog.")
    version: str = Field(min_length=1, description="Version of the connector.")
    sdk_version: str = Field(
        default=SDK_VERSION, description="SDK version the connector was written for."
    )
    config_model: type[BaseModel] = Field(
        default=NoConfig, description="Non-secret settings. The setup form is built from it."
    )
    secrets_model: type[BaseModel] = Field(
        default=NoSecrets, description="Credentials, stored encrypted. Every field is SecretStr."
    )
    capabilities: frozenset[Capability]
    discovery_field: str | None = Field(
        default=None,
        description=(
            "Name of the list field of the configuration that takes the identifiers "
            "returned by discover. Required with the discovery capability."
        ),
    )

    @model_validator(mode="after")
    def _validate(self) -> Self:
        for name, field in self.secrets_model.model_fields.items():
            if field.annotation not in (SecretStr, SecretStr | None):
                raise ValueError(f"secret field {name!r} must be typed SecretStr")
        discovers = Capability.DISCOVERY in self.capabilities
        if discovers != (self.discovery_field is not None):
            raise ValueError("discovery_field and the discovery capability go together")
        if discovers and self.discovery_field not in self.config_model.model_fields:
            raise ValueError(f"discovery_field {self.discovery_field!r} is not a config field")
        return self

    def describe(self) -> dict[str, Any]:
        """JSON description for the admin interface, with the schemas of both forms."""
        return {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "sdk_version": self.sdk_version,
            "capabilities": sorted(self.capabilities),
            "discovery_field": self.discovery_field,
            "config_schema": self.config_model.model_json_schema(),
            "secrets_schema": self.secrets_model.model_json_schema(),
        }
