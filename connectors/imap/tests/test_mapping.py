"""Pure mapping, thread identity, text and MIME section selection."""

from datetime import UTC, datetime
from email import policy
from email.parser import BytesHeaderParser

import pytest
from syna_connector_imap import ImapConfig
from syna_connector_imap.mapping import MAX_CHARS, Mail, thread_item
from syna_connector_imap.mime import parts
from syna_connector_imap.text import html_to_text, trim_reply
from syna_connector_imap.wire import values

CONFIG = ImapConfig(username="test", host="mail.example.org")


def message(headers: str, text: str, folder: str = "INBOX") -> Mail:
    head = BytesHeaderParser(policy=policy.default).parsebytes(headers.encode())
    return Mail(head, folder, text, [], datetime(2026, 12, 1, tzinfo=UTC))


def test_root_id_order_and_duplicate_copies():
    root = message(
        "Message-ID: <root@example.org>\nFrom: Alice <alice@example.org>\n"
        "Date: Mon, 30 Nov 2026 10:00:00 +0100\nSubject: Report",
        "Original",
    )
    duplicate = Mail(root.headers, "Work", root.text, [], root.received)
    reply = message(
        "Message-ID: <child@example.org>\nReferences: <root@example.org>\n"
        "From: Bob <bob@example.org>",
        "Reply",
        "Work",
    )
    item = thread_item([reply, duplicate, root], CONFIG)
    assert item.external_id == "<root@example.org>"
    assert item.metadata["messages"] == 2
    assert item.metadata["sender"] == "alice@example.org"
    assert item.metadata["folder"] == "INBOX"
    assert item.labels == ("INBOX", "Work")
    assert item.title == "Report"
    assert item.created_at == datetime(2026, 11, 30, 9, tzinfo=UTC)
    assert item.updated_at == reply.received
    assert item.body.index("Original") < item.body.index("Reply")


def test_stable_ids_without_message_id_or_local_root():
    first = message("", "One")
    second = message("", "Two")
    item = thread_item([first], CONFIG)
    assert item.title == "(no subject)"
    assert item.external_id == thread_item([first], CONFIG).external_id
    assert item.external_id != thread_item([second], CONFIG).external_id
    long_id = "<" + "x" * 250 + "@example.org>"
    remote_root = thread_item([message(f"References: {long_id}", "Reply")], CONFIG)
    assert remote_root.external_id.startswith("imap:")
    assert (
        remote_root.external_id
        == thread_item([message(f"Message-ID: {long_id}", "Orig")], CONFIG).external_id
    )


def test_truncated_body():
    item = thread_item([message("", "a" * MAX_CHARS)], CONFIG)
    assert len(item.body) <= MAX_CHARS
    assert "Truncated" in item.body
    assert item.metadata["content"] == "truncated"


def test_html_and_quote_trimming():
    assert (
        html_to_text(
            '<p>Hello&nbsp;Sam</p><script>hidden</script><div class="gmail_quote">old</div>'
        )
        == "Hello Sam"
    )
    assert trim_reply("Thanks\n\nOn Monday, Alice wrote:\n> original") == "Thanks"
    assert trim_reply("> a question\nAn inline answer") == "> a question\nAn inline answer"
    assert trim_reply("> only quoted text") == "> only quoted text"


@pytest.mark.parametrize("filename", ["résumé.pdf", "notes (final).txt"])
def test_mime_section_paths_and_encoded_filename(filename):
    from urllib.parse import quote

    # Optional BODYSTRUCTURE disposition fields can be missing. Trust the part headers.
    tree = values(
        [
            b'(("TEXT" "PLAIN" NIL NIL NIL "7BIT" 4 1)'
            b'("TEXT" "PLAIN" NIL NIL NIL "7BIT" 8 1) "MIXED")'
        ]
    )[0]
    multipart = message("Content-Type: multipart/mixed", "").headers
    headers = {
        "1": message(
            "Content-Type: text/plain; charset=iso-8859-1\n"
            "Content-Transfer-Encoding: quoted-printable",
            "",
        ).headers,
        "2": message(
            f"Content-Disposition: attachment; filename*=utf-8''{quote(filename)}", ""
        ).headers,
    }
    content, attachment = parts(tree, multipart, headers.__getitem__)
    assert (content.section, content.decode(b"caf=E9")) == ("1", "café")
    assert (attachment.section, attachment.headers.get_filename()) == ("2", filename)


def test_root_stays_when_a_later_sibling_brings_a_lower_absent_ancestor():
    first = message(
        "Message-ID: <first@example.org>\nReferences: <zulu@example.org>\n"
        "Date: Mon, 30 Nov 2026 10:00:00 +0000",
        "One",
    )
    later = message(
        "Message-ID: <later@example.org>\nReferences: <alpha@example.org> <first@example.org>\n"
        "Date: Mon, 30 Nov 2026 11:00:00 +0000",
        "Two",
    )
    assert thread_item([first], CONFIG).external_id == "<zulu@example.org>"
    assert thread_item([first, later], CONFIG).external_id == "<zulu@example.org>"
