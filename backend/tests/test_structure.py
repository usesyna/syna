"""Conventions that keep parallel work on separate domains free of conflicts."""

from collections import Counter

from alembic.config import Config
from alembic.script import ScriptDirectory

from syna import domains, models  # noqa: F401
from syna.db import Base
from syna.main import app

from .conftest import BACKEND_DIR


def test_every_domain_is_discovered() -> None:
    assert domains.names() == [
        "audit",
        "auth",
        "instance",
        "jobs",
        "llm",
        "status",
        "storage",
        "workspaces",
    ]
    assert len(domains.routers()) == 7
    assert {"audit_events", "users", "instance_settings", "workspaces", "projects"} <= set(
        Base.metadata.tables
    )


def test_operation_ids_are_unique() -> None:
    names = Counter(
        operation["operationId"]
        for path in app.openapi()["paths"].values()
        for operation in path.values()
    )

    assert names
    assert [name for name, count in names.items() if count > 1] == []


def test_migrations_have_a_single_head() -> None:
    """Two heads mean two branches added a revision: add a merge revision."""
    script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))

    assert len(script.get_heads()) == 1, "run `alembic merge heads -m 'merge ...'`"
