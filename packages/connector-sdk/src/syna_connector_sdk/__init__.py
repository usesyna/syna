"""Syna connector SDK: the contract between a source connector and the Syna core."""

from .connector import Action, CheckResult, Connector, Estimate, Resource, Target, action
from .context import Context, next_link, open_context
from .errors import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
    UnsupportedOperationError,
    WebhookRejectedError,
)
from .items import (
    Author,
    Checkpoint,
    Cursor,
    Event,
    Item,
    ItemDelete,
    ItemEvent,
    ItemType,
    ItemUpsert,
)
from .manifest import Capability, Manifest, NoConfig, NoSecrets
from .registry import ENTRY_POINT_GROUP, LoadFailure, Registry, load_connectors
from .version import SDK_VERSION, __version__, is_compatible
from .webhooks import (
    WebhookRequest,
    WebhookResponse,
    WebhookResult,
    hmac_sha256,
    secrets_equal,
    verify_hmac_sha256,
)

__all__ = [
    "ENTRY_POINT_GROUP",
    "SDK_VERSION",
    "Action",
    "AuthenticationError",
    "Author",
    "Capability",
    "CheckResult",
    "Checkpoint",
    "Connector",
    "ConnectorError",
    "Context",
    "Cursor",
    "Estimate",
    "Event",
    "InvalidConfigurationError",
    "Item",
    "ItemDelete",
    "ItemEvent",
    "ItemType",
    "ItemUpsert",
    "LoadFailure",
    "Manifest",
    "NoConfig",
    "NoSecrets",
    "PermissionLostError",
    "RateLimitedError",
    "Registry",
    "Resource",
    "Target",
    "TransientError",
    "UnsupportedOperationError",
    "WebhookRejectedError",
    "WebhookRequest",
    "WebhookResponse",
    "WebhookResult",
    "__version__",
    "action",
    "hmac_sha256",
    "is_compatible",
    "load_connectors",
    "next_link",
    "open_context",
    "secrets_equal",
    "verify_hmac_sha256",
]
