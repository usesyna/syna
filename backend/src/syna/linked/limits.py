"""How many things happen at the same time, for whoever they are for."""

import asyncio
from collections.abc import AsyncIterator, Hashable
from contextlib import asynccontextmanager
from weakref import WeakValueDictionary


class Slots:
    """At most ``limit`` at a time for each owner; the next ones wait their turn."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        # Kept while somebody holds or waits for one.
        self._of: WeakValueDictionary[Hashable, asyncio.Semaphore] = WeakValueDictionary()

    @asynccontextmanager
    async def one(self, owner: Hashable = None) -> AsyncIterator[None]:
        slots = self._of.get(owner)
        if slots is None:
            slots = self._of[owner] = asyncio.Semaphore(self.limit)
        async with slots:
            yield
