"""Inputs and outputs of the write-back actions."""

from datetime import UTC, datetime

from pydantic import BaseModel, Field
from syna_connector_sdk import Target


class PostMessageInput(BaseModel):
    channel: str = Field(
        min_length=1,
        description=(
            "A channel of the connection: its id (such as C0123456789) or its name (#general)."
        ),
    )
    text: str = Field(
        min_length=1,
        max_length=4000,
        description=(
            "The message, as plain text. Web addresses become links; mentions and broadcasts "
            "such as @channel are not triggered."
        ),
    )
    thread_ts: str | None = Field(
        default=None,
        pattern=r"^\d+\.\d+$",
        description=(
            "To reply in a thread, the timestamp of its first message, such as 1772323200.000100."
        ),
    )


class PostedMessage(BaseModel):
    channel: str = Field(description="Id of the channel.")
    ts: str = Field(description="Timestamp that identifies the message in the channel.")
    url: str = Field(description="Address of the message in Slack.")


def plain_text(text: str) -> str:
    """Escape what Slack reads as markup, so the text appears as written."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def replied(input: PostMessageInput) -> list[Target] | None:
    """The message a reply goes under, as the connection imported it; None for a new message.

    It is in its thread once it has replies, otherwise in the item of its day. The channel
    may be given by id or by name.
    """
    if input.thread_ts is None:
        return None
    channel = input.channel.strip()
    day = datetime.fromtimestamp(float(input.thread_ts), UTC).date().isoformat()
    places = [{"channel_id": channel.upper()}, {"channel": channel.removeprefix("#")}]
    return [
        Target(metadata={**place, **found})
        for place in places
        for found in ({"thread_ts": input.thread_ts}, {"kind": "day", "date": day})
    ]
