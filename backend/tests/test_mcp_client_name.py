"""The name an agent shows under: what its client says, its token, then its cleaned user agent."""

import pytest

from syna.mcp.clients import client_name, user_agent_name


def test_the_client_name_prefers_what_the_client_says_then_its_token() -> None:
    assert client_name("Claude Code", "Laptop token", "python-httpx/0.28.1") == "Claude Code"
    assert client_name(None, "Laptop token", "python-httpx/0.28.1") == "Laptop token"
    assert client_name("  ", "", "python-httpx/0.28.1") == "httpx"
    assert client_name(None, None, None) is None
    assert client_name("x" * 300, None, None) == "x" * 120


@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        ("python-httpx/0.28.1", "httpx"),
        ("node", "node"),
        ("Cursor/1.2.3 (darwin arm64)", "Cursor"),
        ("Mozilla/5.0 (X11; Linux x86_64)", None),
        ("/", None),
        ("", None),
        (None, None),
    ],
)
def test_a_user_agent_is_cut_to_its_client(user_agent: str | None, expected: str | None) -> None:
    assert user_agent_name(user_agent) == expected
