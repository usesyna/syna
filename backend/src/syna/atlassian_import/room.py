"""Whether what a backup brings in fits on the disk of the storage.

A ZIP says how large its files are, and a small one may say a lot. Files that do not fit would
stop the import half way with the disk full, for everybody: often the database is on that disk too.
"""

from syna.atlassian_import.archive import KEPT_FREE, no_room
from syna.storage.backend import get_storage


async def require_room(size: int = 0) -> None:
    """:class:`ArchiveRejected`, ``atlassian_import.no_room``, when ``size`` bytes more would
    leave less than :data:`KEPT_FREE` on the disk of the storage. Without a size: when there is
    less already. A storage that is not a disk of this machine has always room."""
    usage = await get_storage().disk_usage()
    if usage is not None and usage.free_bytes < size + KEPT_FREE:
        raise no_room(size, usage.free_bytes)
