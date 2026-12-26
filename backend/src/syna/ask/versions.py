"""Which version of each source an answer was written from.

What a source says and its date belong together. They are taken when the model is given them,
and saved with the words quoted: a source that changes later never lends its new date to its old
words, and a disagreement is kept only between the versions that were read.
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Self

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.contradictions.service import text_revision
from syna.memory import dating
from syna.memory.models import MemoryItem


@dataclass(frozen=True, slots=True)
class Version:
    #: Of its title and text; None when the words given are not those of the text there was.
    revision: str | None
    dated_at: datetime | None
    from_scan: bool = False

    def dump(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "dated_at": self.dated_at.isoformat() if self.dated_at else None,
            "from_scan": self.from_scan,
        }

    @classmethod
    def load(cls, saved: Mapping[str, Any]) -> Self:
        at = saved["dated_at"]
        return cls(
            saved["revision"], datetime.fromisoformat(at) if at else None, saved["from_scan"]
        )


async def read(
    session: AsyncSession, given: Mapping[uuid.UUID, Collection[str]]
) -> dict[uuid.UUID, Version]:
    """The version of each memory item now. ``given``: the passages of it found by the search,
    which may be older than its text; none when a tool read the item itself."""
    if not given:
        return {}
    dates = await dating.dates(session, given.keys())
    rows = await session.execute(
        select(MemoryItem.id, MemoryItem.body, text_revision()).where(MemoryItem.id.in_(given))
    )
    found = {}
    for item_id, body, revision in rows:
        text = _plain(body or "") if given[item_id] else ""
        same = all(_plain(passage) in text for passage in given[item_id])
        known = dates[item_id]
        found[item_id] = (
            Version(revision, known.latest, known.from_scan)
            if same
            else Version(None, None, known.from_scan)
        )
    return found


async def revisions(session: AsyncSession, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The revision of each memory item now."""
    if not ids:
        return {}
    rows = await session.execute(
        select(MemoryItem.id, text_revision()).where(MemoryItem.id.in_(ids))
    )
    return dict(rows.tuples().all())


def _plain(text: str) -> str:
    return " ".join(text.split())
