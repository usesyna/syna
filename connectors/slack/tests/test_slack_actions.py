import pytest
from pydantic import ValidationError
from slack_fakes import GENERAL, SECRETS, WORKSPACE, Slack, at
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    TransientError,
)
from syna_connector_sdk.testing import target_finds
from syna_connector_slack import PostedMessage, SlackConnector
from syna_connector_slack.actions import PostMessageInput

POSTED = at("2026-03-15", "11:00", 7)


async def test_post_a_message_by_channel_id():
    slack = Slack()
    run = slack.tester()
    result = await run.action("post_message", {"channel": GENERAL, "text": "Deploy done"})
    assert result == PostedMessage(
        channel=GENERAL,
        ts=POSTED,
        url=f"{WORKSPACE}/archives/{GENERAL}/p{POSTED.replace('.', '')}",
    )
    assert slack.posted == [{"channel": GENERAL, "text": "Deploy done"}]
    assert slack.source.requests[-1].headers["Authorization"] == f"Bearer {SECRETS['bot_token']}"
    run.assert_no_secret_leaked(result)


@pytest.mark.parametrize("name", ["#general", "general", "#General", " general "])
async def test_post_by_channel_name(name):
    slack = Slack()
    result = await slack.tester().action("post_message", {"channel": name, "text": "hi"})
    assert result.channel == GENERAL
    assert slack.posted[0]["channel"] == GENERAL


async def test_post_in_a_thread_links_to_the_reply():
    slack = Slack()
    thread = at("2026-03-12", "09:00")
    result = await slack.tester().action(
        "post_message", {"channel": GENERAL, "text": "on it", "thread_ts": thread}
    )
    assert slack.posted[0]["thread_ts"] == thread
    assert result.url.endswith(f"?thread_ts={thread}&cid={GENERAL}")


async def test_the_text_is_posted_as_written_without_triggering_mentions():
    slack = Slack()
    await slack.tester().action(
        "post_message", {"channel": GENERAL, "text": "<!channel> a & b <@U1> https://example.com"}
    )
    assert slack.posted[0]["text"] == ("&lt;!channel&gt; a &amp; b &lt;@U1&gt; https://example.com")


async def test_only_channels_of_the_connection_can_be_written_to():
    slack = Slack()
    slack.add_channel("C0OTHER1", "random")
    for channel in ("C0OTHER1", "#random", "C0NOPE01"):
        with pytest.raises(InvalidConfigurationError) as raised:
            await slack.tester().action("post_message", {"channel": channel, "text": "hi"})
        assert "is not one of the channels of this connection" in raised.value.message
    assert slack.posted == []


@pytest.mark.parametrize(
    "data",
    [
        {"channel": GENERAL, "text": ""},
        {"channel": GENERAL, "text": "x" * 4001},
        {"channel": "", "text": "hi"},
        {"channel": GENERAL, "text": "hi", "thread_ts": "yesterday"},
    ],
)
async def test_invalid_input_is_refused_before_anything_is_sent(data):
    slack = Slack()
    with pytest.raises(ValidationError):
        await slack.tester().action("post_message", data)
    assert slack.posted == []


async def test_the_bot_must_be_in_the_channel_to_post():
    slack = Slack()
    slack.fail("chat.postMessage", error="not_in_channel")
    with pytest.raises(PermissionLostError) as raised:
        await slack.tester().action("post_message", {"channel": GENERAL, "text": "hi"})
    assert raised.value.message == f"The bot is not a member of {GENERAL}."
    assert "/invite" in raised.value.fix


async def test_posting_needs_the_chat_write_scope():
    slack = Slack()
    slack.fail("chat.postMessage", error="missing_scope", needed="chat:write")
    with pytest.raises(PermissionLostError) as raised:
        await slack.tester().action("post_message", {"channel": GENERAL, "text": "hi"})
    assert raised.value.message == "The Slack app is missing the permission chat:write."


async def test_posting_to_an_archived_channel_is_explained():
    slack = Slack()
    slack.fail("chat.postMessage", error="is_archived")
    with pytest.raises(ConnectorError, match="archived"):
        await slack.tester().action("post_message", {"channel": GENERAL, "text": "hi"})


async def test_a_rejected_token_is_reported_when_posting():
    slack = Slack()
    slack.fail("chat.postMessage", error="invalid_auth")
    with pytest.raises(AuthenticationError):
        await slack.tester().action("post_message", {"channel": GENERAL, "text": "hi"})


async def test_a_post_is_never_sent_twice():
    slack = Slack()
    slack.fail("chat.postMessage", status=503)
    run = slack.tester()
    with pytest.raises(TransientError):
        await run.action("post_message", {"channel": GENERAL, "text": "hi"})
    assert len([r for r in slack.source.requests if r.url.path.endswith("chat.postMessage")]) == 1
    assert run.sleeps == []


def test_the_action_is_described_for_the_interface():
    (action,) = SlackConnector.actions()
    described = action.describe()
    assert action.name == "post_message"
    assert described["input_schema"]["required"] == ["channel", "text"]


async def test_a_reply_names_the_imported_message_it_goes_under():
    slack = Slack()
    root = slack.post(at("2026-03-02", "09:00"), "Who reviews?")
    slack.reply(root["ts"], at("2026-03-02", "09:10"), "Me")
    lone = slack.post(at("2026-03-02", "12:00"), "lunch?")
    items = (await slack.tester().pull()).upserts
    (post,) = SlackConnector.actions()

    def found(channel: str, thread_ts: str | None) -> list[str]:
        payload = PostMessageInput(channel=channel, text="Hi", thread_ts=thread_ts)
        targets = post.targets(payload)
        return [i.external_id for i in items if any(target_finds(t, i) for t in targets)]

    # The day of a thread is found too: the same channel, so the same readers.
    thread = [f"{GENERAL}:day:2026-03-02", f"{GENERAL}:thread:{root['ts']}"]
    assert sorted(found(GENERAL, root["ts"])) == thread
    assert sorted(found("#general", root["ts"])) == thread
    assert found(GENERAL, lone["ts"]) == [f"{GENERAL}:day:2026-03-02"]
    assert found("#random", root["ts"]) == []
    assert post.targets(PostMessageInput(channel=GENERAL, text="Hi")) == ()
