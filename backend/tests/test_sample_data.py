"""The data of the sample company tells the same story in every language."""

import pytest

from syna.sample import content


def _shape(language: str) -> dict:
    data = content.load(language)
    return {
        "icons": {
            spec["key"]: spec.get("icon")
            for source, name in (
                ("pages", "pages"),
                ("embeds", "pages"),
                ("personal", "pages"),
                ("databases", "databases"),
                ("tracking", "databases"),
            )
            for spec in data[source][name]
        },
        "channels": [
            (
                channel["key"],
                channel["project"],
                channel.get("private", False),
                channel.get("level"),
                [
                    (m["by"], m["days_ago"], m["at"], m.get("thread"), m.get("pin", False))
                    for m in channel["messages"]
                ],
            )
            for channel in data["channels"]["channels"]
        ],
        "direct": [
            (d["between"], [(m["by"], m["days_ago"]) for m in d["messages"]])
            for d in data["channels"]["direct"]
        ],
        "tracking": [
            (spec["key"], spec["project"], [row.get("key") for row in spec["rows"]])
            for spec in data["tracking"]["databases"]
        ],
        "embeds": [
            [(spec["key"], spec["project"], spec.get("parent")) for spec in data["embeds"][name]]
            for name in ("whiteboards", "pages")
        ],
    }


def test_the_languages_have_the_same_conversations_databases_and_embeds() -> None:
    assert _shape("it") == _shape("en")


@pytest.mark.parametrize("language", content.LANGUAGES)
def test_the_messages_are_in_order_and_replies_follow_their_thread(language: str) -> None:
    for channel in [*content.load(language)["channels"]["channels"]]:
        moments = [(-m["days_ago"], m["at"]) for m in channel["messages"]]
        assert moments == sorted(moments), channel["key"]
        seen: set[str] = set()
        for message in channel["messages"]:
            if message.get("thread"):
                assert message["thread"] in seen, channel["key"]
            if message.get("key"):
                seen.add(message["key"])


def _titled_bodies(node: object) -> list[tuple[str, str]]:
    """Every (title, body) of the data, versions included: a version is a body of its page."""
    found: list[tuple[str, str]] = []
    if isinstance(node, dict):
        title = node.get("title")
        if isinstance(title, str):
            bodies = [node.get("body")] + [v.get("body") for v in node.get("versions", [])]
            found += [(title, body) for body in bodies if isinstance(body, str)]
        for value in node.values():
            found += _titled_bodies(value)
    elif isinstance(node, list):
        for value in node:
            found += _titled_bodies(value)
    return found


@pytest.mark.parametrize("language", ["en", "it"])
def test_no_sample_page_repeats_its_title_as_its_first_heading(language: str) -> None:
    data = content.load(language)
    pages = [data[name] for name in ("pages", "embeds", "personal")]
    repeated = [
        title
        for title, body in _titled_bodies(pages)
        if body.lstrip().startswith("#") and body.lstrip().split("\n")[0].lstrip("# ") == title
    ]
    assert repeated == []
