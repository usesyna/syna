"""Blob storage and attachments.

Files live in a blob store behind :class:`syna.storage.backend.BlobStorage`
(the local filesystem under ``SYNA_STORAGE_DIR`` by default); their metadata is
a row of ``attachments`` that belongs to a project and carries a
confidentiality level, like any content.

Public API
----------
* :func:`syna.storage.backend.get_storage`: the blob store, with ``write(key,
  chunks)``, ``open(key)`` (async iterator of chunks, raises ``BlobNotFound``),
  ``delete(key)``, ``list_keys()`` (every stored key, for backups) and ``disk_usage()``.
* :mod:`syna.storage.service`: ``create_attachment`` (streams an upload into the
  store with the size limit, checks the level against the caller's clearance),
  ``get_visible`` / ``list_visible`` (through the access scope), ``trash``,
  ``usage``, and ``purge_attachments`` for a domain that deletes the attachments
  it owns. Trashed attachments are purged after ``SYNA_TRASH_RETENTION_DAYS`` by
  the ``storage.purge_trash`` job, and those of deleted owners at once by the
  ``storage.purge`` job: both delete the blob first, then the row, so a blob the
  store fails to delete keeps its row for the next run.
* ``service.create_owned_attachment``: a file that belongs to an object of
  another domain (a message of a conversation) rather than to a project. It
  has no project and no level, so it is out of reach of the access scope and
  of the attachment endpoints: the owning domain authorizes every read,
  serves the file with :func:`syna.storage.download.content_response` and
  deletes it with ``purge_attachments``.

Uploads are limited to ``SYNA_UPLOAD_MAX_MB``. File names are sanitized for
display and never used as paths: storage keys are generated.
"""

CAPABILITIES = ("attachments",)
