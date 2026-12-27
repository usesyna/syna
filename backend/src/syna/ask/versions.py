"""Which version of each source an answer was written from.

What a source says and its date belong together. They are taken when the model is given them,
and saved with the words quoted: a source that changes later never lends its new date to its old
words, and a disagreement is kept only between the versions that were read.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Self

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.contradictions.service import text_revision
from syna.memory import access, dating, derivations
from syna.memory.models import MemoryItem
from syna.permissions import Principal


@dataclass(frozen=True, slots=True)
class Version:
    #: Of its title and text; "" when the words given are of a text that is no longer there,
    #: None when it is not known of which they are.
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
    session: AsyncSession,
    given: Mapping[uuid.UUID, Collection[str]],
    readers: Sequence[Principal] = (),
) -> dict[uuid.UUID, Version]:
    """The version of each memory item now. ``given``: the passages of it ``readers`` found,
    which may be older than its text, or be of a summary of it, which counts for the text it
    was written from; none when a tool read the item in this very snapshot."""
    if not given:
        return {}
    dates = await dating.dates(session, given.keys())
    rows = await session.execute(
        select(
            MemoryItem.id,
            MemoryItem.kind,
            MemoryItem.source_type,
            MemoryItem.external_id,
            MemoryItem.body,
            MemoryItem.summary,
            MemoryItem.summary_of,
            MemoryItem.content_hash,
            text_revision().label("revision"),
        ).where(MemoryItem.id.in_(given))
    )
    rows = rows.all()
    altered = [
        row
        for row in rows
        if any(_plain(passage) not in _plain(row.body or "") for passage in given[row.id])
    ]
    own = await access.texts_for(session, readers, altered) if readers and altered else {}
    # The mirror of a page may not say yet what the page a tool read says.
    contents = await derivations.contents(session, [id_ for id_ in given if not given[id_]])
    behind = {item_id for item_id, (_, unmirrored) in contents.items() if unmirrored}
    found = {}
    for row in rows:
        item_id = row.id
        of = None if item_id in behind else row.revision
        for passage in map(_plain, given[item_id]):
            if passage in _plain(row.body or "") or passage in _plain(own.get(item_id) or ""):
                continue
            if passage not in _plain(row.summary or "") or row.summary_of not in (
                None,
                row.content_hash,
            ):
                of = ""
                break
            if row.summary_of is None:
                of = None
        known = dates[item_id]
        found[item_id] = Version(of, known.latest if of else None, known.from_scan)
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
