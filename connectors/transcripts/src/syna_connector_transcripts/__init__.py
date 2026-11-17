"""Syna connector for meeting transcripts."""

from .config import TranscriptsConfig, TranscriptsSecrets
from .connector import TranscriptsConnector
from .version import __version__

__all__ = ["TranscriptsConfig", "TranscriptsConnector", "TranscriptsSecrets", "__version__"]
