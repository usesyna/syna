"""The links to the web app the API builds, and reading them back."""

import uuid

from syna import weblinks

WS = "acme"
C, M, R, P, T = (uuid.uuid4() for _ in range(5))


def test_links_follow_the_routes_of_the_web_app() -> None:
    assert weblinks.conversation(WS, C) == f"/w/acme/c/{C}"
    assert weblinks.conversation(WS, C, message_id=M) == f"/w/acme/c/{C}?message={M}"
    assert weblinks.thread(WS, C, R) == f"/w/acme/c/{C}/t/{R}"
    assert weblinks.message(WS, C, M, R) == f"/w/acme/c/{C}/t/{R}?message={M}"
    assert weblinks.message(WS, C, M, None) == f"/w/acme/c/{C}?message={M}"
    assert weblinks.scheduled_messages(WS) == "/w/acme/c/scheduled"
    assert weblinks.page(WS, "general", P) == f"/w/acme/p/general/pages/{P}"
    assert weblinks.page(WS, "general", P, comment_thread_id=T) == (
        f"/w/acme/p/general/pages/{P}?thread={T}"
    )
    assert weblinks.memory_item(WS, P) == f"/w/acme/memories/{P}"
    assert weblinks.absolute("/w/acme").endswith("/w/acme")


def test_links_read_back_as_what_they_show() -> None:
    assert weblinks.reference(f"/w/acme/c/{C}") == ("conversation", C)
    assert weblinks.reference(f"/w/acme/c/{C}/t/{R}") == ("conversation", C)
    assert weblinks.reference(f"/w/acme/p/general/pages/{P}") == ("page", P)
    assert weblinks.reference(f"/w/acme/memories/{P}/") == ("memory", P)
    assert weblinks.reference("/w/acme/c/scheduled") is None
    assert weblinks.reference(f"/elsewhere/pages/{P}") is None
