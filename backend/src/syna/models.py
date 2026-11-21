"""Every table of the application.

Importing this module registers the models of all domains on ``Base.metadata``
(see ``syna.domains``). Alembic and the tests import it; application code
imports models from the domain that owns them, for example
``syna.workspaces.models``.
"""

from syna import domains

domains.import_models()

# Tables created by migrations from another library's schema (the job queue).
EXTERNAL_TABLE_PREFIXES = ("procrastinate_",)


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    """Exclude the job queue and the rollback data owned by the fact repair migration."""
    return not (
        type_ == "table"
        and name is not None
        and (name == "fact_review_backfill" or name.startswith(EXTERNAL_TABLE_PREFIXES))
    )
