"""Who created each sample workspace, how, and how far its creation is."""

import enum
import uuid
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum


class SampleOrigin(enum.StrEnum):
    # Offered to a person in the web app.
    ONBOARDING = "onboarding"
    # Created by `syna demo seed` for local evaluation.
    DEMO = "demo"


class SampleState(enum.StrEnum):
    # The content is being added, by the worker for a sample created from the web app.
    CREATING = "creating"
    READY = "ready"
    # Stopped before the end: the workspace can be removed and created again.
    FAILED = "failed"


class SampleWorkspace(Base):
    """A workspace created with sample content. One per person at a time.

    ``steps_done`` out of ``steps_total`` is the progress shown while it is created.
    ``parts`` names what the newer parts of the sample added (``channel:launch``,
    ``database:launch-tasks``) and the id of each, so that a top-up of the workspace
    (``syna sample top-up``) adds every part once, even when a person renamed or
    removed it since.
    """

    __tablename__ = "sample_workspaces"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), unique=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    origin: Mapped[SampleOrigin] = mapped_column(string_enum(SampleOrigin, "origin"))
    language: Mapped[str] = mapped_column(String(8))
    state: Mapped[SampleState] = mapped_column(
        string_enum(SampleState, "state"), server_default=SampleState.CREATING.value
    )
    steps_done: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    steps_total: Mapped[int] = mapped_column(Integer)
    parts: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
