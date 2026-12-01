import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from syna.memory.models import MemoryKind


class PrepSource(BaseModel):
    """An item the caller can read, cited by an entry of the prep."""

    item_id: uuid.UUID
    kind: MemoryKind
    title: str | None
    page_id: uuid.UUID | None = Field(description="Set when the item mirrors a page: open it.")
    source_type: str
    item_type: str
    occurred_at: datetime
    snippet: str | None = Field(description="The passage that matched, as plain text.")


class PrepAttendee(BaseModel):
    name: str | None
    email: str | None
    user_id: uuid.UUID | None = Field(
        description="The member of the workspace with this email, when there is one and the "
        "caller is a member too: a guest is told names and addresses only."
    )
    response: str | None = Field(
        description="What they answered: `accepted`, `tentative`, `declined` or `needsAction`."
    )
    organizer: bool
    facts: list[PrepSource] = Field(description="Facts the caller can read about them.")


class PrepAction(BaseModel):
    text: str
    owner_name: str | None = Field(description="Who the meeting gave it to, as it was written.")
    meeting: PrepSource = Field(description="The meeting it was written in.")


class PrepLink(BaseModel):
    url: str
    label: str


class MeetingPrep(BaseModel):
    """What the memory knows before a meeting, for the caller."""

    start: str | None = Field(
        description="When it starts, in UTC (`2026-12-02T09:00:00Z`), or its day when all-day."
    )
    end: str | None
    all_day: bool
    location: str | None
    conference: str | None = Field(description="The link of the video call, if any.")
    links: list[PrepLink]
    attendees: list[PrepAttendee] = Field(
        description="Everyone invited but the caller and rooms, in the order of the invitation."
    )
    facts: list[PrepSource] = Field(description="Facts about the topic of the meeting.")
    related: list[PrepSource] = Field(description="Items and pages about the topic.")
    previous_meetings: list[PrepSource] = Field(
        description="Meetings with some of the same people, the most recent first."
    )
    open_actions: list[PrepAction] = Field(
        description="Action items of those meetings still open, given to one of the attendees."
    )
