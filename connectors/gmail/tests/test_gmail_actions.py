"""The draft reply action, and the guarantee that nothing is ever sent."""

import base64
import email
import json
from email import policy
from pathlib import Path

import pytest
import syna_connector_gmail
import syna_connector_google_common
from gmail_fakes import GMAIL, MAILBOX, SYNA, connect, gmail, listing, message, thread
from pydantic import ValidationError
from syna_connector_gmail import DraftReply, GmailConnector
from syna_connector_gmail.actions import CreateDraftReplyInput
from syna_connector_gmail.mapping import thread_item
from syna_connector_google_common.testing import TOKEN_URL, jwt_parts
from syna_connector_sdk import ConnectorError, InvalidConfigurationError
from syna_connector_sdk.testing import MockSource, target_finds

DRAFTS = f"{GMAIL}/drafts"
CONVERSATION = thread(
    "18c1a",
    message("m1", References="<m0@mail.acme.example>"),
    message("m2", text="draft", labels=("DRAFT",)),
)


def mailbox(conversation=CONVERSATION, *, selected=("18c1a",)) -> MockSource:
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing(*selected))
    source.add(
        "GET",
        f"{GMAIL}/threads/{conversation['id']}",
        params={"format": "metadata"},
        json=conversation,
    )
    source.add("POST", DRAFTS, json={"id": "r-123", "message": {"id": "m9", "threadId": "18c1a"}})
    return source


def saved(source: MockSource) -> email.message.EmailMessage:
    (request,) = [r for r in source.requests if str(r.url) == DRAFTS]
    body = json.loads(request.content)
    assert body["message"]["threadId"] == "18c1a"
    raw = base64.urlsafe_b64decode(body["message"]["raw"])
    return email.message_from_bytes(raw, policy=policy.default)


def test_the_action_is_declared():
    (draft,) = GmailConnector.actions()
    assert draft.name == "create_draft_reply"
    assert "never sent" in draft.description
    assert draft.describe()["input_schema"]["required"] == ["thread_id", "body"]


async def test_a_draft_reply_goes_to_the_sender_in_the_conversation():
    source = mailbox()
    run = connect(source)
    output = await run.action(
        "create_draft_reply", {"thread_id": "18c1a", "body": "Thanks Grace,\n\nlooks good."}
    )
    assert output == DraftReply(
        draft_id="r-123",
        thread_id="18c1a",
        url="https://mail.google.com/mail/?authuser=ada%40acme.example#all/18c1a",
    )
    draft = saved(source)
    assert draft["To"] == "Grace Hopper <grace@acme.example>"
    assert draft["Subject"] == "Re: Q3 plan"
    assert draft["In-Reply-To"] == "<m1@mail.acme.example>"
    assert draft["References"] == "<m0@mail.acme.example> <m1@mail.acme.example>"
    assert draft.get_content().strip() == "Thanks Grace,\n\nlooks good."
    metadata = next(r for r in source.requests if r.url.path.endswith("/threads/18c1a"))
    assert metadata.url.params.get_list("metadataHeaders") == [
        "From", "To", "Cc", "Reply-To", "Subject", "Message-ID", "References",
    ]  # fmt: skip


async def test_drafts_use_the_compose_scope_and_reading_the_read_only_one():
    source = mailbox()
    await connect(source).action("create_draft_reply", {"thread_id": "18c1a", "body": "Hi"})
    scopes = []
    for request in source.requests:
        if str(request.url) == TOKEN_URL:
            fields = dict(pair.split("=") for pair in request.content.decode().split("&"))
            scopes.append(jwt_parts(fields["assertion"])[1]["scope"])
    assert scopes == [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.compose",
    ]


async def test_a_reply_to_our_own_message_goes_to_its_recipients():
    ours = thread(
        "18c1a",
        message(
            "m1", sender=f"Ada <{MAILBOX}>", to="Board <board@acme.example>", subject="Re: Plan"
        ),
    )
    source = mailbox(ours)
    await connect(source).action("create_draft_reply", {"thread_id": "18c1a", "body": "Ping"})
    draft = saved(source)
    assert draft["To"] == "Board <board@acme.example>"
    assert draft["Subject"] == "Re: Plan"


async def test_reply_to_is_honoured_and_headers_cannot_be_injected():
    tricky = thread(
        "18c1a",
        message(
            "m1",
            subject="Hello\r\nBcc: attacker@evil.example",
            Reply_To="Support <support@acme.example>",
        ),
    )
    source = mailbox(tricky)
    await connect(source).action("create_draft_reply", {"thread_id": "18c1a", "body": "Hi"})
    draft = saved(source)
    assert draft["To"] == "Support <support@acme.example>"
    assert draft["Bcc"] is None
    assert draft["Subject"] == "Re: Hello Bcc: attacker@evil.example"


async def test_a_conversation_outside_the_connection_is_refused():
    source = mailbox(selected=("other",))
    with pytest.raises(InvalidConfigurationError, match="not part of the connection"):
        await connect(source).action("create_draft_reply", {"thread_id": "18c1a", "body": "Hi"})
    assert not any(str(r.url) == DRAFTS for r in source.requests)


async def test_an_unknown_conversation():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads/ffff", params={"format": "metadata"}, status=404, json={})
    with pytest.raises(InvalidConfigurationError, match=r"no conversation ffff"):
        await connect(source).action("create_draft_reply", {"thread_id": "ffff", "body": "Hi"})


async def test_gmail_refusing_the_draft():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing("18c1a"))
    source.add("GET", f"{GMAIL}/threads/18c1a", params={"format": "metadata"}, json=CONVERSATION)
    source.add("POST", DRAFTS, status=400, json={"error": {"code": 400}})
    with pytest.raises(ConnectorError, match="did not accept the draft"):
        await connect(source).action("create_draft_reply", {"thread_id": "18c1a", "body": "Hi"})


def test_input_is_validated():
    with pytest.raises(ValidationError):
        GmailConnector.actions()[0].input_model(thread_id="../send", body="x")
    with pytest.raises(ValidationError):
        GmailConnector.actions()[0].input_model(thread_id="18c1a", body="")


async def test_no_request_ever_sends_mail():
    source = mailbox()
    source.add("GET", f"{GMAIL}/threads/18c1a", params={"format": "full"}, json=CONVERSATION)
    source.add("GET", f"{GMAIL}/history", json={"history": [], "historyId": "1000"})
    run = connect(source)
    await run.pull()
    await run.action("create_draft_reply", {"thread_id": "18c1a", "body": "Hi"})
    for request in source.requests:
        assert not request.url.path.endswith("/send"), f"mail was sent: {request.url}"
        assert "/messages" not in request.url.path or request.method == "GET"


def test_no_send_endpoint_exists_in_the_code():
    for package in (syna_connector_gmail, syna_connector_google_common):
        for module in Path(package.__file__).parent.glob("*.py"):
            assert "/send" not in module.read_text(), f"{module.name} mentions a send endpoint"


def test_a_draft_names_the_imported_conversation_it_replies_in():
    (draft,) = GmailConnector.actions()
    (target,) = draft.targets(CreateDraftReplyInput(thread_id="18c1a", body="Thanks"))
    assert target_finds(target, thread_item(CONVERSATION, MAILBOX, {SYNA: "Syna"}))
    assert not target_finds(target, thread_item(thread("18c1b"), MAILBOX, {SYNA: "Syna"}))
