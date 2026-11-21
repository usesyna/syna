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
MIGRATION_TABLES = {"fact_review_backfill", "fact_review_followup_backfill", "recent_changes_feed"}


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    """Exclude the job queue and tables managed directly by migrations."""
    return not (
        type_ == "table"
        and name is not None
        and (name in MIGRATION_TABLES or name.startswith(EXTERNAL_TABLE_PREFIXES))
    )
