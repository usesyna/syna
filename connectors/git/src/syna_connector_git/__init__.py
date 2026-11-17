"""Syna connector for any Git repository."""

from .config import DEFAULT_EXCLUDES, DOCUMENTATION_PATTERNS, GitConfig, GitSecrets
from .connector import GitConnector
from .version import __version__

__all__ = [
    "DEFAULT_EXCLUDES",
    "DOCUMENTATION_PATTERNS",
    "GitConfig",
    "GitConnector",
    "GitSecrets",
    "__version__",
]
