"""The parts of the sample company, loaded in this order.

A contribution is an async function ``(SampleContext) -> None`` that reads its
part of the data (``context.data["<file name>"]``) and creates it through the
services of its domain. It may use what earlier ones recorded in
``context.projects``, ``context.items`` and ``context.pages``, and records what
it creates under the keys of the data. Each one runs in its own transaction.

A domain that wants to show up in the sample adds a YAML file per language
under ``data/`` and appends its contribution here.
"""

from collections.abc import Awaitable, Callable

from syna.sample import (
    answers,
    channels,
    databases,
    discussions,
    documents,
    embeds,
    memory,
    rules,
    sources,
    structure,
)
from syna.sample.content import SampleContext

Contribution = Callable[[SampleContext], Awaitable[None]]

# What the first versions of the sample had. A workspace made then is brought up to
# date with TOPUP alone (``syna sample top-up``).
CONTRIBUTIONS: list[Contribution] = [
    structure.add_projects,
    structure.add_members,
    sources.import_helpdesk,
    sources.import_github,
    memory.add_notes,
    memory.add_files,
    memory.add_ingested,
    memory.add_summaries,
    memory.add_facts,
    documents.add_whiteboards,
    documents.add_pages,
    databases.add_databases,
    discussions.add_comments,
    answers.add_answers,
    documents.trash_pages,
    memory.trash_items,
    rules.add_rules,
]

# What came later, each part added once whatever exists (see ``syna.sample.content.once``).
TOPUP: list[Contribution] = [
    databases.add_tracking,
    embeds.add_nested_board,
    embeds.add_embed_pages,
    channels.add_channels,
]
CONTRIBUTIONS += TOPUP
