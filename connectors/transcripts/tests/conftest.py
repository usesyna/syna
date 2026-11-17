import pytest
import syna_connector_transcripts.connector as connector
from transcripts_fakes import NOW


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every sync happens at the same moment, so the windows it reads are predictable."""
    monkeypatch.setattr(connector, "utcnow", lambda: NOW)
