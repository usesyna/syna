"""Keyset pages and revisions for the shell's permission-scoped feeds."""

from pydantic import BaseModel, ValidationError
from sqlalchemy import Text, cast, func, select, true

from syna import crypto
from syna.errors import ApiError


class FeedCursor(BaseModel):
    def encode(self) -> str:
        return crypto.encrypt(self.model_dump_json())

    @classmethod
    def decode(cls, token: str):
        try:
            return cls.model_validate_json(crypto.decrypt(token))
        except (crypto.DecryptionError, ValidationError):
            raise ApiError(422, "feed.cursor", "Invalid feed cursor") from None


async def feed_page(session, entries, order_by, *, limit, after=None, offset=0):
    """Read the revision and page positions in one statement and one snapshot."""
    stmt = select(entries).order_by(*order_by(entries.c)).limit(limit + 1).offset(offset)
    if after is not None:
        stmt = stmt.where(after)
    page = stmt.subquery()
    # An order-independent aggregate keeps the revision's memory and result size fixed.
    # Hash only entries in the filtered, readable feed, including those beyond this page.
    row_hash = func.hashtextextended(cast(func.row(*entries.c), Text), 0)
    revision = select(
        func.md5(cast(func.row(func.count(), func.bit_xor(row_hash)), Text)).label("revision")
    ).subquery()
    rows = (
        await session.execute(
            select(page, revision.c.revision)
            .select_from(revision.outerjoin(page, true()))
            .order_by(*order_by(page.c))
        )
    ).all()
    return [row for row in rows if row.id is not None], rows[0].revision
