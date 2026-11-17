"""The draft reply action: its input, its output, and the message it saves.

The connector only ever saves drafts. Nothing here or in the connector sends mail: a person
reviews the draft and sends it from Gmail.
"""

import base64
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr

from pydantic import BaseModel, Field
from syna_connector_sdk import Target

from .mapping import headers


class CreateDraftReplyInput(BaseModel):
    thread_id: str = Field(
        pattern=r"^[A-Za-z0-9]{1,64}$",
        description="Identifier of the conversation in Gmail: the external id of its item.",
    )
    body: str = Field(
        min_length=1,
        max_length=100_000,
        description=(
            "Plain text of the reply. It is saved as a draft in the conversation, never sent: "
            "the owner of the mailbox reviews and sends it from Gmail."
        ),
    )


class DraftReply(BaseModel):
    draft_id: str
    thread_id: str
    url: str = Field(description="Address of the conversation in Gmail, where the draft waits.")


def reply_message(original: dict, mailbox: str, body: str) -> EmailMessage:
    """A reply to ``original`` (a message read with its headers), addressed like Gmail does.

    It goes to the sender (or the Reply-To address); when the mailbox wrote the last message
    itself, it goes to the recipients of that message instead.
    """
    head = headers(original.get("payload") or {})
    _, sender = parseaddr(head.get("from", ""))
    if sender.casefold() == mailbox.casefold():
        recipients = head.get("to", "")
    else:
        recipients = head.get("reply-to") or head.get("from", "")
    subject = head.get("subject", "").strip()
    if not subject.casefold().startswith("re:"):
        subject = f"Re: {subject}".strip()

    message = EmailMessage()
    message["To"] = ", ".join(
        _clean(f"{name} <{address}>" if name else address)
        for name, address in getaddresses([recipients])
        if address
    )
    message["Subject"] = _clean(subject)
    reference = _clean(head.get("message-id", ""))
    if reference:
        message["In-Reply-To"] = reference
        message["References"] = " ".join(
            part for part in (_clean(head.get("references", "")), reference) if part
        )
    message.set_content(body)
    return message


def encode(message: EmailMessage) -> str:
    """The message as the base64url ``raw`` field Gmail expects."""
    return base64.urlsafe_b64encode(message.as_bytes()).decode()


def _clean(value: str) -> str:
    """A header value from the source on one line, so it cannot add headers of its own."""
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


def replied(input: CreateDraftReplyInput) -> Target:
    """The conversation a draft replies in, as the connection imported it."""
    return Target(external_id=input.thread_id)
