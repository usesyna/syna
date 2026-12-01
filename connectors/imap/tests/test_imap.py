"""The connector's public operations against a real IMAP server."""

from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest
from syna_connector_imap import connector


def mail(key: str, parent: str = "", *, html: bool = False) -> EmailMessage:
    message = EmailMessage()
    message["Message-ID"] = f"<{key}@example.org>"
    message["Subject"] = "Review"
    message["From"] = "Ada <ada@example.org>"
    message["To"] = "Sam <sam@example.org>"
    message["Cc"] = "Jo <jo@example.org>"
    message["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
    if parent:
        message["In-Reply-To"] = f"<{parent}@example.org>"
    message.set_content(
        "<p>A <b>decision</b></p>" if html else f"Notes for {key}\n\n> earlier reply",
        subtype="html" if html else "plain",
    )
    return message


async def test_setup(mailbox):
    run = mailbox.tester(mailbox_label="Work")
    assert "Work" in (await run.check()).message
    assert (await run.check()).ok
    for name in ("Trash", "Junk", "Spam", "Drafts"):
        mailbox.client.create(name)
    resources = {r.name for r in await run.discover()}
    assert {"INBOX", mailbox.folder, mailbox.other} <= resources
    assert resources.isdisjoint({"Trash", "Junk", "Spam", "Drafts"})
    for name in ("Missing-folder", "Trash"):
        failed = await mailbox.tester(folders=[name]).check()
        assert not failed.ok
        assert failed.fix
    run.secrets["password"] = "wrong-password"
    failed = await run.check()
    assert not failed.ok
    assert "login" in failed.message
    assert failed.fix
    run.assert_no_secret_leaked(failed)


async def test_pull_and_replies(mailbox, monkeypatch):
    monkeypatch.setattr(connector, "BATCH_SIZE", 1)
    fetches = []
    fetch = connector._fetch

    def record(client, uid, query):
        fetches.append(query)
        return fetch(client, uid, query)

    monkeypatch.setattr(connector, "_fetch", record)
    root = mail("root")
    root.add_attachment(
        b"private file contents", maintype="application", subtype="pdf", filename="plan.pdf"
    )
    root.add_attachment(
        b"logo bytes", maintype="image", subtype="png", filename="logo.png", disposition="inline"
    )
    mailbox.append(root)
    mailbox.append(mail("reply", "root"), mailbox.other)
    mailbox.append(mail("html", html=True))
    mailbox.append(mail("unsent"), flags=r"(\Draft)")
    run = mailbox.tester()
    assert (await run.estimate()).items == 3
    result = await run.pull()
    assert set(fetches) == {
        "INTERNALDATE BODY.PEEK[HEADER]",
        "BODYSTRUCTURE",
        f"BODY.PEEK[1]<0.{connector.MAX_PART_BYTES + 1}>",
        "BODY.PEEK[1.MIME]",
        "BODY.PEEK[2.MIME]",
        "BODY.PEEK[3.MIME]",
    }
    assert len(result.checkpoints) >= 2
    assert len(result.upserts) == 2
    items = {i.external_id: i for i in result.upserts}
    thread = items["<root@example.org>"]
    assert thread.type == "email"
    assert thread.body_format == "text"
    assert thread.author.external_id == "ada@example.org"
    assert thread.labels == tuple(sorted((mailbox.folder, mailbox.other)))
    assert thread.metadata == {
        "folder": mailbox.folder,
        "mailbox": "test@127.0.0.1",
        "sender": "ada@example.org",
        "participants": ["Ada <ada@example.org>", "Sam <sam@example.org>", "Jo <jo@example.org>"],
        "messages": 2,
        "attachments": ["plan.pdf"],
        "content": "full",
    }
    assert "Attachments: plan.pdf" in thread.body
    assert "Notes for reply" in thread.body
    assert "earlier reply" not in thread.body
    assert "private file contents" not in thread.body
    assert "logo" not in thread.body
    assert "A decision" in items["<html@example.org>"].body
    for folder in (mailbox.folder, mailbox.other):
        mailbox.client.select(folder, readonly=True)
        assert mailbox.client.uid("SEARCH", None, "SEEN") == ("OK", [b""])
    assert not (await run.pull(result.cursor)).upserts
    mailbox.append(mail("unrelated"))
    incremental = await run.pull(result.cursor)
    assert [i.external_id for i in incremental.upserts] == ["<unrelated@example.org>"]
    mailbox.append(mail("late", "reply"), mailbox.other)
    update = await run.pull(incremental.cursor)
    (updated,) = update.upserts
    assert updated.external_id == thread.external_id
    assert updated.metadata["messages"] == 3
    assert all(f"Notes for {key}" in updated.body for key in ("root", "reply", "late"))
    run.assert_no_secret_leaked(result, incremental, update)
    # A reset in one folder does not replay independent mail in the other.
    reset = {**update.cursor, mailbox.other: {"uidvalidity": -1, "last_uid": 9999}}
    replayed = await run.pull(reset)
    assert replayed.upserts == [updated]
    assert replayed.cursor == update.cursor


async def test_age_limit_and_checkpoint_resume(mailbox, monkeypatch):
    monkeypatch.setattr(connector, "BATCH_SIZE", 1)
    earlier = datetime.now(UTC) - timedelta(days=30)
    mailbox.append(mail("old"), received=earlier)
    mailbox.append(mail("current"))
    mailbox.append(mail("old-high-uid"), received=earlier)
    mailbox.append(mail("another"))
    mailbox.append(mail("old-other-folder"), mailbox.other, received=earlier)
    run = mailbox.tester(max_age_days=7)
    first = await run.pull()
    assert [i.external_id for i in first.upserts] == [
        "<current@example.org>",
        "<another@example.org>",
    ]
    assert (await run.estimate()).items == 2
    resumed = await run.pull(first.checkpoints[0])
    assert [i.external_id for i in resumed.upserts] == ["<another@example.org>"]
    assert resumed.cursor == first.cursor
    mailbox.append(mail("backdated"), received=earlier)
    (new,) = (await run.pull(first.cursor)).upserts
    assert new.external_id == "<backdated@example.org>"


@pytest.mark.parametrize("security", ["ssl", "starttls"])
async def test_tls_failure(mailbox, security):
    failed = await mailbox.tester(security=security).check()
    assert not failed.ok
    assert failed.fix


@pytest.mark.parametrize("limit", [25, 0])
async def test_siblings_linked_by_absent_parent_and_copies(mailbox, monkeypatch, limit):
    # With no header searches allowed, the folder headers are indexed instead.
    monkeypatch.setattr(connector, "SEARCH_LIMIT", limit)
    one = mail("first")
    one["References"] = "<absent@example.org>"
    two = mail("second", "absent")
    mailbox.append(one)
    mailbox.append(one, mailbox.other)
    mailbox.append(two, mailbox.other)
    run = mailbox.tester()
    first = await run.pull()
    (thread,) = first.upserts
    assert thread.external_id == "<absent@example.org>"
    assert thread.metadata["messages"] == 2

    mailbox.append(mail("absent"))
    (updated,) = (await run.pull(first.cursor)).upserts
    assert updated.external_id == thread.external_id
    assert updated.metadata["messages"] == 3


async def test_non_ascii_credentials_are_not_reported_as_wrong(mailbox):
    run = mailbox.tester()
    run.secrets["password"] = "pässword"
    failed = await run.check()
    assert not failed.ok
    assert "ASCII" in failed.message
    run.assert_no_secret_leaked(failed)


async def test_large_part_is_read_up_to_the_cap(mailbox, monkeypatch):
    monkeypatch.setattr(connector, "MAX_PART_BYTES", 200)
    big = mail("big")
    big.set_content("x" * 5000)
    mailbox.append(big)
    mailbox.append(mail("small"))
    result = await mailbox.tester().pull()
    items = {i.external_id: i for i in result.upserts}
    assert items["<big@example.org>"].metadata["content"] == "truncated"
    assert 100 < items["<big@example.org>"].body.count("x") <= 200
    assert items["<small@example.org>"].metadata["content"] == "full"


async def test_long_thread_stops_at_the_message_cap(mailbox, monkeypatch):
    monkeypatch.setattr(connector, "MAX_THREAD_MESSAGES", 3)
    mailbox.append(mail("m0"))
    for number in range(1, 6):
        mailbox.append(mail(f"m{number}", f"m{number - 1}"))
    result = await mailbox.tester().pull()
    thread = result.upserts[0]
    assert thread.metadata["messages"] == 3
    assert thread.metadata["content"] == "truncated"


async def test_capped_thread_tail_is_not_replayed_as_another_item(mailbox, monkeypatch):
    monkeypatch.setattr(connector, "MAX_THREAD_MESSAGES", 3)
    mailbox.append(mail("m0"))
    for number in range(1, 8):
        mailbox.append(mail(f"m{number}", f"m{number - 1}"))
    result = await mailbox.tester().pull()
    (thread,) = result.upserts
    assert thread.external_id == "<m0@example.org>"
    assert thread.metadata["messages"] == 3
