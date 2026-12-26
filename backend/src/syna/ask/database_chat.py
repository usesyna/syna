"""Asking from the screen of a database: which one it is, and rows shown on that screen.

The person asks in plain words beside the table. The assistant reads the database with the
tools it always has, proposes changes like anywhere else (``syna.ask.proposals``), and has one
more tool, :data:`SHOW_ROWS`: a filter, sorts and a grouping put on the person's own screen,
as if they had set them by hand. Nothing is saved, and nobody else sees it. It runs as
``query_database``: with the checks, the provenance and the rows of any other query.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask.schemas import AskShownRows
from syna.databases import views
from syna.databases.access import get_database
from syna.databases.properties import Schema
from syna.databases.query import clean_filter, clean_sorts
from syna.permissions import Principal

SHOW_ROWS = "show_rows"


@dataclass(frozen=True, slots=True)
class OpenDatabase:
    """The database the person asks from: ids only, as their screen names them."""

    id: uuid.UUID
    view_id: uuid.UUID | None = None
    # The rows selected in the table.
    row_ids: tuple[uuid.UUID, ...] = ()
    # What they changed in the view and did not save: ``filter``, ``sorts``, ``group_by``.
    unsaved: Mapping[str, Any] = field(default_factory=dict)

    def told(self) -> str:
        """What the model is told of the screen: ids, never a name somebody wrote."""
        text = (
            f"The person asks from the screen of the database {self.id}"
            + (f", open on its view {self.view_id}" if self.view_id else "")
            + ": this database, these rows and the table mean it. Read its properties with "
            "get_database before you filter, group or change anything, and cite the rows you "
            f"used. Call {SHOW_ROWS} when they ask to see, filter, sort or group rows, or when "
            "the rows that answer are better seen in the table. Propose create_view only when "
            "they ask to save a view, and one update_rows for a change to several rows."
        )
        if self.unsaved:
            text += (
                " They changed the view on their screen without saving it: call "
                f"{SHOW_ROWS} with no arguments to read the rows as they see them, which "
                "query_database does not."
            )
        if self.row_ids:
            text += " The rows they selected: " + ", ".join(map(str, self.row_ids)) + "."
        return text


async def require(
    session: AsyncSession, principal: Principal, asked: OpenDatabase
) -> tuple[uuid.UUID, uuid.UUID]:
    """The workspace and project of the database; 404 unless the person reads it."""
    found = await get_database(session, principal, asked.id)
    if asked.view_id is not None:
        await views.get_view(session, found, asked.view_id)
    return found.page.workspace_id, found.page.project_id


def _arguments() -> Any:
    # ``syna.mcp`` imports the router of this domain.
    from syna.mcp import databases
    from syna.mcp.tools import Arguments

    class ShowRows(Arguments):
        filter: dict[str, Any] | None = Field(
            default=None,
            description=databases.FILTER_HELP
            + " It takes the place of the view's filter: null shows every row, and leaving it "
            "out keeps the view's.",
        )
        sorts: list[databases.Sort] | None = Field(
            default=None,
            max_length=databases.MAX_SORTS,
            description="In place of the view's sorts; leave it out to keep them.",
        )
        group_by: databases.PropertyRef | None = Field(
            default=None,
            description="Group by a select, multi-select, status, person, relation, checkbox, "
            "number, text or date property; null for no groups, leave it out to keep the "
            "view's.",
        )

    return ShowRows


def input_schema() -> dict[str, Any]:
    return _arguments().model_json_schema()


DESCRIPTION = (
    "Show rows in the table the person is looking at: a filter, sorts or a grouping on their "
    "own screen, that they can take back. Nothing is saved and nobody else sees it. Returns the "
    "first matching rows, like query_database."
)


class Refused(Exception):
    """Arguments the tool does not take: a sentence for the model, of its own words only."""


def query_of(asked: OpenDatabase, arguments: dict[str, Any]) -> dict[str, Any]:
    """The arguments of the ``query_database`` that reads the rows to show: it checks the
    filter, sorts and grouping, and its refusal follows the rules of any read."""
    try:
        args = _arguments().model_validate(arguments)
    except ValidationError as exc:
        problems = "; ".join(error["msg"] for error in exc.errors())
        raise Refused(f"The arguments are not valid ({problems})") from None
    given = args.model_fields_set
    if not given and not asked.unsaved:
        raise Refused("Give a filter, sorts or a grouping to show.")
    query: dict[str, Any] = {"database_id": str(asked.id)}
    if asked.view_id is not None:
        query["view_id"] = str(asked.view_id)
    # The rows as the screen will show them: what is given, then what is unsaved, then the view.
    wanted = {**asked.unsaved, **args.model_dump(include=given)}
    if "filter" in wanted:
        query |= {"filter_mode": "replace", "filter": wanted["filter"] or None}
    if "sorts" in wanted:
        query["sorts"] = wanted["sorts"] or []
    if wanted.get("group_by") is not None:
        query["group_by"] = wanted["group_by"]
    elif "group_by" in wanted:
        query["grouped"] = False
    return query


async def shown_rows(
    session: AsyncSession, principal: Principal, asked: OpenDatabase, arguments: dict[str, Any]
) -> AskShownRows:
    """What the screen is given once the rows were read: every property and option by id."""
    from syna.mcp import databases

    args = _arguments().model_validate(arguments)
    given = args.model_fields_set
    found = await get_database(session, principal, asked.id)
    schema = Schema(found.database.properties)
    shown = AskShownRows(
        database_id=asked.id,
        view_id=asked.view_id,
        changes=sorted(given),
        unsaved=dict(asked.unsaved),
    )
    if args.filter:
        shown.filter = clean_filter(databases._filter(args.filter, schema), schema)
    if args.sorts:
        shown.sorts = clean_sorts(databases._sorts(args.sorts, schema), schema)
    if args.group_by is not None:
        shown.group_by = databases._property_id(schema, args.group_by)
    return shown
