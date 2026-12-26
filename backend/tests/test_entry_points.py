"""Each entry point starts by itself, whatever was imported before in the other processes."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "start",
    [
        "import syna.main",
        "import syna.mcp.server",
        "import syna.sharing.content",
        "import syna.cli",
        "from syna.jobs import load_tasks, worker; load_tasks()",
    ],
)
def test_an_entry_point_is_imported_first(start: str) -> None:
    done = subprocess.run(
        [sys.executable, "-c", start], capture_output=True, text=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stderr[-2000:]
