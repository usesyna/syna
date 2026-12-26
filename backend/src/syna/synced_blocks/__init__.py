"""Synced blocks: one block kept once, shown and edited on several pages.

A synced block is made on a page, its original (``source_page_id``), and holds a
title and a list of lines. Pages show it through a ``syncedBlock`` block that
carries only its id (see "Synced blocks" in ``syna.pages.document``), never a
copy of its content.

Who may read the original page may read the synced block, wherever it is shown;
who may edit the original page may edit it, from any page that shows it.
Anyone else, the public of a link or a site included, gets nothing of it: the
host page shows a placeholder. The content never reaches the plain text, the
memory mirror, the search index or the exports of a host page.

A locked original keeps its synced blocks as they are, from wherever they are shown.

``SYNA_SYNCED_BLOCKS_ENABLED=false`` turns them off for the instance: while off, every endpoint
answers 404 and the instance does not report the ``synced_blocks`` capability.
"""

from syna.config import get_settings


def capabilities() -> tuple[str, ...]:
    """Reported unless the instance turns synced blocks off."""
    return ("synced_blocks",) if get_settings().synced_blocks_enabled else ()
