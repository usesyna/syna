"""Every table of the application.

Importing this module registers the models of all domains on ``Base.metadata``
(see ``syna.domains``). Alembic and the tests import it; application code
imports models from the domain that owns them, for example
``syna.workspaces.models``.
"""

from syna import domains

domains.import_models()
