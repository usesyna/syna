"""Syna connector for generic inbound webhooks."""

from .config import FieldMapping, WebhookConfig, WebhookSecrets
from .connector import WebhookConnector
from .version import __version__

__all__ = ["FieldMapping", "WebhookConfig", "WebhookConnector", "WebhookSecrets", "__version__"]
