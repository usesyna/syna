"""The data of the sample company tells the same story in every language."""

import pytest

from syna.sample import content


def _shape(language: str) -> dict:
    data = content.load(language)
    return {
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
