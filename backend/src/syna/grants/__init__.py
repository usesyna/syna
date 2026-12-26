"""Pages and databases shared with single people who do not reach their project.

A guest of the workspace, or for a database a member without its project, is given one page:
to read, or to read and comment. This never puts them in the access scope of
``syna.permissions``: their scope stays what it was, so every route, search, tool, event,
export and job goes on answering as if nothing had been shared. What was shared is read in
one place only, the routes of this package, which show it the way a public link does
(``syna.sharing.content``): what is not part of it is left out, without its name.
"""

from syna.databases import row_access as _row_access
from syna.grants import service as _service
from syna.pages import service as _pages

_pages.given_lookup = _service.given_to
_pages.given_on_lookup = _service.given_on
_row_access.given_away.append(_service.refuse_while_given)
