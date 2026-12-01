"""Which row an action item of a meeting became."""

import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class MeetingActionRow(Base):
    """One approved action item: the item of the meeting and the row created from it.

    The fingerprint names the action item inside the text of its meeting (see
    :mod:`syna.meeting_actions.parsing`), so a meeting read again keeps its links.
    The link goes with the meeting or the row when either is deleted for good: a row in the
    trash keeps it, so an action item created again after a trash has two links, and the
    first row, if restored, is still the one the meeting shows.
    """

    __tablename__ = "meeting_action_rows"

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), index=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64))
    row_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
