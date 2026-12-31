"""The ids of what is brought in, worked out from where it comes from."""

import uuid

# Everything brought in gets an id of its own from here.
_IDS = uuid.UUID("0d9f5b0a-3c52-4d5a-8a53-6f1e2c7b9d41")


def object_id(workspace_id: uuid.UUID, site: str, kind: str, source_id: str) -> uuid.UUID:
    """The id here of an element of a site: the same each time it is imported."""
    return uuid.uuid5(_IDS, f"{workspace_id}/{site}/{kind}/{source_id}")
