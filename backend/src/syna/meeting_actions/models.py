"""Which row an action item of a meeting became."""

import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class MeetingActionRow(Base):
    """One approved action item: the item of the meeting and the row created from it.

    The fingerprint names the action item inside the text of its meeting (see
    :mod:`syna.meeting_actions.parsing`), so a meeting read again keeps its links.
    The link goes with the meeting or the row when either is deleted for good. A row in the
    trash keeps it: the action item stays created, so a restore never leaves two rows.
    """

    __tablename__ = "meeting_action_rows"

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), index=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64))
    # Whom the action was given to, folded, when it was approved: of identical actions, the
    # one given to that person keeps this link when the meeting is read again in another order.
    owner: Mapped[str | None] = mapped_column(Text)
    row_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
