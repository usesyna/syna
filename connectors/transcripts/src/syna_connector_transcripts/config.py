"""Settings and credentials of a meeting transcripts connection."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, SecretStr

MIN_SECRET_LENGTH = 16


class TranscriptsConfig(BaseModel):
    provider: Literal["fathom", "fireflies", "generic"] = Field(
        title="Provider",
        description=(
            "Where the transcripts come from. 'fathom' and 'fireflies' read the meetings of an "
            "account and receive new ones as they are ready. 'generic' only receives "
            "transcripts that another tool sends to Syna."
        ),
    )
    start_date: date | None = Field(
        default=None,
        title="Import from",
        description=(
            "Import only meetings held on or after this date. Leave empty to import every "
            "meeting of the account. Fathom and Fireflies only."
        ),
    )
    authentication: Literal["signature", "bearer"] = Field(
        default="signature",
        title="Authentication",
        description=(
            "How the sender proves who it is, for the 'generic' provider. With 'signature' it "
            "signs the body of each request with HMAC-SHA256 using the secret and sends the "
            "hexadecimal result in the X-Syna-Signature header. With 'bearer' it sends the "
            "secret in the Authorization header; simpler, but the secret travels with every "
            "request."
        ),
    )
    max_payload_bytes: int = Field(
        default=5_242_880,
        ge=1,
        le=33_554_432,
        title="Size limit",
        description="Largest transcript accepted from a sender, in bytes. 'generic' provider only.",
    )


class TranscriptsSecrets(BaseModel):
    api_key: SecretStr | None = Field(
        default=None,
        title="API key",
        description=(
            "Fathom: created under Settings, API Access. Fireflies: under Integrations, "
            "Fireflies API. Needed to read meetings with 'fathom' and 'fireflies'."
        ),
    )
    webhook_secret: SecretStr | None = Field(
        default=None,
        title="Webhook secret",
        description=(
            "Fathom: the secret shown when the webhook is created (it starts with whsec_). "
            "Fireflies: the signing secret entered in the webhook settings. Generic: a long "
            f"random value of at least {MIN_SECRET_LENGTH} characters shared with the sender. "
            "Needed to receive meetings in real time."
        ),
    )
