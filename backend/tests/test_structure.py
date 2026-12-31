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
        "agents",
        "ask",
        "atlassian_import",
        "audiences",
        "audit",
        "auth",
        "automations",
        "avatars",
        "blocks",
        "capture",
        "claude_code",
        "comments",
        "connections",
        "contradictions",
        "databases",
        "deletion",
        "exam",
        "exports",
        "favourites",
        "files",
        "google",
        "grants",
        "graph",
        "health",
        "home",
        "html_pages",
        "imports",
        "inbox",
        "instance",
        "jobs",
        "linked",
        "llm",
        "mcp",
        "meeting_actions",
        "meeting_prep",
        "memory",
        "messaging",
        "notifications",
        "oauth",
        "pages",
        "realtime",
        "reports",
        "requests",
        "retention",
        "reviews",
        "sample",
        "search",
        "sharing",
        "sidebar",
        "sites",
        "skills",
        "slack_import",
        "snippets",
        "status",
        "storage",
        "synced_blocks",
        "templates",
        "whiteboards",
        "workspaces",
    ]
    assert len(domains.routers()) == 56
    assert {
        "audit_events",
        "users",
        "instance_settings",
        "workspaces",
        "projects",
        "pages",
        "page_revisions",
        "whiteboards",
        "memory_items",
    } <= set(Base.metadata.tables)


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


def test_schema_names_are_unique_across_domains() -> None:
    """Two models sharing a name get module-qualified names, which breaks generated clients."""
    schemas = app.openapi()["components"]["schemas"]

    assert [name for name in schemas if "__" in name] == []
