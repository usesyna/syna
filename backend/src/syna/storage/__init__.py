"""Blob storage and attachments.

Files live in a blob store behind :class:`syna.storage.backend.BlobStorage`
(the local filesystem under ``SYNA_STORAGE_DIR`` by default); their metadata is
a row of ``attachments`` that belongs to a project and carries a
confidentiality level, like any content.

Public API
----------
* :func:`syna.storage.backend.get_storage`: the blob store, with ``write(key,
  chunks)``, ``open(key)`` (async iterator of chunks, raises ``BlobNotFound``),
  ``delete(key)`` and ``disk_usage()``.
* :mod:`syna.storage.service`: ``create_attachment`` (streams an upload into the
  store with the size limit, checks the level against the caller's clearance),
  ``get_visible`` / ``list_visible`` (through the access scope), ``trash``,
  ``usage``. Trashed attachments are purged after 30 days by the
  ``storage.purge_trash`` job.
* ``service.create_owned_attachment``: a file that belongs to an object of
  another domain (a message of a conversation) rather than to a project. It
  has no project and no level, so it is out of reach of the access scope and
  of the attachment endpoints: the owning domain authorizes every read and
  serves the file with :func:`syna.storage.download.content_response`.

Uploads are limited to ``SYNA_UPLOAD_MAX_MB``. File names are sanitized for
display and never used as paths: storage keys are generated.
"""

CAPABILITIES = ("attachments",)
