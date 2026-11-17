from pathlib import Path

import pytest
from git_fakes import SourceRepo


@pytest.fixture(autouse=True)
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own cache folder and no operator allowlist."""
    folder = tmp_path / "cache"
    monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(folder))
    monkeypatch.delenv("SYNA_CONNECTOR_ALLOWED_HOSTS", raising=False)
    return folder


@pytest.fixture
def repo(tmp_path: Path) -> SourceRepo:
    source = SourceRepo(tmp_path / "source")
    source.commit(
        {
            "README.md": "# Handbook\n\nHow we work.\n",
            "docs/onboarding.md": "---\ntitle: x\n---\n\n## First day\n\nWelcome.\n",
            "docs/notes.txt": "Plain notes.\n",
            "src/app.py": "print('hello')\n",
            "package-lock.json": "{}\n",
        },
        message="First",
    )
    return source
