"""Files in memory: uploads whose text is extracted in the background.

An uploaded file becomes a memory item (``kind=source``, ``item_type=file``,
``source_type=upload``) linked to the attachment that holds the original
(``memory_files``). The item has the project and level the uploader chose
within their clearance; the attachment follows the item: its level when the
item's level changes, the trash and the restore, and it is deleted with its
blob when the item is purged. Downloading goes through the attachments
endpoint, which checks the access at the item's current level.

Text extraction runs in the ``files.extract_text`` job (PDF, Word, Markdown,
plain text, HTML, CSV), with a state per file: ``queued``, ``done``,
``no_text``, ``unsupported``, ``too_large`` or ``failed``, and a reason in plain
language. The type is recognized from the content, not from the name. A
sweeper queues again what has been waiting too long; a failed extraction can
be retried.

Public API
----------
* :func:`syna.files.extract.extract_text`: recognize and extract, without I/O.
* :func:`syna.files.service.upload_files`: store uploads as memory files.
* :func:`syna.files.service.retry_extraction`, ``get_file``, ``list_files``.
"""

CAPABILITIES = ("files",)
"""Uploading files into memory with text extraction."""
