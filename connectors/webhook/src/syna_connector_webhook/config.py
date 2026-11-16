"""Settings and secret of a generic webhook connection."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator

MIN_SECRET_LENGTH = 16

Path = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class FieldMapping(BaseModel):
    """Where each field of an item is found in the payload.

    A value is the name of a key, or a path with dots to reach nested values: ``data.title``,
    ``items.0.text``.
    """

    title: Path = Field(default="title", title="Title", description="Short title of the item.")
    body: Path = Field(
        default="body", title="Body", description="Main text, in Markdown or plain text."
    )
    external_id: Path = Field(
        default="external_id",
        title="Identifier",
        description=(
            "Identifier of the object in the sending system. Sending it again updates the "
            "same item; without it, every different payload creates a new item."
        ),
    )
    url: Path = Field(default="url", title="Link", description="Address to open the original.")
    occurred_at: Path = Field(
        default="occurred_at",
        title="Date",
        description="When it happened: an ISO 8601 date and time, or seconds since 1970.",
    )
    metadata: Path = Field(
        default="metadata", title="Details", description="A JSON object kept with the item."
    )


class WebhookConfig(BaseModel):
    authentication: Literal["signature", "bearer"] = Field(
        default="signature",
        title="Authentication",
        description=(
            "With 'signature' the sender signs the body of each request with HMAC-SHA256 "
            "using the secret and sends the hexadecimal result in the signature header. "
            "With 'bearer' the sender sends the secret in the Authorization header; simpler, "
            "but the secret travels with every request."
        ),
    )
    signature_header: Path = Field(
        default="X-Syna-Signature",
        title="Signature header",
        description="Header carrying the signature. A leading 'sha256=' is accepted.",
    )
    delivery_header: Path = Field(
        default="X-Syna-Delivery",
        title="Delivery header",
        description=(
            "Optional header carrying a unique identifier of the request. "
            "A request repeating an identifier already received is ignored."
        ),
    )
    max_payload_bytes: int = Field(
        default=1_048_576,
        ge=1,
        le=16_777_216,
        title="Size limit",
        description="Largest accepted request body, in bytes.",
    )
    mapping: FieldMapping = Field(
        default_factory=FieldMapping,
        title="Field mapping",
        description="Where to read each field of the item in the JSON payload.",
    )


class WebhookSecrets(BaseModel):
    secret: SecretStr = Field(
        title="Secret",
        description=(
            f"Shared with the sending system, at least {MIN_SECRET_LENGTH} characters. "
            "Use a long random value."
        ),
        json_schema_extra={"minLength": MIN_SECRET_LENGTH},
    )

    @field_validator("secret")
    @classmethod
    def _long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(f"must be at least {MIN_SECRET_LENGTH} characters long")
        return value
