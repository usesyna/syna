from datetime import UTC, datetime

import pytest
import syna_connector_slack.connector as connector
from slack_fakes import NOW


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Every sync happens at the same moment, so the windows it reads are predictable."""
    monkeypatch.setattr(connector, "utcnow", lambda: NOW)
    return NOW.astimezone(UTC)
