"""First sync and later syncs: listing the selection, the mailbox history, deletions."""

from datetime import UTC, datetime

import httpx
import pytest
from gmail_fakes import (
    GMAIL,
    MAILBOX,
    MONDAY,
    SYNA,
    added,
    connect,
    deleted,
    gmail,
    history,
    label_removed,
    listing,
    message,
    queries,
    synced,
    thread,
)
from syna_connector_gmail import GmailConnector
from syna_connector_google_common.testing import OAUTH_CONFIG, OAUTH_SECRETS
from syna_connector_sdk import InvalidConfigurationError, ItemDelete, RateLimitedError
from syna_connector_sdk.testing import ConnectorTester


def no_history(source, start: str = "1000") -> None:
    history(source, start, [], latest=start)


async def test_first_sync_imports_one_item_per_conversation():
    conversation = thread(
        "18c1a",
        message("m1", attachments=("plan.pdf",), Cc="Alan Turing <alan@acme.example>"),
        message(
            "m2",
            sender=f"Ada Lovelace <{MAILBOX}>",
            to="Grace Hopper <grace@acme.example>",
            subject="Re: Q3 plan",
            text="Thanks, looks good.\n\nOn Mon, 2 Mar 2026 at 10:00, Grace wrote:\n> Hello Ada,",
            sent=MONDAY + 3_600_000,
            labels=("SENT",),
        ),
    )
    source = gmail(conversation)
    no_history(source)
    run = connect(source)
    result = await run.pull()

    (item,) = result.upserts
    assert item.external_id == "18c1a"
    assert item.type == "email"
    assert item.title == "Q3 plan"
    assert item.body_format == "text"
    assert item.body == (
        "From: Grace Hopper <grace@acme.example>\n"
        f"To: Ada Lovelace <{MAILBOX}>\n"
        "Cc: Alan Turing <alan@acme.example>\n"
        "Date: 2026-03-02 10:00 UTC\n"
        "Attachments: plan.pdf\n"
        "\n"
        "Hello Ada,\n\nthe plan is attached."
        "\n\n-----\n\n"
        f"From: Ada Lovelace <{MAILBOX}>\n"
        "To: Grace Hopper <grace@acme.example>\n"
        "Date: 2026-03-02 11:00 UTC\n"
        "\n"
        "Thanks, looks good."
    )
    assert item.url == "https://mail.google.com/mail/?authuser=ada%40acme.example#all/18c1a"
    assert (item.author.name, item.author.external_id) == ("Grace Hopper", "grace@acme.example")
    assert item.created_at == datetime(2026, 3, 2, 10, tzinfo=UTC)
    assert item.updated_at == datetime(2026, 3, 2, 11, tzinfo=UTC)
    assert item.labels == ("syna",)
    assert item.restricted is False
    assert item.metadata == {
        "mailbox": MAILBOX,
        "participants": [
            "Grace Hopper <grace@acme.example>",
            f"Ada Lovelace <{MAILBOX}>",
            "Alan Turing <alan@acme.example>",
        ],
        "messages": 2,
        "attachments": ["plan.pdf"],
        "content": "full",
    }
    assert result.cursor == synced("1000")
    (listed,) = queries(source, "/threads")
    assert listed == {"labelIds": SYNA, "maxResults": "25"}
    run.assert_no_secret_leaked(result)


async def test_drafts_spam_and_trash_are_never_imported():
    conversation = thread(
        "18c1a",
        message("m1"),
        message("m2", text="unsent words", labels=("DRAFT",)),
        message("m3", text="junk", labels=("SPAM",)),
        message("m4", text="binned", labels=("TRASH",)),
    )
    source = gmail(conversation, thread("18c2b", message("d1", labels=("DRAFT", SYNA))))
    no_history(source)
    result = await connect(source).pull()
    (item,) = result.upserts
    assert item.metadata["messages"] == 1
    for hidden in ("unsent words", "junk", "binned"):
        assert hidden not in item.body
    assert result.deletes == ["18c2b"]


async def test_listing_pages_are_checkpoints_and_resume():
    source = gmail()
    for thread_id in ("t1", "t2"):
        source.add("GET", f"{GMAIL}/threads/{thread_id}", json=thread(thread_id))
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing("t1", token="p2"))
    source.add(
        "GET",
        f"{GMAIL}/threads",
        params={"labelIds": SYNA, "pageToken": "p2"},
        json=listing("t2"),
    )
    no_history(source)
    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == ["t1", "t2"]
    assert result.checkpoints[0]["walk"] == {"index": 0, "page": "p2"}
    resumed = await connect(source).pull(result.checkpoints[0])
    assert [item.external_id for item in resumed.upserts] == ["t2"]


async def test_several_labels_and_a_search():
    source = gmail()
    source.add(
        "GET",
        f"{GMAIL}/threads",
        params={"labelIds": SYNA, "q": "after:2026/01/01"},
        json=listing("t1"),
    )
    source.add(
        "GET",
        f"{GMAIL}/threads",
        params={"labelIds": "Label_2", "q": "after:2026/01/01"},
        json=listing("t2"),
    )
    for thread_id in ("t1", "t2"):
        source.add("GET", f"{GMAIL}/threads/{thread_id}", json=thread(thread_id))
    no_history(source)
    result = await connect(
        source, labels=["syna", "clients/acme"], query="  after:2026/01/01 "
    ).pull()
    assert [item.external_id for item in result.upserts] == ["t1", "t2"]


async def test_a_search_alone():
    source = gmail()
    source.add(
        "GET", f"{GMAIL}/threads", params={"q": "from:board@acme.example"}, json=listing("t1")
    )
    source.add("GET", f"{GMAIL}/threads/t1", json=thread("t1"))
    no_history(source)
    result = await connect(source, labels=[], query="from:board@acme.example").pull()
    assert [item.external_id for item in result.upserts] == ["t1"]
    assert all("labelIds" not in query for query in queries(source, "/threads"))


async def test_a_missing_label_says_how_to_create_it():
    source = gmail()
    with pytest.raises(InvalidConfigurationError) as raised:
        await connect(source, labels=["board"]).pull()
    assert raised.value.message == "There is no label named 'board' in this mailbox."
    assert "Create filter" in raised.value.fix


async def test_later_syncs_read_the_history():
    source = gmail(thread("t1"), thread("t9"))
    history(
        source,
        "1000",
        [added("1001", "t1"), added("1002", "t5"), label_removed("1003", "t7")],
        latest="1010",
    )
    result = await connect(source).pull(synced("1000"))
    assert [item.external_id for item in result.upserts] == ["t1"]
    # t5 got mail but is not selected: nothing. t7 lost the label: removed.
    assert result.deletes == ["t7"]
    assert result.cursor == synced("1010")
    fetched = [r.url.path for r in source.requests if "/threads/" in r.url.path]
    assert fetched == ["/gmail/v1/users/me/threads/t1"]


async def test_history_pages_are_checkpoints():
    source = gmail(thread("t1"), thread("t2"))
    history(source, "1000", [added("1001", "t1")], following="h2")
    source.add(
        "GET",
        f"{GMAIL}/history",
        params={"pageToken": "h2"},
        json={"history": [added("1002", "t2")], "historyId": "1005"},
    )
    result = await connect(source).pull(synced("1000"))
    assert [c["history_id"] for c in result.checkpoints] == ["1001", "1005"]
    assert [item.external_id for item in result.upserts] == ["t1", "t2"]


async def test_deleted_conversations_and_messages():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads/t1", params={"format": "full"}, status=404, json={})
    history(source, "1000", [deleted("1001", "t1"), deleted("1002", "t3")])
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing("t1"))
    result = await connect(source).pull(synced("1000"))
    assert result.deletes == ["t1", "t3"]


async def test_an_expired_history_lists_the_selection_again():
    source = gmail(thread("t1"), history_id="5000")
    source.add("GET", f"{GMAIL}/history", status=404, json={"error": {"code": 404}})
    run = connect(source)
    result = await run.pull(synced("10"))
    assert [item.external_id for item in result.upserts] == ["t1"]
    assert result.cursor == synced("5000")
    assert any("no longer available" in line for line in run.logs)


async def test_changing_the_selection_lists_it_again():
    source = gmail(thread("t1"))
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": "Label_2"}, json=listing())
    no_history(source)
    result = await connect(source, labels=["syna", "Clients/Acme"]).pull(synced("900"))
    assert [item.external_id for item in result.upserts] == ["t1"]
    assert result.cursor["selection"] == {"labels": ["syna", "Clients/Acme"], "query": ""}


async def test_large_bodies_are_read_separately():
    big = message("m1", text=None)
    big["payload"]["parts"] = [
        {
            "mimeType": "text/plain",
            "filename": "",
            "headers": [],
            "body": {"size": 900000, "attachmentId": "body-1"},
        }
    ]
    source = gmail(thread("t1", big))
    source.add(
        "GET",
        f"{GMAIL}/messages/m1/attachments/body-1",
        json={"size": 9, "data": "TG9uZyBtYWls"},
    )
    no_history(source)
    (item,) = (await connect(source).pull()).upserts
    assert item.body.endswith("Long mail")


async def test_a_huge_conversation_is_truncated():
    source = gmail(thread("t1", message("m1", text="word " * 50_000)))
    no_history(source)
    (item,) = (await connect(source).pull()).upserts
    assert item.metadata["content"] == "truncated"
    assert item.body.endswith("Open it in Gmail to read the rest.]")


async def test_oauth_credentials_work_the_same():
    source = gmail(thread("t1"))
    no_history(source)
    run = ConnectorTester(
        GmailConnector(), source=source, config=OAUTH_CONFIG, secrets=OAUTH_SECRETS
    )
    result = await run.pull()
    assert len(result.upserts) == 1
    run.assert_no_secret_leaked(result)


async def test_a_quota_refusal_mid_sync_keeps_the_progress():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads/t1", json=thread("t1"))
    source.add(
        "GET",
        f"{GMAIL}/threads",
        params={"labelIds": SYNA},
        json=listing("t1", token="p2"),
    )
    source.add(
        "GET",
        f"{GMAIL}/threads",
        params={"labelIds": SYNA, "pageToken": "p2"},
        status=429,
        json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}},
    )
    result = await connect(source).pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert [item.external_id for item in result.upserts] == ["t1"]
    assert result.cursor["walk"] == {"index": 0, "page": "p2"}


QUOTA_REFUSAL = {"error": {"code": 403, "errors": [{"reason": "rateLimitExceeded"}]}}


async def test_a_sync_stores_what_it_read_then_waits_for_the_next_minute():
    answers = [httpx.Response(403, json=QUOTA_REFUSAL) for _ in range(4)]
    answers.append(httpx.Response(200, json=thread("t2")))
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing("t1", "t2"))
    source.add("GET", f"{GMAIL}/threads/t1", json=thread("t1"))
    source.add("GET", f"{GMAIL}/threads/t2", handler=lambda request: answers.pop(0))
    no_history(source)
    run = connect(source)
    result = await run.pull()
    assert [item.external_id for item in result.upserts] == ["t1", "t2"]
    assert run.sleeps == [1.0, 2.0, 4.0, 60.0]
    kinds = [type(event).__name__ for event in result.events]
    assert kinds[:3] == ["ItemUpsert", "Checkpoint", "ItemUpsert"]
    assert result.cursor == synced("1000")


async def test_a_quota_that_does_not_come_back_hands_over_to_the_engine():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing("t1"))
    source.add("GET", f"{GMAIL}/threads/t1", status=403, json=QUOTA_REFUSAL)
    run = connect(source)
    result = await run.pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert run.sleeps.count(60.0) == 3
    assert result.cursor["walk"] == {"index": 0, "page": None}


async def test_a_conversation_gone_while_listing_is_removed():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing("t1"))
    source.add("GET", f"{GMAIL}/threads/t1", params={"format": "full"}, status=404, json={})
    no_history(source)
    result = await connect(source).pull()
    assert result.events[0] == ItemDelete("t1")
