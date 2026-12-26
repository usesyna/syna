"""What large databases rest on: rows that know their database, one count for all the pages
of a query, and an access read once for the statement."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages import mirror


async def test_more_rows_than_a_statement_takes_parameters(db: AsyncSession) -> None:
    await mirror.mark_for_sync(db, [uuid.uuid4() for _ in range(70_000)])
