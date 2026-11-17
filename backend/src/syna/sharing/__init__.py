"""Public links: a page published read-only to anyone who has an unguessable link.

The widest audience there is: creating a link needs a preview of what becomes
public and an explicit confirmation, every change is audited, and what is
served is computed at every view from the current state of the pages, never
beyond what was confirmed. See ``syna.sharing.service`` for the rules and
``syna.sharing.content`` for what the public reads.

What other domains may use (``syna.sharing.service``):

* ``share_state(session, page_id)``: the link of a page and whether the page is
  public now, through its own link or an ancestor's: for the marker the page
  shows to every reader.
* ``has_public_link(session, page_id)``: for the level-change preview of a page.

Settings: ``SYNA_PUBLIC_LINKS_ENABLED`` for the instance, and the workspace
settings ``public_links`` (``off``, ``admins``, ``editors``) and
``public_links_show_workspace``.

Events (audited, never with the token or a title): ``public_link.create``,
``public_link.update``, ``public_link.resume``, ``public_link.suspend`` and
``public_link.revoke``.
"""

from syna.config import get_settings


def capabilities() -> tuple[str, ...]:
    """Reported only while the instance allows public links (``SYNA_PUBLIC_LINKS_ENABLED``)."""
    return ("public_links",) if get_settings().public_links_enabled else ()


# The subscribers that suspend links when their page changes are registered on import.
from syna.pages import service as _pages  # noqa: E402
from syna.sharing import service as _service  # noqa: E402

_pages.public_link_lookup = _service.has_public_link
