import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints

from syna.databases.charts import ChartBucketKey, ChartResult
from syna.databases.models import DatabaseViewLayout, RowPageLayout
from syna.databases.properties import MAX_LIST, MAX_OPTIONS, PropertyType
from syna.databases.status_rules import MoveState
from syna.errors import ErrorResponse
from syna.pages.models import ChangeWriter
from syna.pages.schemas import PageBreadcrumb, PageCover, PageLayoutDefault
from syna.workspaces.models import Role

Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Icon = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ConversionMapping = Annotated[
    dict[Name, Annotated[list[Name], Field(max_length=MAX_LIST)]],
    Field(
        max_length=MAX_OPTIONS,
        description="Source option id or name to destination user ids or option ids or names. "
        "Omit an option for automatic conversion, or pass an empty list to clear it.",
    ),
]


OnPage = Literal["auto", "always", "when_filled", "hidden", "highlight"]
ON_PAGE_HELP = (
    "When the page of a row shows the property: always, when_filled, hidden (folded away with "
    "the others not shown), highlight (set apart right under the title), or auto (folded away "
    "when it is empty and the row has many)."
)
PAGE_LAYOUT_HELP = (
    "Where the pages of the rows show the properties: stacked (above the text), panel (beside "
    "it) or tabs (properties and text in two tabs)."
)


class DatabasePropertyOut(BaseModel):
    """A property of a database.

    ``config`` depends on ``type``: ``number``: ``{format, precision}``;
    ``select``, ``multi_select``: ``{options: [{id, name, color}]}``; ``status``:
    ``{options: [{id, name, color, group}], default_option_id}``; ``date``:
    ``{date_format, time_format}``; ``relation``: ``{database_id, two_way,
    related_property_id}``; ``rollup``: ``{relation_property_id,
    target_property_id, function, filter}``; ``formula``: ``{expression}``;
    ``unique_id``: ``{prefix}``; ``pull_requests``: ``{}``, or ``{status_property_id,
    opened_option_id, merged_option_id}`` to move a status when one opens or merges; the
    others: ``{}``.

    A ``status`` may also have ``rules``, which say the only changes allowed of it:
    ``[{id, name, from, to, when, who, required, set}]``. ``from``: option ids, or null for
    any; ``none`` among them is a row without a status, so the rule says where new rows start.
    ``to``: an option id. ``when``: null, or ``{property_id, option_ids}`` of another select,
    for the rows with one of these. ``who``: any of ``{kind: user | group, id}``, ``{kind:
    admins | creator}``, ``{kind: person, property_id}`` and ``{kind: all, of: [...]}``; empty
    for everyone who edits. ``required``: ids of the properties to fill in. ``set``: ``[{
    property_id, value}]``, or ``{property_id, source}`` with ``mover``, ``creator``, ``now``,
    ``today`` or a property id. Only admins of the project change a status with rules. A
    person the caller may not know of is ``{kind: user, id: null, hidden: true}``, and is kept
    when sent back.

    A rollup's optional filter uses the view filter tree (and/or groups and
    property/operator/value conditions) with property ids of the related database.
    Functions are count, count_values, count_unique, count_empty, count_not_empty,
    percent_empty, percent_not_empty, sum, average, median, range, min, max,
    earliest, latest, date_range, count_checked, count_unchecked, percent_checked,
    percent_unchecked, show_original and show_unique.
    """

    id: str
    name: str
    type: PropertyType
    config: dict[str, Any]
    deleted_at: datetime | None = Field(
        default=None, description="Set on deleted properties, which can be restored for 30 days."
    )
    on_page: OnPage = Field(default="auto", description=ON_PAGE_HELP)
    synced: bool = Field(
        default=False,
        description="Filled from the source the database follows, and read-only for everyone.",
    )


class DatabaseCreateProperty(BaseModel):
    name: Name
    type: PropertyType
    config: dict[str, Any] = {}


class DatabaseCreate(BaseModel):
    title: Title = ""
    icon: Icon | None = None
    description: str = Field(default="", max_length=10_000)
    parent_id: uuid.UUID | None = Field(default=None, description="A page, or null for the root.")
    level_rank: int | None = Field(
        default=None,
        description="Defaults to the level of the parent, or of the project at the root.",
    )
    properties: list[DatabaseCreateProperty] = Field(default=[], max_length=50)


class TaskSettings(BaseModel):
    assigned_property: str | None = None
    done_property: str | None = None
    done_option: str | None = None


class DatabaseUpdate(BaseModel):
    """Only the fields present in the body change. A null icon removes it."""

    title: Title | None = None
    icon: Icon | None = None
    description: str | None = Field(default=None, max_length=10_000)
    task_settings: TaskSettings | None = None
    page_layout: RowPageLayout | None = Field(
        default=None, description=f"{PAGE_LAYOUT_HELP} Null follows the project."
    )
    restricted_by: list[str] | None = Field(
        default=None,
        max_length=10,
        description="The person properties that decide who reads each row: the people in them, "
        "who created the row and the admins of the project. Null when everyone who reads the "
        "database reads its rows. Admins change it, at a browser session.",
    )
    restricted_to: list[uuid.UUID] | None = Field(
        default=None,
        max_length=500,
        description="The people of the project the database is kept for, besides its admins: "
        "nobody else reads it or its rows. Null when the whole project reads it. Admins change "
        "it, at a browser session.",
    )


class DatabaseSummary(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    icon: str | None
    level_rank: int


class DatabaseViewOut(BaseModel):
    id: uuid.UUID
    database_id: uuid.UUID
    name: str
    layout: DatabaseViewLayout
    position: int
    config: dict[str, Any] = Field(description="See the view options in the API description.")
    filter_revision: int
    has_missing_properties: bool = Field(
        description="Whether the saved view still refers to missing properties."
    )
    page_id: uuid.UUID | None = Field(
        default=None,
        description="The page whose embedded database block owns this view: such a view is "
        "not among the database's own views.",
    )
    created_at: datetime
    updated_at: datetime


class DatabaseTemplateOut(BaseModel):
    id: uuid.UUID
    database_id: uuid.UUID
    name: str
    title: str
    icon: str | None
    values: dict[str, Any] = Field(description="Stored values keyed by property id.")
    body: str = Field(description="Plain text, one paragraph per line.")
    has_content: bool = Field(
        default=False,
        description="Whether new rows start with a copy of the page of a row, instead of body.",
    )
    position: int


class SyncableSource(BaseModel):
    """A connection whose items can fill a database of the project."""

    connection_id: uuid.UUID
    connector_key: str
    name: str | None = Field(description="Null for the personal connection of someone else.")
    item_types: dict[str, int] = Field(description="How many items of each type the caller reads.")
    level_rank: int | None = Field(
        description="The level its items arrive at: a database that follows it is at least there."
    )


class SyncedDatabaseCreate(BaseModel):
    connection_id: uuid.UUID
    item_types: list[str] = Field(
        min_length=1, max_length=20, description="Such as `issue`, `pull_request`, `document`."
    )
    title: Title = ""
    parent_id: uuid.UUID | None = Field(default=None, description="A page, or null for the root.")


class DatabaseSourceOut(BaseModel):
    """What a synced database follows. Its synced columns are read-only and its rows come
    from the source alone."""

    connector_key: str
    name: str | None
    item_types: list[str]
    synced_at: datetime | None = Field(description="Null until the first sync ends.")
    problem: str | None = Field(
        description="Why it stopped: `access` (who set it up can no longer edit it), `moved` "
        "(the database is in another project), `removed` (the connection is gone)."
    )
    full: bool = Field(description="Whether it holds the most rows it can, the latest ones.")
    above_level: int = Field(
        description="Items the caller reads that stay out, being above the level of the database."
    )


class DatabaseOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    parent_id: uuid.UUID | None
    title: str
    icon: str | None
    level_rank: int
    description: str
    properties: list[DatabasePropertyOut] = Field(description="In display order.")
    task_settings: TaskSettings = Field(default_factory=TaskSettings)
    page_layout: RowPageLayout = Field(description=PAGE_LAYOUT_HELP)
    page_layout_set: bool = Field(
        description="Whether the database chose its layout, or follows its project."
    )
    page_layout_default: PageLayoutDefault = Field(
        description="What the database uses without a choice of its own."
    )
    restricted_by: list[str] | None = Field(
        default=None,
        description="The person properties that decide who reads each row: the people in them, "
        "who created the row and the admins of the project. Null when everyone who reads the "
        "database reads its rows. Admins change it, at a browser session.",
    )
    restricted_to: list[uuid.UUID] | None = Field(
        default=None,
        description="The people of the project the database is kept for, besides its admins: "
        "nobody else reads it or its rows. Null when the whole project reads it. Admins change "
        "it, at a browser session.",
    )
    source: DatabaseSourceOut | None = Field(
        default=None, description="What a synced database follows; null for the others."
    )
    deleted_properties: list[DatabasePropertyOut]
    schema_version: int
    views: list[DatabaseViewOut]
    templates: list[DatabaseTemplateOut]
    role: Role = Field(description="Role of the caller: viewers read only.")
    full_width: bool = Field(
        description="Whether the page uses the whole width of the window; editors change it "
        "with `PATCH /pages/{page_id}`."
    )
    breadcrumbs: list[PageBreadcrumb]
    created_at: datetime
    updated_at: datetime
    trashed_at: datetime | None


class DatabasePropertyCreate(BaseModel):
    name: Name
    type: PropertyType
    config: dict[str, Any] = Field(
        default={},
        description="For a two-way relation, related_property_name names the other side.",
    )
    before_id: str | None = Field(default=None, description="Null places the property last.")


class DatabasePropertyUpdate(BaseModel):
    name: Name | None = None
    config: dict[str, Any] | None = None
    on_page: OnPage | None = Field(default=None, description=ON_PAGE_HELP)


class DatabasePropertyMove(BaseModel):
    before_id: str | None = Field(description="Null places the property last.")


class PlaceFound(BaseModel):
    name: str
    lat: float
    lng: float


class DatabasePropertyFill(BaseModel):
    """Rows whose value the model writes from the instructions of the property."""

    row_ids: list[uuid.UUID] | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        description="These rows, over what they hold; without it, the rows still empty.",
    )


class DatabasePropertyFilling(BaseModel):
    queued: int
    remaining: int = Field(description="Empty rows left for another request.")


class DatabasePropertyConvert(BaseModel):
    type: PropertyType
    config: dict[str, Any] = {}
    dry_run: bool = False
    mapping: ConversionMapping | None = None
    preview_token: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Token from the dry run. Required for losses or affected rollups.",
    )
    confirm_loss: bool = Field(
        default=False, description="Confirm the losses shown in the preview."
    )


class DatabasePropertyUndoConversion(BaseModel):
    undo_id: uuid.UUID


class DatabasePropertyConversion(BaseModel):
    applied: bool
    from_type: PropertyType
    to_type: PropertyType
    converted: int = Field(description="Readable rows whose value carries over.")
    lost: int = Field(description="Readable rows whose value is lost.")
    changed: int = Field(description="Rows with an explicitly mapped, nonempty result.")
    emptied: int = Field(description="Rows whose nonempty source value becomes empty.")
    templates_lost: int = Field(description="Templates whose default value is lost.")
    blocked: bool = Field(
        description="Confidential row values would become options visible to all database readers."
    )
    property: DatabasePropertyOut
    undo_id: uuid.UUID | None = None
    preview_token: str | None = Field(
        description="Token for applying this preview if still current."
    )
    affected_rollups: list[str] = Field(
        description="Readable rollups affected by the new relation, target or filter type."
    )


class DatabaseFormulaCheck(BaseModel):
    expression: str = Field(max_length=2000)
    property_name: str | None = Field(
        default=None, description="The property the formula is for, to refuse reading itself."
    )


class DatabaseFormulaCheckResult(BaseModel):
    valid: bool
    error: str | None
    position: int | None = Field(description="Offset of the error in the expression.")
    references: list[str]


class DatabaseUser(BaseModel):
    id: uuid.UUID
    name: str
    invited: bool = Field(
        default=False,
        description="Invited to the workspace and not joined yet: `id` is the "
        "one of the invitation.",
    )


class DatabaseRowAgent(BaseModel):
    """What a person wrote through: an agent, the assistant, or another server they linked."""

    agent: ChangeWriter
    client_name: str | None = Field(
        description="What to call the agent: the name its client gave, else the name of its "
        "token, else its user agent without the version. Null when none says anything."
    )


class DatabaseRowOut(BaseModel):
    """A row with its cells, keyed by property id.

    Cells: ``title``, ``text``, ``url``, ``email``, ``phone``: string or null;
    ``number``: number or null; ``select``, ``status``: option id or null;
    ``multi_select``: option ids; ``date``: ``{start, end}`` or null;
    ``checkbox``: boolean; ``person``: user ids; ``files``: ``[{id, file_name,
    content_type, size_bytes}]``; ``relation``, ``page``: ``[{id, title, icon}]``;
    ``mention``: ``[{id, kind, title, icon}]``, ``kind`` one of person, date and the kinds of
    page (doc, row, database, html), ``id`` what a write takes back;
    ``formula``, ``rollup``: ``{type, value}`` or ``{error}``, the error with
    ``code: "too_large"`` when computing it would take too much; ``created_time``,
    ``last_edited_time``: ISO instant; ``created_by``, ``last_edited_by``: user
    id; ``unique_id``: number; ``sub_pages``: ``[{id, title, icon, kind}]`` for
    readable direct child pages; ``pull_requests``: ``[{id, title, number, repository,
    state, url}]`` for those that name the row, ``state`` one of open, draft, merged and
    closed. Relation, page, mention and files cells only list what the
    caller can read, and rollups only use it: a related row the caller cannot
    read counts as absent.
    """

    id: uuid.UUID
    database_id: uuid.UUID
    project_id: uuid.UUID
    number: int | None
    title: str
    icon: str | None
    level_rank: int
    version: int = Field(description="Pass it as base_version when updating the row.")
    position: float | None
    created_at: datetime
    created_by_id: uuid.UUID | None
    created_by_agent: DatabaseRowAgent | None = Field(
        default=None, description="Set when an agent created the row on behalf of created_by_id."
    )
    colors: dict[str, str] | None = Field(
        default=None,
        description="In a query, the colors its view gives the row: `row` for all of it, "
        "a property id for that cell.",
    )
    updated_at: datetime
    updated_by_id: uuid.UUID | None
    updated_by_agent: DatabaseRowAgent | None = Field(
        default=None,
        description="Set when an agent made the last change on behalf of updated_by_id.",
    )
    trashed_at: datetime | None
    public_form_submission: bool = False
    cover: PageCover | None = Field(
        default=None,
        description="The cover of the row's page, null when it has none: an image is read "
        "from /attachments/{id}/content like the page's.",
    )
    automation_suggestions: dict[str, Any] = Field(default_factory=dict)
    values: dict[str, Any]


class DatabaseStatusMove(BaseModel):
    """A change of a status that has rules (`config.rules` of the property)."""

    property_id: str
    option_id: str = Field(description="The option it leads to.")
    state: MoveState = Field(
        description="`allowed` for the caller now, `incomplete` until the `missing` properties "
        "are filled in (they may be sent with the change), `not_yours` when it is for other "
        "people. An option that no rule leads to from here is not listed."
    )
    rule_id: str | None = Field(description="Null for the option new rows start in.")
    rule: str | None = Field(description="The name of the rule.")
    missing: list[str] = Field(description="Ids of the properties to fill in.")


class DatabaseMovesQuery(BaseModel):
    row_ids: list[uuid.UUID] = Field(default=[], max_length=500)


class DatabaseMoves(BaseModel):
    start: list[DatabaseStatusMove] | None = Field(
        description="Where a new row, with nothing else filled in, may start when the caller "
        "adds it. Null when no status of the database has rules."
    )
    rows: dict[uuid.UUID, list[DatabaseStatusMove]] | None = Field(
        description="By row; a row the caller cannot read is left out. Null when no status of "
        "the database has rules: every change is allowed."
    )


class DatabaseRowDetail(DatabaseRowOut):
    history_revision: str
    role: Role
    moves: list[DatabaseStatusMove] | None = Field(
        default=None,
        description="Where the caller may take each status with rules from here, or null when "
        "no status has any.",
    )
    users: list[DatabaseUser] = Field(description="Names of the people the cells refer to.")
    has_changes: bool = Field(
        default=False,
        description="Whether it came with a history: `/database-rows/{row_id}/changes` reads it.",
    )


class DatabaseRowChangeItem(BaseModel):
    field: str = Field(description="As the product the row comes from calls it.")
    property_id: str | None = Field(None, description="The property it is here, if any.")
    old: str | None
    new: str | None


class DatabaseRowChangeOut(BaseModel):
    id: uuid.UUID
    changed_at: datetime
    author_id: uuid.UUID | None
    author_name: str | None = Field(description="Of who has no account here.")
    items: list[DatabaseRowChangeItem]


class DatabaseRowChanges(BaseModel):
    changes: list[DatabaseRowChangeOut] = Field(description="The latest first.")
    next_before: uuid.UUID | None


class DatabaseRowFilled(BaseModel):
    filled: bool
    row: DatabaseRowDetail


class DatabaseRowRevision(BaseModel):
    version: int
    updated_at: datetime
    level_rank: int
    position: float | None


class DatabaseRowUpdateResult(DatabaseRowDetail):
    previous: DatabaseRowRevision


class DatabaseRowTrashCondition(BaseModel):
    expected_version: int | None = None
    expected_updated_at: datetime | None = None
    expected_level_rank: int | None = None
    expected_position: float | None = None
    remember: bool = False
    undo_token: str | None = None


class DatabaseRowCreate(BaseModel):
    title: Title = ""
    icon: Icon | None = None
    values: dict[str, Any] = Field(default={}, description="Keyed by property id or name.")
    level_rank: int | None = Field(
        default=None, description="Defaults to the level of the database; can only be higher."
    )
    template_id: uuid.UUID | None = None
    before_id: uuid.UUID | None = Field(
        default=None, description="Row to place the new one before. Null places it last."
    )


class DatabaseRowUpdate(BaseModel):
    """Only the fields present change. A null value empties it; a null icon removes it."""

    base_version: int = Field(description="The version the caller read.")
    base_schema_version: int | None = None
    title: Title | None = None
    icon: Icon | None = None
    values: dict[str, Any] = Field(default={}, description="Keyed by property id or name.")


class DatabaseRowMove(BaseModel):
    before_id: uuid.UUID | None = None
    after_id: uuid.UUID | None = None


class SpreadsheetSource(BaseModel):
    """A copied cell as the caller read it, including its original confidentiality level."""

    row_id: uuid.UUID
    property_id: str
    expected_version: int
    level_rank: int
    expected_value: Any


class SpreadsheetCell(BaseModel):
    """Use the expected row version and cell value, or an append index for a new row."""

    model_config = ConfigDict(extra="forbid")

    row_id: uuid.UUID | None = None
    append_index: int | None = Field(default=None, ge=0)
    property_id: str
    expected_version: int | None = None
    expected_value: Any = None
    minimum_level: int = 0
    expected_history_revision: str | None = None
    expected_property_type: PropertyType | None = None
    value: Any
    sources: list[int] = Field(
        default=[], description="Indices of the inputs used to derive this value."
    )


class SpreadsheetRowPlacement(DatabaseRowMove):
    model_config = ConfigDict(extra="forbid")

    row_id: uuid.UUID
    position_hint: FiniteFloat | None = Field(
        default=None, description="Reuse this position if it still fits in the full row order."
    )


class SpreadsheetWrite(BaseModel):
    cells: list[SpreadsheetCell]
    sources: list[SpreadsheetSource] = []
    defaults: dict[str, Any] = {}
    placement: SpreadsheetRowPlacement | None = None
    remember: bool = False
    undo_tokens: dict[uuid.UUID, str] | None = None


class SpreadsheetUpdatedRow(BaseModel):
    row: DatabaseRowDetail
    previous: DatabaseRowRevision
    previous_history_revision: str
    previous_values: dict[str, Any]
    previous_placement: DatabaseRowMove | None = None


class SpreadsheetResult(BaseModel):
    updated: list[SpreadsheetUpdatedRow]
    created: list[DatabaseRowDetail]
    skipped: list[int] = Field(description="Indices of rejected cells in the request.")


class SpreadsheetHistoryResult(SpreadsheetResult):
    undo_tokens: dict[uuid.UUID, str]
    undo_replay: uuid.UUID | None = None


class DatabaseBulkUpdate(BaseModel):
    row_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    values: dict[str, Any]


class DatabaseBulkTrash(BaseModel):
    row_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    remember: bool = False
    undo_tokens: dict[uuid.UUID, str] | None = None


class DatabaseCarryTarget(BaseModel):
    id: uuid.UUID
    title: str


class DatabaseCarry(BaseModel):
    """What closing a row, such as a sprint, would carry over."""

    available: bool = Field(description="Whether tasks of another database link to this one.")
    open_tasks: int
    next_title: str = Field(description="The title of the row created when none is chosen.")
    targets: list[DatabaseCarryTarget] = Field(description="Open rows that can take the tasks.")


class DatabaseCarryIn(BaseModel):
    into_id: uuid.UUID | None = Field(
        default=None, description="The row that takes the open tasks. Null creates the next one."
    )


class DatabaseCarryOut(BaseModel):
    row_id: uuid.UUID = Field(description="The row that took the open tasks.")
    carried: int


class DatabaseMerge(BaseModel):
    keep_id: uuid.UUID
    row_ids: list[uuid.UUID] = Field(
        min_length=1, max_length=20, description="The duplicates, which go to the trash."
    )


class DatabaseBulkRestore(BaseModel):
    row_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    expected_trashed_at: dict[uuid.UUID, datetime] | None = Field(
        default=None, description="When provided, each row must match its original trash timestamp."
    )
    undo_tokens: dict[uuid.UUID, str] | None = None


class DatabaseBulkTrashOutcome(BaseModel):
    row_ids: list[uuid.UUID]
    trashed_at: dict[uuid.UUID, datetime]
    undo_tokens: dict[uuid.UUID, str] | None = None
    undo_replay: uuid.UUID | None = None


class DatabaseBulkOutcome(BaseModel):
    row_ids: list[uuid.UUID] = Field(description="Rows changed, or pages trashed or restored.")
    undo_tokens: dict[uuid.UUID, str] | None = None
    undo_replay: uuid.UUID | None = None


class DatabaseSort(BaseModel):
    property: str
    direction: Literal["ascending", "descending"] = "ascending"


class DatabaseGroupKey(BaseModel):
    key: str | None = Field(description="An option, user or related row id, or null for no value.")


class DatabaseWithin(BaseModel):
    property: str
    key: str | None
    dates_by: Literal["day", "week", "month", "year"] | None = None


class DatabaseQuery(BaseModel):
    view_id: uuid.UUID | None = None
    page_id: uuid.UUID | None = Field(
        default=None,
        description="The page the view is shown in: what `this_page` stands for in the value of "
        "a relation condition. Without it, a filter with such a condition matches nothing.",
    )
    filter: dict[str, Any] | None = Field(
        default=None, description="AND-ed with the filter of the view (see filter_mode)."
    )
    filter_mode: Literal["and", "replace"] = Field(
        default="and",
        description=(
            "`replace` ignores the filter of the view for this request and uses `filter` alone "
            "(none at all when it is absent), to try a filter before saving it."
        ),
    )
    narrow: list[dict[str, Any]] = Field(
        default_factory=list,
        max_length=10,
        description="More conditions the rows must meet, such as those of the page around the "
        "view: AND-ed with the filters above and counted apart from their limits.",
    )
    sorts: list[DatabaseSort] | None = Field(
        default=None, description="Replaces the sorts of the view when given."
    )
    group_by: str | None = Field(
        default=None, description="Omit to inherit the view grouping. Null disables grouping."
    )
    group_dates_by: Literal["day", "week", "month", "year"] | None = Field(
        default=None, description="How dates are grouped. Omit to follow the view."
    )
    within: DatabaseWithin | None = Field(
        default=None,
        description="Only the rows in this group of another property, counts and totals "
        "included: a lane of a board, or the sub-items of a row.",
    )
    roots_by: str | None = Field(
        default=None,
        description="A two-way relation of the database to itself: only the rows that no other "
        "row found holds as sub-item.",
    )
    group: DatabaseGroupKey | None = Field(
        default=None, description="Return only the rows of this group (counts cover all)."
    )
    search: str | None = Field(default=None, max_length=200, description="Matches titles.")
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)
    chart_only: bool = Field(default=False, description="Return the chart without row details.")
    chart_bucket: ChartBucketKey | None = Field(
        default=None, description="Return the readable rows behind this chart bucket."
    )


class DatabaseQueries(BaseModel):
    queries: list[DatabaseQuery] = Field(min_length=1, max_length=12)


class DatabaseRelationGroupLabel(BaseModel):
    id: uuid.UUID
    title: str
    icon: str | None


class DatabaseLinkablePage(BaseModel):
    """A standalone page of the project a page property can point at."""

    id: uuid.UUID
    title: str
    icon: str | None


class DatabaseGroup(BaseModel):
    key: str | None
    count: int
    hidden: bool
    relation: DatabaseRelationGroupLabel | None = Field(
        default=None,
        description="The title and icon of the readable row this relation group represents.",
    )


class DatabaseQueryResult(BaseModel):
    rows: list[DatabaseRowOut]
    users: list[DatabaseUser]
    total: int = Field(
        description="Matching rows the caller can read, counted for the first page: the pages "
        "after a cursor repeat it. For an oversized chart-only query, the number of matches "
        "found before the chart row limit stopped the scan."
    )
    next_cursor: str | None
    groups: list[DatabaseGroup] | None = Field(
        description="The groups of a grouped query, with the first page only."
    )
    chart: ChartResult | None = None
    filter_revision: int | None = None


class DatabaseCalculationQuery(BaseModel):
    """What to calculate over: a view and, on top of it, an ad-hoc filter, as in a query."""

    view_id: uuid.UUID | None = None
    page_id: uuid.UUID | None = Field(
        default=None,
        description="The page the view is shown in: what `this_page` stands for in the value of "
        "a relation condition. Without it, a filter with such a condition matches nothing.",
    )
    filter: dict[str, Any] | None = Field(
        default=None, description="AND-ed with the filter of the view (see filter_mode)."
    )
    filter_mode: Literal["and", "replace"] = "and"
    narrow: list[dict[str, Any]] = Field(
        default_factory=list,
        max_length=10,
        description="More conditions the rows must meet, such as those of the page around the "
        "view: AND-ed with the filters above and counted apart from their limits.",
    )
    search: str | None = Field(default=None, max_length=200, description="Matches titles.")
    group_by: str | None = Field(
        default=None, description="Omit to inherit the view grouping. Null disables grouping."
    )
    group_dates_by: Literal["day", "week", "month", "year"] | None = Field(
        default=None, description="How dates are grouped. Omit to follow the view."
    )
    within: DatabaseWithin | None = Field(
        default=None,
        description="Only the rows in this group of another property, counts and totals "
        "included: a lane of a board, or the sub-items of a row.",
    )
    calculations: dict[str, str] | None = Field(
        default=None,
        description=(
            "`{property id: function}` to use instead of the `calculations` of the view, "
            "to try them before saving them. `none` leaves a property out."
        ),
    )


class DatabaseCalculation(BaseModel):
    property: str
    function: str
    value: float | int | str | None = Field(
        description=(
            "A number, an ISO date for `earliest` and `latest`, or null: no value to "
            "calculate from, or `error` is set."
        )
    )
    error: str | None = Field(
        description="Why there is no value, in plain English; `code` tells it apart."
    )
    code: str | None = Field(
        description=(
            "`too_large` when computing it would take too much (never a partial number), "
            "`not_applicable` when a formula or rollup gives values the function does not fit."
        )
    )


class DatabaseCalculationGroup(DatabaseGroup):
    results: list[DatabaseCalculation] = Field(
        description="The calculations over the rows of this group, in the order of `results`."
    )


class DatabaseCalculations(BaseModel):
    filter_revision: int | None = None
    total: int = Field(description="Matching rows the caller can read.")
    results: list[DatabaseCalculation] = Field(
        description="One per property with a calculation, in display order."
    )
    groups: list[DatabaseCalculationGroup] | None = Field(
        description="When the view is grouped: the groups of a query, each with its results."
    )


class DatabaseViewCreate(BaseModel):
    name: Name
    layout: DatabaseViewLayout = DatabaseViewLayout.TABLE
    config: dict[str, Any] = {}
    page_id: uuid.UUID | None = Field(
        default=None,
        description="Make the view of a database block in this page: it belongs to the page, "
        "whose editors change it, and stays out of the database's own views.",
    )
    source_view_id: uuid.UUID | None = Field(
        default=None,
        description="With page_id: start from this view of the database (or of a block in a "
        "page the caller reads) as it is saved; config then changes it as an update would.",
    )
    filter_revision: int | None = Field(
        default=None,
        ge=0,
        strict=True,
        description="With source_view_id: the revision of its filter a filter in config is "
        "based on.",
    )
    schema_version: int | None = Field(
        default=None,
        ge=0,
        strict=True,
        description="With source_view_id: the schema version a filter in config is based on.",
    )


class DatabaseViewPropertyMove(DatabasePropertyMove):
    property_id: str


class DatabaseViewPropertyWrap(BaseModel):
    property_id: str
    limit: Annotated[int, Field(strict=True, ge=1, le=3)] | Literal["all"]


class DatabaseViewPropertyVisibility(BaseModel):
    property_id: str
    visible: bool
    before_id: str | None = None


class DatabaseViewPropertyWidth(BaseModel):
    property_id: str
    width: int = Field(strict=True, ge=40, le=2000)


class DatabaseViewUpdate(BaseModel):
    set_property_visibility: DatabaseViewPropertyVisibility | None = None
    set_property_width: DatabaseViewPropertyWidth | None = None
    name: Name | None = None
    layout: DatabaseViewLayout | None = None
    config: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Only the keys given are replaced. Set property_wrap_limits to a map of active "
            'property ids to 1, 2, 3 or "all". Properties without a limit inherit wrap_cells. '
            "show_empty_no_value is a boolean (default false). row_limit controls how many "
            "rows tables and lists show at a time: 10, 25 (default), 50, 100 or null for all. "
            "default_template is the id of the row template new rows of the view start from, or "
            "null. While locked is true, other settings cannot change: set it to false first."
        ),
    )
    filter_revision: int | None = Field(
        default=None, ge=0, strict=True, description="The revision the filter change is based on."
    )
    schema_version: int | None = Field(
        default=None,
        ge=0,
        strict=True,
        description="The schema version the filter change is based on.",
    )
    repair_missing_properties: bool = Field(
        default=False, description="Remove references to missing properties from the saved view."
    )
    move_visible_property: DatabaseViewPropertyMove | None = Field(
        default=None, description="Move a visible property within the saved view."
    )
    set_property_wrap_limit: DatabaseViewPropertyWrap | None = Field(
        default=None, description="Set the wrap limit of one active property in the saved view."
    )


class DatabaseViewDuplicate(BaseModel):
    name: Name


class DatabaseViewMove(BaseModel):
    before_id: uuid.UUID | None = None


class DatabaseTemplateCreate(BaseModel):
    name: Name
    title: Title = ""
    icon: Icon | None = None
    values: dict[str, Any] = {}
    body: str = Field(default="", max_length=100_000)


class DatabaseTemplateFromRow(BaseModel):
    name: Name | None = Field(default=None, description="Needed for a new template.")
    template_id: uuid.UUID | None = Field(
        default=None, description="Replace the content of this template instead of making one."
    )


class DatabaseTemplateUpdate(BaseModel):
    name: Name | None = None
    title: Title | None = None
    icon: Icon | None = None
    values: dict[str, Any] | None = None
    body: str | None = Field(default=None, max_length=100_000)


class DatabaseRowText(BaseModel):
    text: str


class DatabaseImport(BaseModel):
    csv: str = Field(max_length=5_000_000)
    mapping: dict[str, str | None] = Field(
        default={},
        description="Column name to property id, or null to skip. Other columns match by name.",
    )
    create_missing: bool = Field(
        default=False, description="Add a text property for each column that matches none."
    )
    people: dict[str, uuid.UUID] = Field(
        default={},
        description="A name shared by several members, as written in the file, to the member "
        "it means.",
    )
    dry_run: bool = True


class DatabaseImportNamesake(BaseModel):
    name: str = Field(description="The name as the file writes it.")
    user_ids: list[uuid.UUID] = Field(description="The members it can mean.")


class DatabaseImportColumn(BaseModel):
    name: str
    action: Literal["map", "create", "skip"]
    property_id: str | None
    property_name: str | None
    type: PropertyType | None
    invalid: int = Field(description="Cells that cannot be read as this type.")
    new_options: list[str]
    reason: str | None
    blocking_reason: ErrorResponse | None = None
    ambiguous_people: list[DatabaseImportNamesake] = Field(
        default=[], description="Names in this column that several members share, to choose for."
    )


class DatabaseImportOutcome(BaseModel):
    applied: bool
    rows: int
    columns: list[DatabaseImportColumn]
    created: int
