"""The usage ledger and the encrypted API keys of workspace model slots."""

import uuid
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class LlmUsage(Base):
    """One row per model call: what it cost and for what."""

    __tablename__ = "llm_usage"
    __table_args__ = (
        CheckConstraint(
            "operation IN ('completion', 'embedding', 'tool', 'transcription')", name="operation"
        ),
        Index(None, "workspace_id", "created_at"),
        Index(None, "created_at"),
    )

    # Null for calls made for the instance itself (the operator's test button).
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    feature: Mapped[str] = mapped_column(String(64))
    operation: Mapped[str] = mapped_column(String(16))
    slot: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128))
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    # Estimated in US dollars; null when the price of the model is unknown.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))


class LlmApiKey(UpdatedAtMixin, Base):
    """The API key of a model slot configured for a workspace, encrypted with ``syna.crypto``."""

    __tablename__ = "llm_api_keys"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slot"),
        CheckConstraint("slot IN ('chat', 'fast', 'embedding')", name="slot"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    slot: Mapped[str] = mapped_column(String(16))
    ciphertext: Mapped[str] = mapped_column(Text)
