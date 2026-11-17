"""Syna connector for Gmail."""

from .actions import CreateDraftReplyInput, DraftReply
from .config import GmailConfig, GmailSecrets
from .connector import GmailConnector
from .version import __version__

__all__ = [
    "CreateDraftReplyInput",
    "DraftReply",
    "GmailConfig",
    "GmailConnector",
    "GmailSecrets",
    "__version__",
]
