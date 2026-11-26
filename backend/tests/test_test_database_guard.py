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


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://syna:syna@localhost:5440/syna_test?dbname=syna",
        "postgresql://syna:syna@localhost:5440/syna_test?DBNAME=syna",
        "postgresql+psycopg://syna:syna@localhost:5440/syna_test?database=syna",
        "postgresql+psycopg://syna:syna@localhost:5440/syna_test?service=prod",
    ],
)
def test_a_url_that_chooses_its_database_in_the_query_ends_the_run(url: str) -> None:
    """The path names a test database, yet the driver would connect to another one."""
    with pytest.raises(pytest.exit.Exception, match="chooses its database with"):
        harness.database_of(url, "SYNA_DATABASE_URL")


def test_an_app_engine_with_a_database_in_its_query_ends_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = harness.TEST_DATABASE_URL.update_query_dict({"dbname": "syna"})
    monkeypatch.setattr(harness, "engine", SimpleNamespace(url=url))
    with pytest.raises(pytest.exit.Exception, match="the app engine chooses its database"):
        harness.require_app_on_test_database()


class _Cursor:
    """Answers ``SELECT current_database()`` without any server."""

    def __init__(self, current: str) -> None:
        self.current = current

    def execute(self, query: str) -> None:
        assert query == "SELECT current_database()"

    def fetchone(self) -> tuple[str]:
        return (self.current,)

    def close(self) -> None:
        pass


def _connection(current: str) -> SimpleNamespace:
    ended = SimpleNamespace(rolled_back=False)

    def rollback() -> None:
        ended.rolled_back = True

    return SimpleNamespace(cursor=lambda: _Cursor(current), rollback=rollback, ended=ended)


@pytest.mark.parametrize("current", ["syna", "syna_test_other"])
def test_a_connection_to_another_database_ends_the_run(current: str) -> None:
    """Whatever its URL says, a connection is checked against the database it reached."""
    connection = _connection(current)
    with pytest.raises(pytest.exit.Exception, match=f"'{current}'"):
        harness._check_new_connection(connection, None)
    assert connection.ended.rolled_back
    with pytest.raises(pytest.exit.Exception, match="Refusing to run the tests"):
        harness.require_connected_to_test_database(
            current, "the cleanup", harness.TEST_DATABASE_URL.database
        )


async def test_the_connections_of_the_run_are_on_the_test_database(db) -> None:
    connection = _connection(harness.TEST_DATABASE_URL.database)
    harness._check_new_connection(connection, None)
    assert connection.ended.rolled_back
    await harness._require_on_test_database(await db.connection())
