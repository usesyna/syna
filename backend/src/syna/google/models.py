"""The Google account a person connected."""

import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class GoogleAccount(UpdatedAtMixin, Base):
    """One per person: connecting another Google account replaces it.

    ``refresh_token`` is encrypted with ``syna.crypto`` and never leaves the server.
    """

    __tablename__ = "google_accounts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    # The Google account: its stable id and the address it showed when connected.
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(320))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    refresh_token: Mapped[str] = mapped_column(Text)
