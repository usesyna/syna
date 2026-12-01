"""Syna connector for mail sent to a workspace capture address."""

from .config import EmailConfig
from .connector import EmailConnector
from .version import __version__

__all__ = ["EmailConfig", "EmailConnector", "__version__"]
