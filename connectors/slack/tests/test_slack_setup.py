import pytest
from pydantic import ValidationError
from slack_fakes import ALL_SCOPES, GENERAL, SECRET_ROOM, SECRETS, WORKSPACE, Slack, at
from syna_connector_sdk import (
    AuthenticationError,
    PermissionLostError,
    TransientError,
)
from syna_connector_sdk.testing import ConnectorTester
from syna_connector_slack import SlackConfig, SlackConnector, SlackSecrets


def test_manifest_describes_the_setup_form():
    described = SlackConnector.manifest.describe()
    assert described["key"] == "slack"
    assert described["discovery_field"] == "channels"
    assert described["capabilities"] == ["actions", "discovery", "pull", "webhook"]
    config = described["config_schema"]["properties"]
    assert config["restricted_content"]["default"] == "skip"
    assert described["secrets_schema"]["required"] == ["bot_token"]


def test_configuration_is_validated():
    assert SlackConfig(channels=[" c0general ", "C0GENERAL", "G0PRIVATE1"]).channels == [
        "C0GENERAL",
        "G0PRIVATE1",
    ]
    for value in ("#general", "general", "D0DIRECT01", "C1"):
        with pytest.raises(ValidationError, match="channel id"):
            SlackConfig(channels=[value])
    with pytest.raises(ValidationError):
        SlackConfig(restricted_content="everything")


@pytest.mark.parametrize("token", ["xoxp-user-token-1", "xapp-1-app-token", "abc"])
def test_only_bot_tokens_are_accepted(token):
    with pytest.raises(ValidationError, match="xoxb-"):
        SlackSecrets(bot_token=token)


async def test_a_wrong_kind_of_token_is_explained_without_echoing_it():
    run = ConnectorTester(
        SlackConnector(), config={}, secrets={"bot_token": "xoxp-secret-user-token"}
    )
    result = await run.check()
    assert not result.ok
    assert "xoxb-" in result.message
    assert "secret-user-token" not in result.message + (result.fix or "")


async def test_check_confirms_what_the_bot_can_read():
    slack = Slack()
    run = slack.tester()
    result = await run.check()
    assert result.ok
    assert result.message == "Connected to Acme as syna. 1 channel can be read."
    assert slack.source.requests[0].headers["Authorization"] == f"Bearer {SECRETS['bot_token']}"
    run.assert_no_secret_leaked(result)


async def test_check_before_choosing_channels():
    result = await Slack().tester(channels=[]).check()
    assert result.ok
    assert result.message == "Connected to Acme as syna. Choose the channels to import."


async def test_check_names_the_scopes_that_are_missing():
    result = await Slack(scopes="channels:read,chat:write").tester().check()
    assert not result.ok
    assert result.message == (
        "The Slack app is missing the permissions channels:history, users:read."
    )
    assert "Bot Token Scopes" in result.fix
    assert "Reinstall to Workspace" in result.fix


async def test_check_suggests_the_optional_scopes_and_the_signing_secret():
    slack = Slack(scopes="channels:read,channels:history,users:read")
    run = ConnectorTester(
        SlackConnector(),
        source=slack.source,
        config={"channels": [GENERAL]},
        secrets={"bot_token": SECRETS["bot_token"]},
    )
    result = await run.check()
    assert result.ok
    assert result.message == (
        "Connected to Acme as syna. 1 channel can be read. "
        "To import private channels, also add the permissions groups:history and groups:read. "
        "To let Syna post messages, add the permission chat:write. "
        "Save the signing secret to receive new messages in real time."
    )


async def test_check_explains_a_bad_token():
    slack = Slack()
    slack.fail("auth.test", error="invalid_auth")
    result = await slack.tester().check()
    assert not result.ok
    assert (
        result.message
        == "Slack rejected the bot token: it is wrong, revoked or the app was removed."
    )
    assert "xoxb-" in result.fix
    assert "OAuth & Permissions" in result.fix


@pytest.mark.parametrize(
    "code", ["not_authed", "token_revoked", "token_expired", "account_inactive"]
)
async def test_every_kind_of_rejected_token_asks_for_a_new_one(code):
    slack = Slack()
    slack.fail("auth.test", error=code)
    with pytest.raises(AuthenticationError):
        await slack.tester().pull()


async def test_check_names_the_channel_the_bot_has_not_joined():
    slack = Slack()
    slack.add_channel("C0RANDOM1", "random", member=False)
    result = await slack.tester(channels=[GENERAL, "C0RANDOM1"]).check()
    assert not result.ok
    assert result.message == "The bot is not a member of #random."
    assert "/invite" in result.fix


async def test_check_explains_a_channel_that_cannot_be_seen():
    slack = Slack(scopes="channels:read,channels:history,users:read")
    result = await slack.tester(channels=["C0MISSING"]).check()
    assert not result.ok
    assert result.message == "The bot cannot see the channel C0MISSING."
    assert "private channels it belongs to" in result.fix
    assert "groups:history and groups:read" in result.fix


async def test_check_refuses_direct_messages():
    slack = Slack()
    slack.channels["G0GROUPDM"] = {**slack.channels[GENERAL], "id": "G0GROUPDM", "is_mpim": True}
    result = await slack.tester(channels=["G0GROUPDM"]).check()
    assert not result.ok
    assert result.message == "G0GROUPDM is a direct message, which is never imported."


async def test_a_missing_scope_reported_by_slack_names_it():
    slack = Slack()
    slack.fail("users.info", error="missing_scope", needed="users:read", provided="channels:read")
    slack.post(at("2026-03-12", "09:00"), "hello")
    with pytest.raises(PermissionLostError) as raised:
        await slack.tester().pull()
    assert raised.value.message == "The Slack app is missing the permission users:read."
    assert "Reinstall to Workspace" in raised.value.fix


async def test_unknown_errors_are_reported_with_their_code():
    slack = Slack()
    slack.fail("auth.test", error="weird_thing")
    result = await slack.tester().check()
    assert result.message == "Slack answered with the error 'weird_thing'."


async def test_slack_internal_errors_are_temporary():
    slack = Slack()
    slack.fail("auth.test", error="service_unavailable")
    with pytest.raises(TransientError):
        await slack.tester().pull()


async def test_an_answer_that_is_not_json_is_temporary():
    slack = Slack()
    slack.source.add("GET", "https://slack.com/api/auth.test", status=200, text="<html>oops</html>")
    # The handler route registered first is served once, then the plain answer repeats.
    run = slack.tester(channels=[])
    await run.discover()
    with pytest.raises(TransientError):
        await run.discover()


async def test_discover_lists_channels_with_members_and_privacy():
    slack = Slack()
    slack.add_channel("C0RANDOM1", "random", members=1)
    slack.add_channel("C0OLD0001", "old", archived=True)
    slack.add_channel(SECRET_ROOM, "leadership", private=True, members=4)
    slack.add_channel("C0NOTIN01", "design", member=False, members=30)
    slack.add_channel("G0HIDDEN1", "hidden", private=True, member=False)
    found = await slack.tester(channels=[]).discover()

    assert [(r.id, r.name) for r in found] == [
        ("C0NOTIN01", "#design"),
        (GENERAL, "#general"),
        (SECRET_ROOM, "#leadership"),
        ("C0RANDOM1", "#random"),
    ]
    by_name = {r.name: r for r in found}
    assert by_name["#general"].description == "12 members, public"
    assert by_name["#random"].description == "1 member, public"
    assert by_name["#design"].description == "30 members, public, the app must be added to it first"
    assert by_name["#leadership"].description == (
        "4 members, private, left out unless private channels are imported"
    )
    assert by_name["#general"].url == f"{WORKSPACE}/archives/{GENERAL}"
    assert len(slack.calls("conversations.list")) == 2  # two channels per page in the fake


async def test_discover_marks_private_channels_as_imported_when_the_setting_says_so():
    slack = Slack()
    slack.add_channel(SECRET_ROOM, "leadership", private=True, members=4)
    found = await slack.tester(channels=[], restricted_content="import").discover()
    assert {r.name: r.description for r in found}["#leadership"] == "4 members, private"


async def test_discover_does_not_ask_for_private_channels_without_their_scope():
    slack = Slack(scopes="channels:read,channels:history,users:read")
    slack.add_channel(SECRET_ROOM, "leadership", private=True)
    found = await slack.tester(channels=[]).discover()
    assert [r.name for r in found] == ["#general"]
    assert slack.calls("conversations.list")[0]["types"] == "public_channel"


async def test_discover_asks_for_both_kinds_when_the_scopes_are_known_to_allow_it():
    slack = Slack(scopes=ALL_SCOPES)
    await slack.tester(channels=[]).discover()
    assert slack.calls("conversations.list")[0]["types"] == "public_channel,private_channel"


async def test_estimate_counts_days_and_threads():
    slack = Slack()
    slack.post(at("2026-03-02", "09:00"), "a")
    slack.post(at("2026-03-02", "10:00"), "b")
    slack.post(at("2026-03-03", "10:00"), "c")
    root = slack.post(at("2026-03-04", "10:00"), "question")
    slack.reply(root["ts"], at("2026-03-04", "10:05"), "answer")
    slack.post(at("2026-03-05", "10:00"), "", subtype="channel_join")
    estimate = await slack.tester().estimate()
    assert estimate.items == 3
    assert estimate.note is None


async def test_estimate_of_a_big_channel_is_extrapolated_and_says_so():
    slack = Slack()
    for minute in range(700):
        slack.post(at("2026-03-14", "00:00", minute), f"burst {minute}")
    estimate = await slack.tester().estimate()
    assert estimate.items > 5
    assert estimate.note == "Estimated from the most recent activity of each channel."
    assert len(slack.calls("conversations.history")) == 3


async def test_estimate_leaves_out_private_channels_the_settings_skip():
    slack = Slack()
    slack.add_channel(SECRET_ROOM, "leadership", private=True)
    slack.post(at("2026-03-02", "09:00"), "public")
    slack.post(at("2026-03-02", "09:00"), "private", channel=SECRET_ROOM)
    skipped = await slack.tester(channels=[GENERAL, SECRET_ROOM]).estimate()
    assert skipped.items == 1
    assert skipped.note == "1 private channel left out by the settings."
    imported = await slack.tester(
        channels=[GENERAL, SECRET_ROOM], restricted_content="import"
    ).estimate()
    assert imported.items == 2
    assert imported.note is None


async def test_secrets_never_appear_in_logs_urls_or_items():
    slack = Slack()
    slack.post(at("2026-03-02", "09:00"), "hello")
    run = slack.tester()
    result = await run.pull()
    run.assert_no_secret_leaked(result, await run.check(), await run.discover())
