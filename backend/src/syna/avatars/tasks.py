"""Deleting a photo that was replaced or removed, after the change is committed."""

from syna import jobs
from syna.avatars.service import FOLDER
from syna.storage.backend import get_storage


@jobs.task("avatars.delete")
async def delete(key: str) -> None:
    if key.startswith(f"{FOLDER}/"):
        await get_storage().delete(key)
