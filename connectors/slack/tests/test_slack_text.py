import pytest
from syna_connector_slack.text import to_markdown, user_ids

USERS = {"U1": "Ada", "U2": "Grace H"}
CHANNELS = {"C1": "general"}


def convert(text: str) -> str:
    return to_markdown(text, USERS, CHANNELS)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("hello <@U1>, see <@U2>", "hello @Ada, see @Grace H"),
        ("<@U9> joined", "@someone joined"),
        ("<@U9|bob> joined", "@bob joined"),
        ("in <#C1|general> and <#C1> and <#C9>", "in #general and #general and #channel"),
        ("<!here> <!channel> <!everyone>", "@here @channel @everyone"),
        ("<!subteam^S1|@oncall> please", "@oncall please"),
        ("<!subteam^S1> please", "@group please"),
        ("<!date^1392734382^{date_short}|Feb 18, 2014>", "Feb 18, 2014"),
        ("<https://example.com/a?b=1&amp;c=2>", "https://example.com/a?b=1&c=2"),
        ("<https://example.com|the site>", "[the site](https://example.com)"),
        ("<https://example.com|https://example.com>", "https://example.com"),
        ("<mailto:ada@example.com|ada@example.com>", "ada@example.com"),
        ("<mailto:ada@example.com>", "ada@example.com"),
    ],
)
def test_mentions_and_links_become_readable(text, expected):
    assert convert(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("this is *bold* text", "this is **bold** text"),
        ("this is ~gone~ text", "this is ~~gone~~ text"),
        ("this is _italic_ text", "this is _italic_ text"),
        ("2 * 3 * 4", "2 * 3 * 4"),
        ("snake_case and a*b*c", "snake_case and a*b*c"),
        ("<https://example.com/~ada/~notes>", "https://example.com/~ada/~notes"),
        ("*see <@U1>*", "**see @Ada**"),
    ],
)
def test_emphasis_is_translated_without_touching_other_text(text, expected):
    assert convert(text) == expected


def test_code_is_left_exactly_as_written():
    text = "run `ls *.py <@U1> :fire:` then\n```\nfor x in *a*:\n  print(&lt;x&gt; :smile:)\n```"
    assert convert(text) == (
        "run `ls *.py <@U1> :fire:` then\n```\nfor x in *a*:\n  print(<x> :smile:)\n```"
    )


def test_entities_are_decoded_once():
    assert convert("a &lt; b &amp;&amp; c &gt; d &amp;lt;") == "a < b && c > d &lt;"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (":tada: shipped :+1::skin-tone-3:", "🎉 shipped 👍"),
        (":party_parrot:", "(party parrot)"),
        (":custom-thing:", "(custom thing)"),
        ("at 10:30:45 sharp", "at 10:30:45 sharp"),
        ("a:b:c and http://x:80:90", "a:b:c and http://x:80:90"),
        ("ratio 3:1:2", "ratio 3:1:2"),
    ],
)
def test_emoji_become_characters_and_clock_times_survive(text, expected):
    assert convert(text) == expected


def test_quotes_and_bullets():
    text = "&gt; quoted line\n• one\n  ◦ nested"
    assert convert(text) == "> quoted line\n- one\n  - nested"


def test_unknown_people_never_show_an_id():
    assert "U0X" not in to_markdown("<@U0X> said hi")


def test_empty_and_whitespace_only_text():
    assert convert("") == ""
    assert convert("  \n ") == ""


def test_mentions_are_found_outside_and_inside_text():
    assert user_ids("<@U1> and <@U2|grace> and <@W3> not <#C1> or <!here>") == {"U1", "U2", "W3"}
