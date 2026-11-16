"""Syna connector for GitHub."""

from .config import GitHubConfig, GitHubSecrets
from .connector import GitHubConnector
from .version import __version__

__all__ = ["GitHubConfig", "GitHubConnector", "GitHubSecrets", "__version__"]
