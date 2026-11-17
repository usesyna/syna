from slack_fakes import GENERAL, SECRET_ROOM, Slack, at, event, new_message, signed
from syna_connector_sdk import ItemDelete, ItemUpsert


def private_workspace() -> Slack:
    slack = Slack()
    slack.add_channel(SECRET_ROOM, "leadership", private=True, members=4)
    slack.post(at("2026-03-12", "09:00"), "public chatter")
    slack.post(at("2026-03-12", "09:05"), "salary bands", channel=SECRET_ROOM)
    root = slack.post(at("2026-03-12", "10:00"), "reorg plan", channel=SECRET_ROOM)
    slack.reply(root["ts"], at("2026-03-12", "10:05"), "agreed", channel=SECRET_ROOM)
    return slack


BOTH = {"channels": [GENERAL, SECRET_ROOM]}


async def test_private_channels_are_skipped_by_default():
    slack = private_workspace()
    result = await slack.tester(**BOTH).pull()
    assert [i.external_id for i in result.upserts] == [f"{GENERAL}:day:2026-03-12"]
    assert all(not i.restricted for i in result.upserts)
    assert result.deletes == []
    assert set(result.cursor["channels"]) == {GENERAL}
    # Nothing of the private channel is even read.
    assert all(c["channel"] != SECRET_ROOM for c in slack.calls("conversations.history"))
    assert all(c["channel"] != SECRET_ROOM for c in slack.calls("conversations.replies"))


async def test_private_channels_can_be_imported_and_are_marked_restricted():
    slack = private_workspace()
    result = await slack.tester(restricted_content="import", **BOTH).pull()
    items = {i.external_id: i for i in result.upserts}
    assert sorted(items) == [
        f"{GENERAL}:day:2026-03-12",
        f"{SECRET_ROOM}:day:2026-03-12",
        f"{SECRET_ROOM}:thread:{at('2026-03-12', '10:00')}",
    ]
    assert items[f"{GENERAL}:day:2026-03-12"].restricted is False
    assert items[f"{SECRET_ROOM}:day:2026-03-12"].restricted is True
    assert items[f"{SECRET_ROOM}:thread:{at('2026-03-12', '10:00')}"].restricted is True
    assert items[f"{SECRET_ROOM}:day:2026-03-12"].metadata["private"] is True
    assert items[f"{SECRET_ROOM}:day:2026-03-12"].parent_external_id == SECRET_ROOM


async def test_a_public_channel_that_becomes_private_is_removed_when_private_is_skipped():
    slack = private_workspace()
    slack.channels[SECRET_ROOM]["is_private"] = False
    first = await slack.tester(**BOTH).pull()
    assert f"{SECRET_ROOM}:day:2026-03-12" in {i.external_id for i in first.upserts}

    slack.channels[SECRET_ROOM]["is_private"] = True
    second = await slack.tester(**BOTH).pull(first.cursor)
    assert second.deletes == [SECRET_ROOM]
    assert second.upserts == [] or all(i.external_id.startswith(GENERAL) for i in second.upserts)
    assert set(second.cursor["channels"]) == {GENERAL}


async def test_a_channel_that_becomes_private_is_read_again_with_the_mark_when_imported():
    slack = private_workspace()
    slack.channels[SECRET_ROOM]["is_private"] = False
    first = await slack.tester(restricted_content="import", **BOTH).pull()
    assert not any(i.restricted for i in first.upserts)

    slack.channels[SECRET_ROOM]["is_private"] = True
    slack.source.requests.clear()
    second = await slack.tester(restricted_content="import", **BOTH).pull(first.cursor)
    secret = [i for i in second.upserts if i.external_id.startswith(SECRET_ROOM)]
    assert secret
    assert all(i.restricted for i in secret)
    secret_reads = [
        c["oldest"] for c in slack.calls("conversations.history") if c["channel"] == SECRET_ROOM
    ]
    assert secret_reads[0] == at("2026-01-01", "00:00", 0)


async def test_switching_private_channels_off_removes_what_was_imported():
    slack = private_workspace()
    first = await slack.tester(restricted_content="import", **BOTH).pull()
    second = await slack.tester(**BOTH).pull(first.cursor)
    assert second.deletes == [SECRET_ROOM]


async def test_webhook_of_a_private_channel_is_ignored_and_forgets_its_items_when_skipped():
    slack = private_workspace()
    run = slack.tester(**BOTH)
    root = at("2026-03-12", "10:00")
    message = new_message(at("2026-03-12", "10:05"), channel=SECRET_ROOM, channel_type="group")
    result = await run.webhook(signed(event(message)))
    assert result.events == (ItemDelete(f"{SECRET_ROOM}:day:2026-03-12"),)

    reply = {**message, "thread_ts": root}
    result = await run.webhook(signed(event(reply, "Ev0002")))
    assert result.events == (
        ItemDelete(f"{SECRET_ROOM}:thread:{root}"),
        ItemDelete(f"{SECRET_ROOM}:day:2026-03-12"),
    )
    assert slack.source.requests == []


async def test_webhook_of_a_private_channel_is_marked_restricted_when_imported():
    slack = private_workspace()
    run = slack.tester(restricted_content="import", **BOTH)
    message = new_message(at("2026-03-12", "09:05"), channel=SECRET_ROOM, channel_type="group")
    result = await run.webhook(signed(event(message)))
    (upsert,) = result.events
    assert isinstance(upsert, ItemUpsert)
    assert upsert.item.external_id == f"{SECRET_ROOM}:day:2026-03-12"
    assert upsert.item.restricted is True
    assert "salary bands" in upsert.item.body


async def test_webhook_trusts_slack_over_the_payload_about_privacy():
    # An event that does not say whether the channel is private: Slack is asked.
    slack = private_workspace()
    run = slack.tester(**BOTH)
    message = new_message(at("2026-03-12", "09:05"), channel=SECRET_ROOM)
    del message["channel_type"]
    result = await run.webhook(signed(event(message)))
    assert result.events == (ItemDelete(f"{SECRET_ROOM}:day:2026-03-12"),)
    assert len(slack.calls("conversations.info")) == 1


async def test_a_channel_converted_to_private_is_removed_when_skipped_and_kept_when_imported():
    slack = private_workspace()
    converted = {
        "type": "message",
        "subtype": "channel_convert_to_private",
        "channel": SECRET_ROOM,
        "channel_type": "group",
        "ts": at("2026-03-13", "09:00"),
    }
    skipping = await slack.tester(**BOTH).webhook(signed(event(converted)))
    assert skipping.events == (ItemDelete(SECRET_ROOM),)
    importing = await slack.tester(restricted_content="import", **BOTH).webhook(
        signed(event(converted))
    )
    assert importing.events == ()
