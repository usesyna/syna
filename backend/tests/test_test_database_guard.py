"""The test run refuses any database that is not a test database, before it touches it."""

from types import SimpleNamespace

import pytest
from sqlalchemy import make_url

from . import conftest as harness

DEMO = "postgresql+psycopg://syna:syna@localhost:5440/syna"


@pytest.mark.parametrize("name", ["syna", "", None, "production", "test_syna", "syna-test"])
def test_a_database_that_is_not_a_test_database_ends_the_run(name: str | None) -> None:
    with pytest.raises(pytest.exit.Exception, match="Refusing to run the tests"):
        harness.require_test_database(name, "SYNA_TEST_DATABASE")


@pytest.mark.parametrize("name", ["syna_test", "syna_test_a", "syna_e2e_2"])
def test_a_test_database_is_accepted(name: str) -> None:
    harness.require_test_database(name, "SYNA_TEST_DATABASE")


def test_an_app_engine_created_before_the_harness_ends_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings read before the harness pointed them at the test database keep the default
    one: the engine is checked as well, without connecting to it."""
    monkeypatch.setattr(harness, "engine", SimpleNamespace(url=make_url(DEMO)))
    with pytest.raises(pytest.exit.Exception, match="the app engine uses the database 'syna'"):
        harness.require_app_on_test_database()
    monkeypatch.setattr(harness, "get_settings", lambda: SimpleNamespace(database_url=DEMO))
    with pytest.raises(pytest.exit.Exception, match="the app settings uses the database 'syna'"):
        harness.require_app_on_test_database()


def test_the_harness_points_the_app_at_the_test_database() -> None:
    harness.require_app_on_test_database()
