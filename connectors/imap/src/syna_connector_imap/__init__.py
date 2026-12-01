"""Syna connector for IMAP mail."""

from .config import ImapConfig, ImapSecrets
from .connector import ImapConnector
from .version import __version__

__all__ = ["ImapConfig", "ImapConnector", "ImapSecrets", "__version__"]
