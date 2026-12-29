import httpx
import pytest
from slack_fakes import GENERAL, WORKSPACE, Slack, at
from syna_connector_sdk import PermissionLostError, RateLimitedError

CHANNEL = f"{WORKSPACE}/archives/{GENERAL}"


def by_id(result):
    return {item.external_id: item for item in result.upserts}


async def test_messages_without_replies_are_grouped_one_item_per_day():
    slack = Slack()
    slack.post(at("2026-03-02", "09:00"), "Standup is at *10:00*")
    slack.post(at("2026-03-02", "17:30"), "Thanks all, <@U2> has the notes", user="U2")
    slack.post(at("2026-03-03", "08:15"), "Good morning :wave:")
    result = await slack.tester().pull()

    items = by_id(result)
    assert sorted(items) == [f"{GENERAL}:day:2026-03-02", f"{GENERAL}:day:2026-03-03"]
    day = items[f"{GENERAL}:day:2026-03-02"]
    assert day.type == "message"
    assert day.title == "#general on 2026-03-02"
    assert (day.parent_external_id, day.parent_is_scope) == (GENERAL, True)
    assert day.restricted is False
    assert day.url == f"{CHANNEL}/p{at('2026-03-02', '09:00').replace('.', '')}"
    assert day.body == (
        "Messages in #general on 2026-03-02. Times are UTC.\n\n"
        f"**Ada** · [09:00]({day.url})\n\nStandup is at **10:00**\n\n"
        f"**Grace H** · [17:30]({CHANNEL}/p{at('2026-03-02', '17:30').replace('.', '')})"
        "\n\nThanks all, @Grace H has the notes"
    )
    assert day.created_at.isoformat() == "2026-03-02T09:00:00+00:00"
    assert day.updated_at.isoformat() == "2026-03-02T17:30:00+00:00"
    assert day.labels == ("general",)
    assert day.metadata == {
        "kind": "day",
        "date": "2026-03-02",
        "channel": "general",
        "channel_id": GENERAL,
        "private": False,
        "messages": 2,
        "participants": ["Ada", "Grace H"],
    }
    assert "Good morning 👋" in items[f"{GENERAL}:day:2026-03-03"].body


async def test_a_thread_is_one_self_contained_item():
    slack = Slack()
    root = slack.post(at("2026-03-02", "09:00"), "Who can review the *pricing* page?")
    slack.reply(root["ts"], at("2026-03-02", "09:10"), "I can, <@U1> please share the link")
    slack.reply(
        root["ts"],
        at("2026-03-03", "08:00"),
        "Done, notes in the doc",
        user="U1",
        files=[{"name": "notes.pdf", "permalink": "https://acme.slack.com/files/U1/F1/notes.pdf"}],
    )
    # An ordinary message of the same day stays in the day item and is not part of the thread.
    slack.post(at("2026-03-02", "12:00"), "lunch?")
    result = await slack.tester().pull()

    items = by_id(result)
    assert sorted(items) == [
        f"{GENERAL}:day:2026-03-02",
        f"{GENERAL}:thread:{root['ts']}",
    ]
    thread = items[f"{GENERAL}:thread:{root['ts']}"]
    assert thread.title == "#general: Who can review the **pricing** page?"
    assert thread.author.name == "Ada"
    assert thread.author.external_id == "U1"
    root_link = f"{CHANNEL}/p{root['ts'].replace('.', '')}"
    assert thread.url == root_link
    reply_id = at("2026-03-02", "09:10").replace(".", "")
    reply_link = f"{CHANNEL}/p{reply_id}?thread_ts={root['ts']}&cid={GENERAL}"
    assert thread.body.startswith("Thread in #general started on 2026-03-02. Times are UTC.")
    assert (
        f"**Grace H** · [09:10]({reply_link})\n\nI can, @Ada please share the link" in thread.body
    )
    assert "Attached: [notes.pdf](https://acme.slack.com/files/U1/F1/notes.pdf)" in thread.body
    assert thread.body.index("pricing") < thread.body.index("I can") < thread.body.index("Done")
    assert thread.metadata["replies"] == 2
    assert thread.metadata["participants"] == ["Ada", "Grace H"]
    assert thread.updated_at.isoformat() == "2026-03-03T08:00:00+00:00"
    assert "lunch" not in thread.body
    day = items[f"{GENERAL}:day:2026-03-02"]
    assert "lunch?" in day.body
    assert "pricing" not in day.body


async def test_names_are_read_once_and_fall_back_gracefully():
    slack = Slack()
    slack.post(at("2026-03-02", "09:00"), "one", user="U1")
    slack.post(at("2026-03-02", "09:01"), "two <@U1>", user="U3")
    slack.post(at("2026-03-02", "09:02"), "three", user="U404")
    slack.post(
        at("2026-03-02", "09:03"),
        "deploy ok",
        user="",
        bot_id="B1",
        username="deploybot",
        subtype="bot_message",
    )
    result = await slack.tester().pull()
    body = by_id(result)[f"{GENERAL}:day:2026-03-02"].body
    assert "**Ada** · " in body  # display name
    assert "**linus** · " in body  # no profile names: the account name
    assert "**Someone** · " in body  # unknown account
    assert "**deploybot** · " in body
    asked = [c["user"] for c in slack.calls("users.info")]
    assert sorted(asked) == ["U1", "U3", "U404"]


async def test_files_attachments_and_noise_in_messages():
    slack = Slack()
    slack.post(
        at("2026-03-02", "09:00"),
        "",
        files=[
            {"name": "photo.png"},
            {"title": "x", "name": "report.xlsx", "permalink": "https://acme.slack.com/files/r"},
        ],
    )
    slack.post(
        at("2026-03-02", "09:01"),
        "",
        attachments=[
            {
                "title": "Build 12 failed",
                "title_link": "https://ci.example/12",
                "text": "tests: *3 failed*",
            }
        ],
    )
    slack.post(at("2026-03-02", "09:02"), "<@U2> has joined the channel", subtype="channel_join")
    slack.post(at("2026-03-02", "09:03"), "")  # nothing to show
    slack.post(at("2026-03-02", "09:04"), "set the topic", subtype="channel_topic")
    body = by_id(await slack.tester().pull())[f"{GENERAL}:day:2026-03-02"].body
    assert "Attached: photo.png, [report.xlsx](https://acme.slack.com/files/r)" in body
    assert "> **[Build 12 failed](https://ci.example/12)**\n> tests: **3 failed**" in body
    assert "joined" not in body
    assert "topic" not in body
    assert body.count("·") == 2


async def test_days_with_nothing_to_show_make_no_item():
    slack = Slack()
    slack.post(at("2026-03-02", "09:00"), "", subtype="channel_join")
    result = await slack.tester().pull()
    assert result.upserts == []
    assert result.deletes == []
    assert result.checkpoints  # still ends with a checkpoint


async def test_long_thread_titles_are_shortened():
    slack = Slack()
    root = slack.post(at("2026-03-02", "09:00"), "word " * 40)
    slack.reply(root["ts"], at("2026-03-02", "09:01"), "ok")
    title = by_id(await slack.tester().pull())[f"{GENERAL}:thread:{root['ts']}"].title
    assert len(title) <= len("#general: ") + 80
    assert title.endswith("…")


async def test_a_thread_started_with_a_file_gets_a_title_from_it():
    slack = Slack()
    root = slack.post(at("2026-03-02", "09:00"), "", files=[{"name": "design.fig"}])
    slack.reply(root["ts"], at("2026-03-02", "09:01"), "nice")
    title = by_id(await slack.tester().pull())[f"{GENERAL}:thread:{root['ts']}"].title
    assert title == "#general: design.fig"


async def test_broadcast_replies_are_not_duplicated_in_the_day():
    slack = Slack()
    root = slack.post(at("2026-03-02", "09:00"), "question")
    slack.reply(root["ts"], at("2026-03-02", "09:05"), "answer", subtype="thread_broadcast")
    items = by_id(await slack.tester().pull())
    assert f"{GENERAL}:thread:{root['ts']}" in items
    assert f"{GENERAL}:day:2026-03-02" not in items


async def test_a_deleted_first_message_leaves_its_replies_readable():
    slack = Slack()
    root = slack.post(at("2026-03-02", "09:00"), "", subtype="tombstone")
    slack.reply(root["ts"], at("2026-03-02", "09:05"), "still relevant")
    thread = by_id(await slack.tester().pull())[f"{GENERAL}:thread:{root['ts']}"]
    assert "_This message was deleted._" in thread.body
    assert "still relevant" in thread.body


async def test_history_is_read_in_windows_and_pages_and_checkpointed():
    slack = Slack()
    for day in range(1, 29):
        slack.post(at(f"2026-02-{day:02d}", "09:00"), f"note {day}")
    # More than one page of the same day.
    for minute in range(450):
        slack.post(at("2026-03-10", "10:00", minute), f"burst {minute}")
    result = await slack.tester().pull()

    items = by_id(result)
    assert len(items) == 29
    assert items[f"{GENERAL}:day:2026-03-10"].metadata["messages"] == 450
    assert len(slack.calls("conversations.history")) > 3
    pages = [c.get("cursor") for c in slack.calls("conversations.history")]
    assert pages.count(None) == 3  # three windows from the creation of the channel
    assert len(result.checkpoints) >= 3
    state = result.cursor["channels"][GENERAL]
    assert state["until"].startswith("1773576000.")  # 2026-03-15 12:00 UTC
    assert state["name"] == "general"


async def test_first_sync_starts_at_the_creation_of_the_channel_or_the_chosen_date():
    slack = Slack()
    await slack.tester().pull()
    assert slack.calls("conversations.history")[0]["oldest"] == at("2026-01-01", "00:00", 0)

    later = Slack()
    await later.tester(start_date="2026-03-01").pull()
    assert later.calls("conversations.history")[0]["oldest"] == at("2026-03-01", "00:00", 0)


async def test_next_sync_reads_again_only_the_overlap():
    slack = Slack()
    slack.post(at("2026-03-02", "09:00"), "old")
    first = await slack.tester().pull()
    slack.post(at("2026-03-15", "10:00"), "new")
    slack.source.requests.clear()
    second = await slack.tester().pull(first.cursor)

    oldest = slack.calls("conversations.history")[0]["oldest"]
    assert oldest == at("2026-03-08", "00:00", 0)  # seven days back, from the start of the day
    assert [i.external_id for i in second.upserts] == [f"{GENERAL}:day:2026-03-15"]
    assert second.cursor["channels"][GENERAL]["until"] == first.cursor["channels"][GENERAL]["until"]


async def test_edits_inside_the_overlap_update_the_day():
    slack = Slack()
    slack.post(at("2026-03-12", "09:00"), "teh plan")
    first = await slack.tester().pull()
    slack.edit(at("2026-03-12", "09:00"), "the plan")
    second = await slack.tester().pull(first.cursor)
    assert "the plan" in by_id(second)[f"{GENERAL}:day:2026-03-12"].body
    assert "teh" not in by_id(second)[f"{GENERAL}:day:2026-03-12"].body


async def test_a_message_deleted_inside_the_overlap_leaves_the_day():
    slack = Slack()
    slack.post(at("2026-03-12", "09:00"), "keep")
    slack.post(at("2026-03-12", "09:30"), "remove me")
    first = await slack.tester().pull()
    slack.delete(at("2026-03-12", "09:30"))
    second = await slack.tester().pull(first.cursor)
    body = by_id(second)[f"{GENERAL}:day:2026-03-12"].body
    assert "keep" in body
    assert "remove me" not in body


async def test_a_day_left_empty_is_deleted():
    slack = Slack()
    slack.post(at("2026-03-12", "09:00"), "only message")
    slack.post(at("2026-03-13", "09:00"), "other")
    first = await slack.tester().pull()
    slack.delete(at("2026-03-12", "09:00"))
    second = await slack.tester().pull(first.cursor)
    assert second.deletes == [f"{GENERAL}:day:2026-03-12"]
    assert [i.external_id for i in second.upserts] == [f"{GENERAL}:day:2026-03-13"]


async def test_late_replies_inside_the_overlap_update_the_thread_and_only_it():
    slack = Slack()
    root = slack.post(at("2026-03-11", "09:00"), "release notes?")
    slack.reply(root["ts"], at("2026-03-11", "09:05"), "draft is ready")
    quiet = slack.post(at("2026-03-12", "09:00"), "other topic")
    slack.reply(quiet["ts"], at("2026-03-12", "09:05"), "ok")
    first = await slack.tester().pull()
    assert len(slack.calls("conversations.replies")) == 2

    slack.reply(root["ts"], at("2026-03-14", "16:00"), "published!")
    slack.source.requests.clear()
    second = await slack.tester().pull(first.cursor)
    threads = [i for i in second.upserts if i.metadata["kind"] == "thread"]
    assert [i.external_id for i in threads] == [f"{GENERAL}:thread:{root['ts']}"]
    assert "published!" in threads[0].body
    # The thread that did not change is not fetched again.
    assert [c["ts"] for c in slack.calls("conversations.replies")] == [root["ts"]]


async def test_edit_of_a_first_message_and_a_removed_reply_update_the_thread():
    slack = Slack()
    root = slack.post(at("2026-03-11", "09:00"), "release notes?")
    slack.reply(root["ts"], at("2026-03-11", "09:05"), "draft is ready")
    last = slack.reply(root["ts"], at("2026-03-11", "09:06"), "wrong thread")
    first = await slack.tester().pull()

    slack.edit(root["ts"], "release notes for 2.4?")
    second = await slack.tester().pull(first.cursor)
    assert "2.4" in by_id(second)[f"{GENERAL}:thread:{root['ts']}"].body

    slack.delete(last["ts"])
    third = await slack.tester().pull(second.cursor)
    body = by_id(third)[f"{GENERAL}:thread:{root['ts']}"].body
    assert "draft is ready" in body
    assert "wrong thread" not in body


async def test_a_thread_whose_replies_are_all_deleted_becomes_a_plain_message_again():
    slack = Slack()
    root = slack.post(at("2026-03-11", "09:00"), "question")
    only = slack.reply(root["ts"], at("2026-03-11", "09:05"), "answer")
    first = await slack.tester().pull()
    slack.delete(only["ts"])
    second = await slack.tester().pull(first.cursor)
    assert second.deletes == [f"{GENERAL}:thread:{root['ts']}"]
    assert f"{GENERAL}:day:2026-03-11" in by_id(second)
    assert "question" in by_id(second)[f"{GENERAL}:day:2026-03-11"].body


async def test_a_message_that_gets_its_first_reply_moves_out_of_the_day():
    slack = Slack()
    root = slack.post(at("2026-03-11", "09:00"), "question")
    slack.post(at("2026-03-11", "09:30"), "unrelated")
    first = await slack.tester().pull()
    assert "question" in by_id(first)[f"{GENERAL}:day:2026-03-11"].body
    slack.reply(root["ts"], at("2026-03-11", "09:40"), "answer")
    second = await slack.tester().pull(first.cursor)
    items = by_id(second)
    assert "question" not in items[f"{GENERAL}:day:2026-03-11"].body
    assert "answer" in items[f"{GENERAL}:thread:{root['ts']}"].body


async def test_cursor_keeps_only_recent_threads():
    slack = Slack()
    for day in ("2026-02-02", "2026-03-13"):
        root = slack.post(at(day, "09:00"), f"question {day}")
        slack.reply(root["ts"], at(day, "09:05"), "answer")
    result = await slack.tester().pull()
    threads = result.cursor["channels"][GENERAL]["threads"]
    assert len(threads) == 1
    assert at("2026-03-13", "09:00") in threads


async def test_renamed_channel_is_read_again_with_its_new_name():
    slack = Slack()
    slack.post(at("2026-02-02", "09:00"), "long ago")
    first = await slack.tester().pull()
    assert by_id(first)[f"{GENERAL}:day:2026-02-02"].title == "#general on 2026-02-02"
    slack.channels[GENERAL]["name"] = "company"
    second = await slack.tester().pull(first.cursor)
    assert by_id(second)[f"{GENERAL}:day:2026-02-02"].title == "#company on 2026-02-02"
    assert second.cursor["channels"][GENERAL]["name"] == "company"


async def test_a_channel_removed_from_the_connection_takes_its_content_with_it():
    slack = Slack()
    slack.add_channel("C0OTHER1", "random")
    slack.post(at("2026-03-12", "09:00"), "hello")
    both = await slack.tester(channels=[GENERAL, "C0OTHER1"]).pull()
    assert set(both.cursor["channels"]) == {GENERAL, "C0OTHER1"}
    one = await slack.tester().pull(both.cursor)
    assert one.deletes == ["C0OTHER1"]
    assert set(one.cursor["channels"]) == {GENERAL}


async def test_each_channel_keeps_its_own_position():
    slack = Slack()
    slack.add_channel("C0OTHER1", "random", created="2026-03-01")
    slack.post(at("2026-03-12", "09:00"), "hello", channel="C0OTHER1")
    result = await slack.tester(channels=[GENERAL, "C0OTHER1"]).pull()
    assert [i.external_id for i in result.upserts] == ["C0OTHER1:day:2026-03-12"]
    assert result.upserts[0].title == "#random on 2026-03-12"
    assert set(result.cursor["channels"]) == {GENERAL, "C0OTHER1"}


async def test_a_channel_the_bot_cannot_read_does_not_block_the_others():
    slack = Slack()
    slack.add_channel("C0OTHER1", "random", member=False)
    slack.post(at("2026-03-12", "09:00"), "hello")
    run = slack.tester(channels=["C0OTHER1", GENERAL])
    result = await run.pull(raise_errors=False)
    assert [i.external_id for i in result.upserts] == [f"{GENERAL}:day:2026-03-12"]
    assert isinstance(result.error, PermissionLostError)
    assert result.error.message == "The bot is not a member of #random."
    assert "/invite" in result.error.fix
    assert result.cursor["channels"][GENERAL]["until"]


async def test_no_channel_chosen_yields_just_a_checkpoint():
    result = await Slack().tester(channels=[]).pull()
    assert result.upserts == []
    assert result.cursor == {"channels": {}}


async def test_rate_limit_short_wait_is_waited_out():
    slack = Slack()
    slack.post(at("2026-03-12", "09:00"), "hello")
    slack.fail("conversations.history", status=429, headers={"Retry-After": "2"}, times=1)
    run = slack.tester()
    result = await run.pull()
    assert run.sleeps == [2.0]
    assert len(result.upserts) == 1


async def test_rate_limit_long_wait_stops_the_sync_and_keeps_progress():
    slack = Slack()
    slack.post(at("2026-02-12", "09:00"), "january to february")
    slack.post(at("2026-03-12", "09:00"), "march")
    # The first window answers; the next ones are limited for five minutes.
    slack.fail("conversations.history", status=429, headers={"Retry-After": "300"}, after=1)
    result = await slack.tester().pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert result.error.retry_after == 300
    assert result.checkpoints
    # The first window is kept; the sync resumes from there instead of from the beginning.
    assert result.cursor["channels"][GENERAL]["until"] == at("2026-01-31", "00:00", 0)
    assert [i.external_id for i in result.upserts] == []
    resumed = Slack()
    resumed.post(at("2026-03-12", "09:00"), "march")
    assert [i.external_id for i in (await resumed.tester().pull(result.cursor)).upserts] == [
        f"{GENERAL}:day:2026-03-12"
    ]


async def test_slack_error_in_an_http_200_rate_limit_is_raised_as_rate_limited():
    slack = Slack()
    slack.fail("conversations.history", error="ratelimited", headers={"Retry-After": "45"})
    result = await slack.tester().pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert result.error.retry_after == 45


async def test_server_errors_are_retried_then_reported_as_temporary():
    slack = Slack()
    slack.post(at("2026-03-12", "09:00"), "hello")
    slack.fail("conversations.history", status=503, times=2)
    run = slack.tester()
    assert len((await run.pull()).upserts) == 1
    assert len(run.sleeps) == 2

    down = Slack()
    down.fail("conversations.history", status=503)
    from syna_connector_sdk import TransientError

    with pytest.raises(TransientError):
        await down.tester().pull()


def limited(slack: Slack, method: str, budget: int, retry_after: int) -> list[int]:
    """Let ``budget`` calls of a method through, then answer that there were too many."""
    left, answer = [budget], slack.source.transport.handler

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(method):
            if left[0] <= 0:
                return httpx.Response(429, headers={"Retry-After": str(retry_after)})
            left[0] -= 1
        return answer(request)

    slack.source.transport = httpx.MockTransport(handle)
    return left


async def test_threads_read_before_a_long_limit_are_not_read_again():
    slack = Slack()
    for number in range(1, 26):
        root = at("2026-03-10", "09:00", number)
        slack.post(root, f"question {number}")
        slack.reply(root, at("2026-03-10", "10:00", number), "answer")
    left = limited(slack, "conversations.replies", 12, retry_after=300)

    stopped = await slack.tester().pull(raise_errors=False)
    assert isinstance(stopped.error, RateLimitedError)
    assert len(stopped.upserts) == 12
    assert len(stopped.cursor["channels"][GENERAL]["threads"]) == 12

    left[0] = 13
    resumed = await slack.tester().pull(stopped.cursor)
    assert len(resumed.upserts) == 13
    assert len({item.external_id for item in stopped.upserts + resumed.upserts}) == 25


async def test_a_sync_waits_out_a_limit_of_up_to_a_minute():
    slack = Slack()
    slack.post(at("2026-03-12", "09:00"), "hello")
    slack.fail("conversations.history", status=429, headers={"Retry-After": "45"}, times=2)
    run = slack.tester()
    result = await run.pull()
    assert run.sleeps == [45.0, 45.0]
    assert len(result.upserts) == 1
